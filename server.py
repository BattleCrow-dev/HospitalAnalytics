"""Локальный сервер аналитики поликлиники."""
import argparse
import configparser
import getpass
import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, StrictInt

ROOT = Path(__file__).resolve().parent
DB_PATH = Path(os.environ.get("CLINIC_DB", ROOT / "private" / "clinic.sqlite3"))
DATA = json.loads((ROOT / "private" / "clinic.json").read_text(encoding="utf-8"))
DEPARTMENTS = {r["department_id"]: r for r in DATA["Departments"]}
DOCTORS = {r["doctor_id"]: r for r in DATA["Doctors"]}
ROLES = {"chief", "head", "doctor", "technical"}
COOKIE = "clinic_session"
DEFAULT_SETTINGS = {
    "wait_normal": 15, "wait_warning": 20, "wait_critical": 30,
    "senior_age": 60, "registry_page_size": 20, "shift_page_size": 20,
    "default_period": "month", "refresh_seconds": 30,
    "session_hours": 8, "login_limit": 10, "login_window_minutes": 5,
    "password_min": 12
}
SECURE_COOKIE = os.environ.get("CLINIC_SECURE_COOKIE") == "1"
app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)

@contextmanager
def db():
    con = sqlite3.connect(DB_PATH, timeout=10)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    try:
        with con:
            yield con
    finally:
        con.close()


def demo_accounts():
    accounts = configparser.ConfigParser(interpolation=None)
    accounts.optionxform = str
    with (ROOT / "Аккаунты.txt").open(encoding="utf-8-sig") as stream:
        accounts.read_file(stream)
    return accounts


def demo_avatar(login):
    # Имя файла формируется только из допустимого логина.
    if re.fullmatch(r"[a-z0-9_.-]{3,64}", login):
        filename = login + ".webp"
        if (ROOT / "public" / "assets" / "avatars" / filename).is_file():
            return filename
    return None


