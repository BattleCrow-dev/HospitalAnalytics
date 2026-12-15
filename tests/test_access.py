"""Проверка регистрации, полномочий, конфигурации и сохранения данных."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
tmp = tempfile.TemporaryDirectory()
os.environ["CLINIC_DB"] = str(Path(tmp.name) / "test.sqlite3")
from fastapi.testclient import TestClient
from server import app, bootstrap, db, init_db
PASS = "Temporary-test-2026!"
NEW_PASS = "Personal-test-2026!"
def client():
    return TestClient(app,headers={"X-Clinic-Request":"1"})
def login(c, name, password=PASS):
    return c.post("/api/login",json={"login":name,"password":password})
def body(name, role, dep=None, doc=None, status="approved", password=None):
    return {"login":name,"name":name,"role":role,"department_id":dep,"doctor_id":doc,
            "status":status,"active":status=="approved","password":password}

class AccessTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        bootstrap("chief","Главный врач",PASS)
        cls.chief=client()
        assert login(cls.chief,"chief").status_code==200
        cls.clients={}
        for name,scope in [("technical",{}),("head",{"dep":1}),("doctor",{"doc":3})]:
            c=client()
            assert c.post("/api/register",json={"login":name,"name":name,"password":PASS,"role":"chief","active":True}).status_code==201
            assert login(c,name).status_code==403
            assert c.get("/api/data").status_code==401
            user=next(u for u in cls.chief.get("/api/access").json()["users"] if u["login"]==name)
            assert user["status"]=="pending"
            assert cls.chief.put("/api/access/users/"+str(user["id"]),json=body(name,name,**scope)).status_code==200
            assert login(c,name).status_code==200
            cls.clients[name]=c
        cls.tech=cls.clients["technical"]

    def test_01_anonymous(self):
        c=client()
        for url in ["/api/data","/api/access","/api/config"]:
            self.assertEqual(c.get(url).status_code,401)
        self.assertEqual(c.get("/private/clinic.json").status_code,404)
        self.assertEqual(c.post("/api/register",headers={"X-Clinic-Request":"0"},json={"login":"test","name":"test","password":PASS}).status_code,403)
        self.assertEqual(login(c,"chief","wrong").status_code,401)

    def test_02_scope(self):
        for role,c in [("chief",self.chief),("head",self.clients["head"]),("doctor",self.clients["doctor"])]:
            data=c.get("/api/data?role=chief&doctor_id=1").json()
            ids={r["doctor_id"] for r in data["Doctors"]}
            self.assertEqual(ids,{"chief":{1,2,3,4,5},"head":{1,2},"doctor":{3}}[role])
            self.assertTrue(all(r["doctor_id"] in ids for r in data["Appointments"]+data["KPI_Records"]))
            self.assertEqual(c.get("/api/config").status_code,403)
            self.assertEqual(c.put("/api/config/norms/department/1",json={"plan":1,"warning":2,"critical":3}).status_code,403)
            self.assertEqual(c.get("/api/access").status_code,200 if role=="chief" else 403)
        self.assertEqual(len(self.chief.get("/api/data").json()["Appointments"]),1500)
        self.assertEqual(self.tech.get("/api/data").status_code,403)
        self.assertEqual(self.tech.get("/api/access").status_code,403)
        self.assertEqual(self.tech.post("/api/access/users",json=body("evil","chief",password=PASS)).status_code,403)

    def test_03_config(self):
        defaults=self.tech.get("/api/config").json()["settings"]
        self.assertEqual(defaults["wait_critical"],30)
        invalid={**defaults,"wait_warning":15}
        self.assertEqual(self.tech.put("/api/config/settings",json=invalid).status_code,400)
        updated={**defaults,"wait_normal":10,"wait_warning":25,"wait_critical":40,"senior_age":65,"registry_page_size":35,"password_min":14}
        self.assertEqual(self.tech.put("/api/config/settings",json=updated).status_code,200)
        init_db()
        self.assertEqual(self.tech.get("/api/config").json()["settings"],updated)
        self.assertEqual(self.chief.get("/api/data").json()["settings"]["wait_critical"],40)
        self.assertEqual(client().get("/api/public-config").json()["password_min"],14)
        self.assertEqual(client().post("/api/register",json={"login":"short","name":"short","password":"123456789012"}).status_code,400)
        self.assertEqual(self.chief.put("/api/config/settings",json=defaults).status_code,403)
        self.assertEqual(self.tech.put("/api/config/norms/doctor/3",json={"plan":12,"warning":13,"critical":14}).status_code,200)
        self.assertIn({"scope":"doctor","scope_id":3,"plan":12,"warning":13,"critical":14},self.clients["doctor"].get("/api/data").json()["norms"])
        self.assertEqual(self.tech.delete("/api/config/norms/doctor/3").status_code,200)
        self.assertEqual(self.tech.put("/api/config/settings",json=defaults).status_code,200)

    def test_04_revoke(self):
        u=next(u for u in self.chief.get("/api/access").json()["users"] if u["login"]=="doctor")
        url="/api/access/users/"+str(u["id"])
        c=self.clients["doctor"]
        self.assertEqual(self.chief.put(url,json=body("doctor","doctor",doc=4,status="blocked")).status_code,200)
        self.assertEqual(c.get("/api/data").status_code,401)
        self.assertEqual(login(c,"doctor").status_code,403)
        self.assertEqual(self.chief.put(url,json=body("doctor","doctor",doc=4,password=NEW_PASS)).status_code,200)
        self.assertEqual(login(c,"doctor",NEW_PASS).status_code,200)
        self.assertEqual(c.get("/api/data").status_code,403)
        self.assertEqual(c.post("/api/password",json={"current":NEW_PASS,"new":PASS}).status_code,200)
        self.assertEqual({r["doctor_id"] for r in c.get("/api/data").json()["Doctors"]},{4})
        self.assertEqual(c.post("/api/logout").status_code,200)
        self.assertEqual(c.get("/api/me").status_code,401)

    def test_05_reject(self):
        c=client()
        self.assertEqual(c.post("/api/register",json={"login":"rejected","name":"Отказ","password":PASS}).status_code,201)
        u=next(u for u in self.chief.get("/api/access").json()["users"] if u["login"]=="rejected")
        self.assertEqual(self.chief.put("/api/access/users/"+str(u["id"]),json=body("rejected","doctor",status="rejected")).status_code,200)
        self.assertEqual(login(c,"rejected").status_code,403)
        self.assertEqual(c.get("/api/me").status_code,401)
        self.assertNotIn("password_hash",self.chief.get("/api/access").json()["users"][0])

if __name__=="__main__":
    unittest.main(verbosity=2)
