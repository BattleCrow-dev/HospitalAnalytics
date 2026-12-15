import { api } from './storage.js';
import { roles } from './access.js';
import { $, esc, badge } from './ui.js';
import { fullName } from './analytics.js';

let data, currentUser, editingId;
const departmentName = id => data.departments.find(d => d.department_id === id)?.department_name ?? '';
const doctorName = id => fullName(data.doctors.find(d => d.doctor_id === id));
const norm = (scope, id) => data.norms.find(n => n.scope === scope && n.scope_id === id);

function message(id, text, error = false) {
  const element = $(id);
  element.textContent = text;
  element.classList.toggle('error', error);
  element.hidden = !text;
}

function scopeLabel(user) {
  if (['pending','rejected'].includes(user.status)) return '–';
  if (user.role === 'head') return departmentName(user.department_id);
  if (user.role === 'doctor') return doctorName(user.doctor_id);
  return user.role === 'chief' ? 'Вся поликлиника' : 'Администрирование';
}

async function reload() {
  data = await api(currentUser.role === 'chief' ? 'access' : 'config');
  if (currentUser.role === 'chief') renderUsers();
  else { renderNorms(); renderSettings(); }
}

function renderUsers() {
  const pending = data.users.filter(user => user.status === 'pending').length;
  $('pending-count').textContent = 'Заявок: ' + pending;
  $('pending-count').hidden = !pending;
  $('users').innerHTML = data.users.map(user => `<tr>
    <td><div class="user-identity"><img src="${esc(user.avatar_url || 'assets/avatars/default.svg')}" class="account-avatar" width="36" height="36" alt="" loading="lazy"><div><strong>${esc(user.name)}</strong>${user.id === currentUser.id ? '<small class="cell-note">Вы</small>' : ''}</div></div></td>
    <td>${esc(user.login)}</td><td>${['pending','rejected'].includes(user.status) ? 'Не назначена' : roles[user.role].title}</td><td>${esc(scopeLabel(user))}</td>
    <td>${user.status === 'pending' ? badge('warning','Ожидает решения') : user.status === 'rejected' ? badge('critical','Отклонена') : user.active ? badge('normal','Активен') : badge('critical','Заблокирован')}${user.must_change ? '<small class="cell-note">Смена пароля</small>' : ''}</td>
    <td>${user.id === currentUser.id ? '–' : `<button class="secondary" data-edit="${user.id}">${user.status === 'pending' ? 'Рассмотреть' : 'Изменить'}</button>`}</td>
    </tr>`).join('');
}

function roleFields() {
  const rejected = $('user-active').value === 'rejected';
  const head = !rejected && $('user-role').value === 'head';
  const doctor = !rejected && $('user-role').value === 'doctor';
  $('user-role').required = !rejected;
  $('user-department-label').hidden = !head;
  $('user-doctor-label').hidden = !doctor;
  $('user-department').required = head;
  $('user-doctor').required = doctor;
}

function editUser(user) {
  editingId = user?.id;
  $('user-editor-title').textContent = user ? 'Редактирование пользователя' : 'Новый пользователь';
  $('user-name').value = user?.name ?? '';
  $('user-login').value = user?.login ?? '';
  $('user-role').value = ['pending','rejected'].includes(user?.status) ? '' : user?.role ?? '';
  $('user-department').value = user?.department_id ?? '';
  $('user-doctor').value = user?.doctor_id ?? '';
  $('user-active').value = user?.status === 'blocked' ? 'blocked' : 'approved';
  $('user-active').querySelector('[value="rejected"]').hidden = !['pending','rejected'].includes(user?.status);
  $('user-active').querySelector('[value="blocked"]').hidden = user?.status === 'pending';
  $('user-password').value = '';
  $('user-password').required = !user;
  $('user-password').placeholder = user ? 'Оставьте пустым, чтобы не менять' : `Не менее ${$('user-password').minLength} символов`;
  roleFields();
  $('user-editor').hidden = false;
  message('user-message', '');
  $('user-editor').scrollIntoView({block: 'nearest'});
  $('user-name').focus({preventScroll: true});
}

async function saveUser(event) {
  event.preventDefault();
  const button = event.submitter;
  button.disabled = true;
  const role = $('user-role').value;
  const body = {
    login: $('user-login').value, name: $('user-name').value, role: role || 'doctor',
    department_id: role === 'head' ? Number($('user-department').value) : null,
    doctor_id: role === 'doctor' ? Number($('user-doctor').value) : null,
    active: $('user-active').value === 'approved',
    status: $('user-active').value,
    password: $('user-password').value || null
  };
  try {
    await api(editingId ? 'access/users/' + editingId : 'access/users', editingId ? 'PUT' : 'POST', body);
    $('user-editor').hidden = true;
    $('user-password').value = '';
    await reload();
    message('user-message', editingId ? 'Учётная запись обновлена' : 'Учётная запись создана');
  } catch (error) { message('user-message', error.message, true); }
  finally { button.disabled = false; }
}