def init_db():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with db() as con:
        con.executescript("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY, login TEXT UNIQUE NOT NULL, name TEXT NOT NULL,
            password_hash TEXT NOT NULL, role TEXT NOT NULL CHECK(role IN ('chief','head','doctor','technical')),
            department_id INTEGER, doctor_id INTEGER, active INTEGER NOT NULL DEFAULT 1,
            must_change INTEGER NOT NULL DEFAULT 1
        );
        CREATE TABLE IF NOT EXISTS sessions (
            token_hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id),
            expires INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS norms (
            scope TEXT NOT NULL CHECK(scope IN ('department','doctor')), scope_id INTEGER NOT NULL,
            plan INTEGER NOT NULL, warning INTEGER NOT NULL, critical INTEGER NOT NULL,
            PRIMARY KEY(scope, scope_id), CHECK(plan > 0 AND plan < warning AND warning < critical)
        );
        CREATE TABLE IF NOT EXISTS login_attempts (
            ip TEXT NOT NULL, attempted INTEGER NOT NULL
        );
        CREATE INDEX IF NOT EXISTS attempts_ip ON login_attempts(ip, attempted);
        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY, value TEXT NOT NULL
        );
        """)
        if "status" not in {r["name"] for r in con.execute("PRAGMA table_info(users)")}:
            con.execute("ALTER TABLE users ADD COLUMN status TEXT NOT NULL DEFAULT 'approved'")
            con.execute("UPDATE users SET status='blocked' WHERE active=0")
        if "avatar" not in {r["name"] for r in con.execute("PRAGMA table_info(users)")}:
            con.execute("ALTER TABLE users ADD COLUMN avatar TEXT")
            # При обновлении существующей базы назначаем портреты только
            # соответствующим демонстрационным учётным записям.
            if (ROOT / "Аккаунты.txt").is_file():
                accounts = demo_accounts()
                for login in accounts.sections():
                    con.execute("UPDATE users SET avatar=? WHERE login=? AND name=? AND avatar IS NULL",
                        (demo_avatar(login), login, accounts[login]["ФИО"]))
        for key, value in DEFAULT_SETTINGS.items():
            con.execute("INSERT OR IGNORE INTO settings VALUES (?,?)", (key,json.dumps(value)))
        for dep, values in {1:(25,30,35), 2:(20,24,28), 3:(18,22,26)}.items():
            con.execute("INSERT OR IGNORE INTO norms VALUES ('department',?,?,?,?)", (dep,*values))


def password_hash(password):
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=32768, r=8, p=3, maxmem=64*1024*1024)
    return salt.hex() + ":" + digest.hex()


def verify_password(password, encoded):
    salt, expected = encoded.split(":")
    actual = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=32768, r=8, p=3, maxmem=64*1024*1024)
    return hmac.compare_digest(actual.hex(), expected)


DUMMY_HASH = password_hash(secrets.token_urlsafe(32))


def settings_for(con):
    return {r["key"]: json.loads(r["value"]) for r in con.execute("SELECT key,value FROM settings")}


def settings():
    with db() as con:
        return settings_for(con)


def validate_password(password):
    minimum = settings()["password_min"]
    if not minimum <= len(password) <= 128:
        raise HTTPException(400, f"Пароль должен содержать от {minimum} до 128 символов")


def token_hash(token):
    return hashlib.sha256(token.encode()).hexdigest()


def session_user(request, allow_change=False):
    token = request.cookies.get(COOKIE, "")
    if not token or len(token) > 128:
        raise HTTPException(401, "Войдите в систему")
    with db() as con:
        user = con.execute("""SELECT u.* FROM users u JOIN sessions s ON s.user_id=u.id
            WHERE s.token_hash=? AND s.expires>? AND u.active=1 AND u.status='approved'""", (token_hash(token), int(time.time()))).fetchone()
    if not user:
        raise HTTPException(401, "Сеанс завершён. Войдите снова")
    if user["must_change"] and not allow_change:
        raise HTTPException(403, "Сначала смените временный пароль")
    return user


def technical(request):
    user = session_user(request)
    if user["role"] != "technical":
        raise HTTPException(403, "Недостаточно прав")
    return user


def chief(request):
    user = session_user(request)
    if user["role"] != "chief":
        raise HTTPException(403, "Только главный врач управляет доступом")
    return user


def user_info(user):
    info = {k: user[k] for k in ("id","login","name","role","department_id","doctor_id","active","must_change","status")}
    avatar = user["avatar"]
    if not avatar or not re.fullmatch(r"[a-z0-9_.-]+\.webp", avatar) or not (ROOT / "public/assets/avatars" / avatar).is_file():
        avatar = "default.svg"
    info["avatar_url"] = "assets/avatars/" + avatar
    return info


def create_session(con, user_id):
    token = secrets.token_urlsafe(32)
    con.execute("DELETE FROM sessions WHERE expires<=?", (int(time.time()),))
    con.execute("INSERT INTO sessions VALUES (?,?,?)", (token_hash(token), user_id, int(time.time()) + settings_for(con)["session_hours"] * 3600))
    return token


def session_response(user, token):
    response = JSONResponse(user_info(user))
    response.set_cookie(COOKIE, token, max_age=settings()["session_hours"] * 3600, httponly=True,
                        secure=SECURE_COOKIE, samesite="strict", path="/")
    return response


@app.middleware("http")
async def protect(request, call_next):
    # Запросы изменения состояния доступны только из нашего приложения.
    if request.url.path.startswith("/api/") and request.method not in ("GET","HEAD"):
        if request.headers.get("X-Clinic-Request") != "1" or request.headers.get("Sec-Fetch-Site") == "cross-site":
            return JSONResponse({"detail":"Недопустимый источник запроса"}, status_code=403)
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["Content-Security-Policy"] = "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    return response


class Login(BaseModel):
    login: str = Field(max_length=64)
    password: str = Field(max_length=128)


@app.post("/api/login")
def login(body: Login, request: Request):
    ip = request.client.host if request.client else "local"
    now = int(time.time())
    with db() as con:
        policy = settings_for(con)
        window = policy["login_window_minutes"]
        con.execute("DELETE FROM login_attempts WHERE attempted<?", (now-60*window,))
        if con.execute("SELECT COUNT(*) FROM login_attempts WHERE ip=?", (ip,)).fetchone()[0] >= policy["login_limit"]:
            raise HTTPException(429, f"Слишком много попыток. Повторите через {window} мин.")
        con.execute("INSERT INTO login_attempts VALUES (?,?)", (ip,now))
        user = con.execute("SELECT * FROM users WHERE login=?", (body.login.strip().lower(),)).fetchone()
    valid = verify_password(body.password, user["password_hash"] if user else DUMMY_HASH)
    if not valid or not user:
        raise HTTPException(401, "Неверный логин или пароль")
    if user["status"] != "approved" or not user["active"]:
        detail = {"pending":"Заявка ожидает подтверждения главным врачом",
                  "rejected":"Заявка отклонена. Обратитесь к главному врачу",
                  "blocked":"Доступ заблокирован. Обратитесь к главному врачу"}
        raise HTTPException(403, detail.get(user["status"],"Доступ запрещён"))
    with db() as con:
        # Повторная проверка исключает вход после параллельной блокировки.
        latest = con.execute("SELECT * FROM users WHERE id=?", (user["id"],)).fetchone()
        if not latest["active"] or latest["status"] != "approved" or latest["password_hash"] != user["password_hash"]:
            raise HTTPException(401, "Неверный логин или пароль")
        con.execute("DELETE FROM login_attempts WHERE ip=?", (ip,))
        old = request.cookies.get(COOKIE)
        if old:
            con.execute("DELETE FROM sessions WHERE token_hash=?", (token_hash(old),))
        token = create_session(con, user["id"])
    return session_response(latest, token)


class Registration(BaseModel):
    login: str = Field(max_length=64)
    name: str = Field(max_length=120)
    password: str = Field(max_length=128)


@app.get("/api/public-config")
def public_config():
    return {"password_min": settings()["password_min"]}


@app.post("/api/register", status_code=201)
def register(body: Registration, request: Request):
    login_name, name = credentials(body.login, body.name)
    validate_password(body.password)
    ip = "registration:" + (request.client.host if request.client else "local")
    with db() as con:
        policy = settings_for(con)
        now = int(time.time())
        con.execute("DELETE FROM login_attempts WHERE attempted<?", (now-60*policy["login_window_minutes"],))
        if con.execute("SELECT COUNT(*) FROM login_attempts WHERE ip=?", (ip,)).fetchone()[0] >= policy["login_limit"]:
            raise HTTPException(429, "Слишком много заявок. Попробуйте позже")
        con.execute("INSERT INTO login_attempts VALUES (?,?)", (ip,now))
    try:
        with db() as con:
            con.execute("""INSERT INTO users(login,name,password_hash,role,active,must_change,status)
                VALUES (?,?,?,'doctor',0,0,'pending')""", (login_name,name,password_hash(body.password)))
    except sqlite3.IntegrityError:
        raise HTTPException(409, "Этот логин уже занят")
    return {"status":"pending"}


@app.get("/api/me")
def me(request: Request):
    return user_info(session_user(request, allow_change=True))


@app.post("/api/logout")
def logout(request: Request):
    with db() as con:
        con.execute("DELETE FROM sessions WHERE token_hash=?", (token_hash(request.cookies.get(COOKIE,"")),))
    response = JSONResponse({"ok":True})
    response.delete_cookie(COOKIE, path="/")
    return response


class PasswordChange(BaseModel):
    current: str = Field(max_length=128)
    new: str = Field(max_length=128)


@app.post("/api/password")
def change_password(body: PasswordChange, request: Request):
    user = session_user(request, allow_change=True)
    validate_password(body.new)
    if body.new == body.current:
        raise HTTPException(400, "Новый пароль должен отличаться от текущего")
    if not verify_password(body.current, user["password_hash"]):
        raise HTTPException(400, "Неверный текущий пароль")
    with db() as con:
        con.execute("BEGIN IMMEDIATE")
        latest = con.execute("SELECT * FROM users WHERE id=?", (user["id"],)).fetchone()
        valid_session = con.execute("SELECT 1 FROM sessions WHERE token_hash=? AND user_id=? AND expires>?",
            (token_hash(request.cookies.get(COOKIE,"")),user["id"],int(time.time()))).fetchone()
        if not latest["active"] or latest["password_hash"] != user["password_hash"] or not valid_session:
            raise HTTPException(401, "Сеанс завершён. Войдите снова")
        con.execute("UPDATE users SET password_hash=?, must_change=0 WHERE id=?", (password_hash(body.new),user["id"]))
        con.execute("DELETE FROM sessions WHERE user_id=?", (user["id"],))
        updated = con.execute("SELECT * FROM users WHERE id=?", (user["id"],)).fetchone()
        token = create_session(con,user["id"])
    return session_response(updated, token)


def public_doctor(row):
    return {k: row[k] for k in ("doctor_id","department_id","last_name","first_name","patronymic","specialty")}


def norms_for(con):
    return [{k:r[k] for k in ("scope","scope_id","plan","warning","critical")} for r in con.execute("SELECT * FROM norms ORDER BY scope, scope_id")]


@app.get("/api/data")
def clinical_data(request: Request):
    user = session_user(request)
    role = user["role"]
    if role == "technical":
        raise HTTPException(403, "Медицинские данные недоступны техническому специалисту")
    doctors = [d for d in DOCTORS.values() if role == "chief" or
        (role == "head" and d["department_id"] == user["department_id"]) or
        (role == "doctor" and d["doctor_id"] == user["doctor_id"])]
    ids = {d["doctor_id"] for d in doctors}
    dep_ids = {d["department_id"] for d in doctors}
    appointments = [r for r in DATA["Appointments"] if r["doctor_id"] in ids]
    patients = {r["patient_id"] for r in appointments}
    with db() as con:
        norms = [r for r in norms_for(con) if (r["scope"] == "department" and r["scope_id"] in dep_ids)
                 or (r["scope"] == "doctor" and r["scope_id"] in ids)]
    # В браузер передаются только поля, необходимые для работы интерфейса.
    return {"Departments":[DEPARTMENTS[i] for i in sorted(dep_ids)],
            "Doctors":[public_doctor(d) for d in doctors],
            "Patients":[{"patient_id":r["patient_id"], "birth_date":r["birth_date"]} for r in DATA["Patients"] if r["patient_id"] in patients],
            "Appointments":appointments,
            "KPI_Records":[r for r in DATA["KPI_Records"] if r["doctor_id"] in ids],
            "norms":norms, "settings": {key:value for key,value in settings().items()
                if key not in {"session_hours","login_limit","login_window_minutes","password_min"}}}


def directory_data():
    return {"departments":list(DEPARTMENTS.values()), "doctors":[public_doctor(d) for d in DOCTORS.values()]}


@app.get("/api/access")
def access_data(request: Request):
    chief(request)
    with db() as con:
        return {**directory_data(), "users":[user_info(u) for u in con.execute("SELECT * FROM users ORDER BY status='pending' DESC, id")]}


@app.get("/api/config")
def config_data(request: Request):
    technical(request)
    with db() as con:
        return {**directory_data(), "norms":norms_for(con), "settings":settings_for(con)}


class SettingsInput(BaseModel):
    wait_normal: StrictInt = Field(ge=1,le=1440)
    wait_warning: StrictInt = Field(ge=1,le=1440)
    wait_critical: StrictInt = Field(ge=1,le=1440)
    senior_age: StrictInt = Field(ge=1,le=120)
    registry_page_size: StrictInt = Field(ge=5,le=200)
    shift_page_size: StrictInt = Field(ge=5,le=200)
    default_period: str
    refresh_seconds: StrictInt = Field(ge=10,le=300)
    session_hours: StrictInt = Field(ge=1,le=24)
    login_limit: StrictInt = Field(ge=3,le=30)
    login_window_minutes: StrictInt = Field(ge=1,le=60)
    password_min: StrictInt = Field(ge=12,le=64)


@app.put("/api/config/settings")
def update_settings(body: SettingsInput, request: Request):
    technical(request)
    if not body.wait_normal < body.wait_warning < body.wait_critical:
        raise HTTPException(400, "Границы ожидания должны строго возрастать")
    if body.default_period not in {"day","week","month"}:
        raise HTTPException(400, "Выберите день, неделю или месяц")
    with db() as con:
        for key,value in body.model_dump().items():
            con.execute("UPDATE settings SET value=? WHERE key=?", (json.dumps(value), key))
    return {"ok":True}


class AccountInput(BaseModel):
    login: str = Field(max_length=64)
    name: str = Field(max_length=120)
    role: str = Field(max_length=20)
    department_id: StrictInt | None = None
    doctor_id: StrictInt | None = None
    active: bool = True
    status: str = "approved"
    password: str | None = Field(default=None, max_length=128)


def credentials(login, full_name):
    login_name, name = login.strip().lower(), full_name.strip()
    if not re.fullmatch(r"[a-z0-9_.-]{3,64}", login_name):
        raise HTTPException(400, "Логин: от 3 символов, латинские буквы, цифры, точка, дефис или подчёркивание")
    if not name:
        raise HTTPException(400, "Укажите имя")
    return login_name, name


def account_fields(body):
    login_name, name = credentials(body.login, body.name)
    if body.role not in ROLES:
        raise HTTPException(400, "Укажите роль")
    dep, doc = body.department_id, body.doctor_id
    if body.role == "head":
        if dep not in DEPARTMENTS:
            raise HTTPException(400, "Выберите отделение")
        doc = None
    elif body.role == "doctor":
        if doc not in DOCTORS:
            raise HTTPException(400, "Выберите врача")
        dep = DOCTORS[doc]["department_id"]
    else:
        dep = doc = None
    return (login_name,name,body.role,dep,doc,int(body.active))


@app.post("/api/access/users", status_code=201)
def add_user(body: AccountInput, request: Request):
    chief(request)
    values = account_fields(body)
    validate_password(body.password or "")
    try:
        with db() as con:
            con.execute("""INSERT INTO users(login,name,role,department_id,doctor_id,active,password_hash)
                VALUES (?,?,?,?,?,?,?)""", (*values,password_hash(body.password)))
            if not body.active:
                con.execute("UPDATE users SET status='blocked' WHERE login=?", (values[0],))
    except sqlite3.IntegrityError:
        raise HTTPException(409, "Такой логин уже существует")
    return {"ok":True}


@app.put("/api/access/users/{user_id}")
def update_user(user_id: int, body: AccountInput, request: Request):
    admin = chief(request)
    if user_id == admin["id"]:
        raise HTTPException(400, "Текущую учётную запись нельзя изменить в списке")
    if body.status not in {"approved","blocked","rejected"}:
        raise HTTPException(400, "Недопустимый статус")
    # Отклонение заявки не требует назначения роли или области доступа.
    if body.status == "rejected":
        with db() as con:
            target = con.execute("SELECT status FROM users WHERE id=?", (user_id,)).fetchone()
            if not target or target["status"] not in {"pending","rejected"}:
                raise HTTPException(400, "Отклонить можно только заявку")
            con.execute("UPDATE users SET status='rejected', active=0 WHERE id=?", (user_id,))
            con.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))
        return {"ok":True}
    values = account_fields(body)
    if body.password:
        validate_password(body.password)
    try:
        with db() as con:
            if not con.execute("SELECT id FROM users WHERE id=?", (user_id,)).fetchone():
                raise HTTPException(404, "Учётная запись не найдена")
            approved = body.status == "approved" and body.active
            con.execute("UPDATE users SET login=?,name=?,role=?,department_id=?,doctor_id=?,active=?,status=? WHERE id=?",
                (*values[:5], int(approved), "approved" if approved else "blocked", user_id))
            if body.password:
                con.execute("UPDATE users SET password_hash=?,must_change=1 WHERE id=?", (password_hash(body.password),user_id))
            # Изменение прав, блокировка и сброс пароля прекращают прежние сеансы.
            con.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))
    except sqlite3.IntegrityError:
        raise HTTPException(409, "Такой логин уже существует")
    return {"ok":True}


class NormInput(BaseModel):
    plan: StrictInt = Field(ge=1, le=1000)
    warning: StrictInt = Field(ge=1, le=1000)
    critical: StrictInt = Field(ge=1, le=1000)


@app.put("/api/config/norms/{scope}/{scope_id}")
def set_norm(scope: str, scope_id: int, body: NormInput, request: Request):
    technical(request)
    if not ((scope == "department" and scope_id in DEPARTMENTS) or (scope == "doctor" and scope_id in DOCTORS)):
        raise HTTPException(404, "Объект не найден")
    if not body.plan < body.warning < body.critical:
        raise HTTPException(400, "Должно выполняться: план < предупреждение < критический порог")
    with db() as con:
        con.execute("INSERT OR REPLACE INTO norms VALUES (?,?,?,?,?)", (scope,scope_id,body.plan,body.warning,body.critical))
    return {"ok":True}


@app.delete("/api/config/norms/doctor/{doctor_id}")
def reset_norm(doctor_id: int, request: Request):
    technical(request)
    if doctor_id not in DOCTORS:
        raise HTTPException(404, "Врач не найден")
    with db() as con:
        con.execute("DELETE FROM norms WHERE scope='doctor' AND scope_id=?", (doctor_id,))
    return {"ok":True}


# Раздаётся только папка интерфейса, не исходная база и не файл SQLite.
app.mount("/", StaticFiles(directory=ROOT / "public", html=True), name="public")


def bootstrap(login_name, name, password):
    validate_password(password)
    values = account_fields(AccountInput(login=login_name, name=name, role="chief"))
    with db() as con:
        con.execute("BEGIN IMMEDIATE")
        if con.execute("SELECT 1 FROM users WHERE role='chief' AND active=1 AND status='approved'").fetchone():
            raise SystemExit("Главный врач уже создан. Используйте его панель.")
        con.execute("""INSERT INTO users(login,name,role,department_id,doctor_id,active,password_hash,must_change)
            VALUES (?,?,?,?,?,?,?,0)""", (*values,password_hash(password)))


def seed_accounts(only_if_empty=False):
    """Создать готовые локальные аккаунты, не меняя существующие."""
    roles = {
        "Главный врач": "chief",
        "Заведующий отделением": "head",
        "Врач": "doctor",
        "Технический специалист": "technical",
    }
    created = skipped = 0
    with db() as con:
        con.execute("BEGIN IMMEDIATE")
        if only_if_empty and con.execute("SELECT 1 FROM users LIMIT 1").fetchone():
            return 0, 0
        accounts = demo_accounts()
        for login_name in accounts.sections():
            row = accounts[login_name]
            login = login_name.strip().lower()
            if con.execute("SELECT 1 FROM users WHERE login=?", (login,)).fetchone():
                skipped += 1
                continue
            password = row["Пароль"]
            minimum = settings_for(con)["password_min"]
            if not minimum <= len(password) <= 128:
                raise HTTPException(400, f"Пароль {login} не соответствует текущим требованиям")
            values = account_fields(AccountInput(
                login=login, name=row["ФИО"], role=roles[row["Роль"]],
                department_id=int(row["ID отделения"]) if row["ID отделения"] else None,
                doctor_id=int(row["ID врача"]) if row["ID врача"] else None,
            ))
            con.execute("""INSERT INTO users
                (login,name,role,department_id,doctor_id,active,password_hash,must_change,status,avatar)
                VALUES (?,?,?,?,?,?,?,0,'approved',?)""", (*values, password_hash(password), demo_avatar(login)))
            created += 1
    return created, skipped


init_db()

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["init-admin","run"])
    args = parser.parse_args()
    if args.command == "init-admin":
        try:
            login_name = input("Логин главного врача: ").strip()
            name = input("ФИО: ").strip()
            password = getpass.getpass("Пароль:  ")
            if password != getpass.getpass("Повторите пароль: "):
                raise SystemExit("Пароли не совпадают")
            bootstrap(login_name, name, password)
            print("Учётная запись создана.")
        except HTTPException as exc:
            raise SystemExit(exc.detail)
    else:
        created, _ = seed_accounts(only_if_empty=True)
        if created:
            print(f"Создано аккаунтов: {created}. Логины и пароли в файле Аккаунты.txt.")
        import uvicorn
        uvicorn.run(app, host="127.0.0.1", port=8000)