function normInputs(values, name) {
  return ['plan','warning','critical'].map((key, index) =>
    `<td><input type="number" min="1" max="1000" step="1" value="${values[key]}" data-norm="${key}" aria-label="${esc(name)}: ${['план','предупреждение','критический порог'][index]}"></td>`).join('');
}

function renderNorms() {
  $('department-norms').innerHTML = data.departments.map(d => `<tr data-scope="department" data-id="${d.department_id}">
    <td>${esc(d.department_name)}</td>${normInputs(norm('department',d.department_id),d.department_name)}
    <td><button class="primary" data-save>Сохранить</button></td></tr>`).join('');
  $('doctor-norms').innerHTML = data.doctors.map(d => {
    const personal = norm('doctor',d.doctor_id);
    return `<tr data-scope="doctor" data-id="${d.doctor_id}">
      <td>${esc(fullName(d))}<small class="cell-note">${esc(departmentName(d.department_id))}</small></td>
      <td>${personal ? 'Индивидуальный' : 'Отделение'}</td>
      ${normInputs(personal ?? norm('department',d.department_id),fullName(d))}
      <td><div class="row-actions"><button class="primary" data-save>Сохранить</button>${personal ? '<button class="secondary" data-reset>По отделению</button>' : ''}</div></td></tr>`;
  }).join('');
}

async function normAction(event) {
  const button = event.target.closest('button');
  if (!button) return;
  const row = button.closest('tr');
  const {scope, id} = row.dataset;
  const inputs = [...row.querySelectorAll('input')];
  if (button.hasAttribute('data-save') && inputs.some(i => !i.reportValidity())) return;
  button.disabled = true;
  try {
    if (button.hasAttribute('data-reset')) await api('config/norms/doctor/' + id,'DELETE');
    else await api(`config/norms/${scope}/${id}`,'PUT',Object.fromEntries(inputs.map(i => [i.dataset.norm,Number(i.value)])));
    // Сохраняем незавершённые правки формы конфигурации при изменении нормативов.
    data = await api('config');
    renderNorms();
    message('norm-message', 'Нормативы сохранены');
  } catch (error) { message('norm-message',error.message,true); }
  finally { button.disabled = false; }
}

function renderSettings() {
  for (const [key,value] of Object.entries(data.settings)) {
    const field = $('settings-form').elements.namedItem(key);
    if (field) field.value = value;
  }
}
async function saveSettings(event) {
  event.preventDefault();
  const body = Object.fromEntries([...new FormData(event.target)].map(([key,value]) =>
    [key,key === 'default_period' ? value : Number(value)]));
  event.submitter.disabled = true;
  try {
    await api('config/settings','PUT',body);
    data.settings = body;
    message('settings-message','Параметры сохранены');
  } catch(error) { message('settings-message',error.message,true); }
  finally { event.submitter.disabled = false; }
}

export async function initAdmin(user) {
  currentUser = user;
  await reload();
  if (user.role === 'technical') {
    $('department-norms').onclick = normAction;
    $('doctor-norms').onclick = normAction;
    $('settings-form').onsubmit = saveSettings;
    return;
  }
  $('user-password').minLength = (await api('public-config')).password_min;
  $('user-role').innerHTML = '<option value=>Выберите роль</option>' + Object.entries(roles).map(([key,role]) => `<option value="${key}">${role.title}</option>`).join('');
  $('user-department').innerHTML = '<option value=>Выберите отделение</option>' + data.departments.map(d => `<option value="${d.department_id}">${esc(d.department_name)}</option>`).join('');
  $('user-doctor').innerHTML = '<option value=>Выберите врача</option>' + data.doctors.map(d => `<option value="${d.doctor_id}">${esc(fullName(d))}</option>`).join('');
  $('user-role').onchange = roleFields;
  $('user-active').onchange = roleFields;
  $('refresh-users').onclick = async () => { try { await reload(); message('user-message','Список обновлён'); } catch(error) { message('user-message',error.message,true); } };
  $('user-form').onsubmit = saveUser;
  $('add-user').onclick = () => editUser();
  $('cancel-user').onclick = () => { $('user-editor').hidden = true; $('user-password').value = ''; };
  $('users').onclick = event => {
    const button = event.target.closest('[data-edit]');
    if (button) editUser(data.users.find(user => user.id === Number(button.dataset.edit)));
  };
}
