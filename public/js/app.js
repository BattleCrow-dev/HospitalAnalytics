import { roles } from './access.js';
import { api } from './storage.js';
import { initAdmin } from './admin.js';
import { prepare, filterAppointments, matchesCommon, categories, workloadCategory, metrics, aggregate, trend, groupBy, mean, fullName, workloadNorm } from './analytics.js';
import { $, fmt, dateFmt, esc, categoryLabel, empty, badge, card, options, bars, lineChart, paginate, downloadCSV } from './ui.js';

const state = { pageIndex: 0, shiftPage: 0, filtered: [], registry: [], shiftRegistry: [], period: null };
let data, model, account;
const canView = section => roles[account.role].sections.includes(section);
const canExport = section => canView(section) && roles[account.role].export;

function applyAccount() {
  const role = roles[account.role];
  $('profile-avatar').src = account.avatar_url || 'assets/avatars/default.svg';
  $('profile-name').textContent = account.name;
  $('profile-role').textContent = role.title;
  $('account-login').textContent = account.login;
  $('account-login').title = account.login;
  $('profile-scope').textContent = account.role === 'technical' ? 'Администрирование' :
    account.role === 'head' ? data.Departments[0].department_name :
    account.role === 'doctor' ? data.Doctors[0].specialty : 'Вся поликлиника';
  $('workspace-title').textContent = account.role === 'technical' ? 'Администрирование' :
    account.role === 'doctor' ? 'Рабочий стол врача' : 'Рабочий стол';
  $('workspace-description').textContent = account.role === 'technical' ? 'Конфигурация аналитики и нормативов' :
    account.role === 'doctor' ? 'Мои приёмы и нагрузка' : 'Посещаемость, ожидание и нагрузка персонала';
  for (const link of document.querySelectorAll('.nav')) {
    const visible = canView(link.dataset.section);
    link.hidden = !visible;
    $(link.dataset.section).hidden = !visible;
  }
  document.querySelector('.date-filter').hidden = account.role === 'technical';
  $('export-rows').hidden = !canExport('registry');
  $('export-kpi').hidden = !canExport('workload');
}

function applySettings(initial = false) {
  const c = data.settings;
  const labels = [`Менее ${c.wait_normal} мин`, `${c.wait_normal}–${c.wait_warning-1} мин`, `${c.wait_warning}–${c.wait_critical-1} мин`, `От ${c.wait_critical} мин`];
  categories.forEach(([key],i) => $('wait').querySelector(`[value="${key}"]`).textContent = labels[i]);
  $('age').querySelector('[value="under"]').textContent = `До ${c.senior_age} лет`;
  $('age').querySelector('[value="senior"]').textContent = `${c.senior_age} лет и старше`;
  for (const [id,size] of [['pagesize',c.registry_page_size],['ksize',c.shift_page_size]]) {
    const previous = Number($(id).value);
    const sizes = [...new Set([10,20,50,size,...(!initial && previous ? [previous] : [])])].sort((a,b)=>a-b);
    $(id).innerHTML = sizes.map(n=>`<option value="${n}">${n}</option>`).join('');
    $(id).value = initial ? size : previous;
  }
  if (initial) $('period').value = c.default_period;
  return labels;
}
function setupClinical() {
  applySettings(true);
  model = prepare(data);
  $('registry-department').innerHTML = options(data.Departments, 'department_id', row => row.department_name, 'Все отделения');
  $('registry-department').parentElement.hidden = data.Departments.length <= 1;
  updateDoctors();
  $('registry-doctor').parentElement.hidden = data.Doctors.length <= 1;
  for (const id of ['from', 'to']) {
    $(id).min = model.minDate;
    $(id).max = model.maxDate;
  }
  bindEvents();
  resetDates();
}
function readFilters(registry = false) {
  return {
    from: registry ? state.period.from : $('from').value,
    to: registry ? state.period.to : $('to').value,
    department: registry ? $('registry-department').value : 'all',
    doctor: registry ? $('registry-doctor').value : 'all'
  };
}
function updateDoctors() {
  const department = $('registry-department').value;
  const select = $('registry-doctor');
  const previous = select.value;
  const doctors = data.Doctors.filter(doctor => department === 'all' || String(doctor.department_id) === department);
  select.innerHTML = options(doctors, 'doctor_id', fullName, 'Все врачи');
  select.value = doctors.some(doctor => String(doctor.doctor_id) === previous) ? previous : 'all';
}
function resetDates() {
  const dates = model;
  $('from').value = dates.minDate;
  $('to').value = dates.maxDate;
  refresh();
}
function refresh() {
  const filters = readFilters();
  const invalid = !filters.from || !filters.to || filters.from > filters.to;
  $('date-error').hidden = !invalid;
  $('date-error').textContent = invalid ? 'Укажите корректный период' : '';
  $('to').setCustomValidity(invalid ? 'Укажите корректный период' : '');
  if (invalid) return;
  state.period = filters;
  state.pageIndex = state.shiftPage = 0;
  state.filtered = filterAppointments(model.appointments, filters);
  renderDashboard();
  renderRegistry();
  renderWorkload();
}

function renderDashboard() {
  if (!canView('dashboard')) return;
  const rows = state.filtered;
  const m = metrics(rows);
  $('cards').innerHTML = [
    card('Приёмы', fmt(m.count, 0), 'За выбранный период'),
    card('Среднее ожидание', m.avg === null ? '–' : `${fmt(m.avg)} мин`, `Цель: менее ${data.settings.wait_normal} мин`, m.avg >= data.settings.wait_critical ? 'danger' : m.avg >= data.settings.wait_normal ? 'attention' : ''),
    card('Критические задержки', m.known ? `${fmt(100 * m.critical / m.known)}%` : '–', `${m.critical} из ${fmt(m.known, 0)} замеров`, m.critical ? 'danger' : ''),
    card('Пациенты', fmt(new Set(rows.map(row => row.patient_id)).size, 0), 'Уникальных пациентов')
  ].join('');
  renderComparison(rows);
  renderTrend();
  renderDistribution();
}
// Сравнение имеет смысл только при наличии хотя бы двух групп.
function renderComparison(rows) {
  const summaries = {
    department: aggregate(rows, 'department'),
    doctor: aggregate(rows, 'doctor_short')
  };
  const available = Object.keys(summaries).filter(key => summaries[key].length > 1);
  const select = $('group');
  const previous = select.value;
  for (const option of select.options) {
    option.hidden = option.disabled = !available.includes(option.value);
  }
  const visible = available.length > 0;
  $('comparison-panel').hidden = !visible;
  $('overview-charts').classList.toggle('single-chart', !visible);
  if (!visible) {
    $('bars').replaceChildren();
    return;
  }
  select.value = available.includes(previous) ? previous : available[0];
  select.parentElement.hidden = available.length === 1;
  const metric = $('metric').value;
  const summary = summaries[select.value]
    .sort((a, b) => (b[metric] ?? -1) - (a[metric] ?? -1) || a.name.localeCompare(b.name, 'ru'));
  bars($('bars'), summary, metric, metric === 'avg' ? ' мин' : '', metric === 'avg' ? data.settings.wait_critical : null);
}
function renderTrend() {
  if (!canView('dashboard')) return;
  const period = $('period').value, metric = $('trendmetric').value;
  const points = trend(state.filtered, period, metric);
  lineChart($('line'), points, period, metric, data.settings.wait_critical);
  const suffix = metric === 'avg' ? ' мин' : '';
  $('trendnote').textContent = points.length > 1 ? `Начало: ${fmt(points[0].value)}${suffix} · конец: ${fmt(points.at(-1).value)}${suffix}` : '';
}
function renderDistribution() {
  if (!canView('dashboard')) return;
  const rows = state.filtered;
  const counts = Object.fromEntries(categories.map(([key]) => [key, 0]));
  rows.forEach(row => counts[row.waitStatus]++);
  $('distribution').innerHTML = rows.length ? `<div class="segment">${categories.map(([key, label, color]) => `<div title="${label}: ${counts[key]}" style="width:${100 * counts[key] / rows.length}%;background:${color}"></div>`).join('')}</div>
    <div class="legend">${categories.map(([key, label, color], i) => `<div class="legend-item"><span class="swatch" style="background:${color}"></span><span>${label}<small>${[$('wait').options[1].textContent,$('wait').options[2].textContent,$('wait').options[3].textContent,$('wait').options[4].textContent][i]}</small></span><b>${counts[key]} <small>${fmt(100 * counts[key] / rows.length)}%</small></b></div>`).join('')}</div>` : '<p class="empty">Нет данных</p>';
}
function renderRegistry() {
  if (!canView('registry')) return;
  const query = $('search').value.trim().toLocaleLowerCase('ru');
  const sort = $('sort').value;
  const wait = $('wait').value;
  const age = $('age').value;
  state.registry = filterAppointments(state.filtered, readFilters(true)).filter(row =>
    (wait === 'all' || row.waitStatus === wait) &&
    (age === 'all' || (age === 'senior' ? row.age >= data.settings.senior_age : row.age < data.settings.senior_age)) &&
    (!query || [row.appointment_id, row.patient_id, row.doctor, row.department]
      .some(value => String(value).toLocaleLowerCase('ru').includes(query)))
  );
  state.registry.sort((a, b) => {
    if (sort === 'date-desc') return b.appointment_date.localeCompare(a.appointment_date) || b.appointment_id - a.appointment_id;
    if (sort === 'date-asc') return a.appointment_date.localeCompare(b.appointment_date) || a.appointment_id - b.appointment_id;
    if (sort === 'id-asc') return a.appointment_id - b.appointment_id;
    return sort === 'wait-desc' ? b.wait - a.wait : a.wait - b.wait;
  });
  const { visible, index } = paginate(state.registry, state.pageIndex, Number($('pagesize').value));
  state.pageIndex = index;
  $('records').innerHTML = visible.map(row => `<tr><td>${row.appointment_id}</td><td class="nowrap">${dateFmt(row.appointment_date)}</td><td>${esc(row.department)}</td><td class="nowrap">${esc(row.doctor_short)}</td><td>№ ${row.patient_id}</td><td>${row.age}</td><td>${row.cabinet_number}</td><td>${fmt(row.wait)}</td><td>${badge(row.waitStatus)}</td></tr>`).join('') || empty(9);
}
function renderWorkload() {
  if (!canView('workload')) return;
  const filters = state.period;
  const rows = model.shifts.filter(row => matchesCommon(row, row.record_date, filters));
  const critical = rows.filter(row => workloadCategory(row) === 'critical').length;
  const average = mean(rows.map(row => row.patients_count));
  $('kcards').innerHTML = [card('Смены', fmt(rows.length, 0), 'За выбранный период'), card('Средняя нагрузка', fmt(average), 'Пациентов за смену'), card('Максимальная нагрузка', rows.length ? fmt(Math.max(...rows.map(row => row.patients_count)), 0) : '–', 'Пациентов за смену'), card('Критические смены', fmt(critical, 0), 'По действующим нормативам', critical ? 'danger' : '')].join('');
  const grouped = [...groupBy(rows, 'doctor_short')].map(([name, group]) => ({ name, avg: mean(group.map(row => row.patients_count)), threshold: workloadNorm(group[0]).plan })).sort((a, b) => b.avg - a.avg);
  $('workload-comparison-panel').hidden = grouped.length < 2;
  if (grouped.length > 1) bars($('kbars'), grouped, 'avg', ' чел.');
  else $('kbars').replaceChildren();
  $('workload-norms').innerHTML = data.Doctors.map(doctor => {
    const row = model.shifts.find(shift => shift.doctor_id === doctor.doctor_id);
    if (!row) return '';
    const norm = workloadNorm(row);
    return `<div><strong>${esc(fullName(doctor))}</strong><small>План: ${norm.plan} · предупреждение: от ${norm.warning} · критично: от ${norm.critical}</small></div>`;
  }).join('');
  const status = $('kstatus').value;
  state.shiftRegistry = rows.filter(row => status === 'all' || workloadCategory(row) === status);
  state.shiftRegistry.sort((a, b) => $('ksort').value === 'count' ? b.patients_count - a.patients_count || b.record_date.localeCompare(a.record_date) : b.record_date.localeCompare(a.record_date) || a.doctor_id - b.doctor_id);
  const { visible, index } = paginate(state.shiftRegistry, state.shiftPage, Number($('ksize').value), 'k');
  state.shiftPage = index;
  $('krecords').innerHTML = visible.map(row => `<tr><td>${dateFmt(row.record_date)}</td><td>${esc(row.doctor)}</td><td>${esc(row.specialty)}</td><td>${row.patients_count}</td><td title="Предупреждение: от ${workloadNorm(row).warning}; критично: от ${workloadNorm(row).critical}">${workloadNorm(row).plan}</td><td>${badge(workloadCategory(row))}</td></tr>`).join('') || empty(6);
}
function updateNavigation() {
  const links = [...document.querySelectorAll('.nav:not([hidden])')];
  if (!links.length) return;
  const sidebarHeight = document.querySelector('.sidebar').offsetHeight;
  document.documentElement.style.setProperty('--sidebar-height', `${sidebarHeight + 12}px`);
  const offset = window.innerWidth <= 650 && window.innerHeight > 450 ? sidebarHeight + 20 : 90;
  let active = links[0];
  for (const link of links) {
    if ($(link.dataset.section).getBoundingClientRect().top <= offset) active = link;
  }
  if (window.scrollY > 0 && window.innerHeight + window.scrollY >= document.documentElement.scrollHeight - 8) {
    active = links.at(-1);
  }
  for (const link of links) {
    const selected = link === active;
    link.classList.toggle('active', selected);
    if (selected) link.setAttribute('aria-current', 'location');
    else link.removeAttribute('aria-current');
  }
}

function bindEvents() {
  window.addEventListener('scroll', updateNavigation, { passive: true });
  window.addEventListener('resize', updateNavigation);
  window.addEventListener('hashchange', () => {
    const section = location.hash.slice(1);
    if (section && !canView(section)) history.replaceState(null, '', `#${roles[account.role].sections[0]}`);
    updateNavigation();
  });
  for (const id of ['from', 'to']) $(id).addEventListener('change', refresh);
  $('reset-dates').onclick = resetDates;
  $('brand-home').onclick = event => {
    event.preventDefault();
    window.scrollTo({ top: 0, behavior: 'smooth' });
  };
  const resetRegistry = () => { state.pageIndex = 0; renderRegistry(); };
  $('registry-department').onchange = () => { updateDoctors(); resetRegistry(); };
  $('registry-doctor').onchange = resetRegistry;
  for (const id of ['group', 'metric']) $(id).onchange = renderDashboard;
  for (const id of ['period', 'trendmetric']) $(id).onchange = renderTrend;
  $('search').oninput = () => { state.pageIndex = 0; renderRegistry(); };
  for (const id of ['sort', 'pagesize', 'wait', 'age']) $(id).onchange = () => { state.pageIndex = 0; renderRegistry(); };
  $('prev').onclick = () => { state.pageIndex--; renderRegistry(); };
  $('next').onclick = () => { state.pageIndex++; renderRegistry(); };
  for (const id of ['ksort', 'ksize', 'kstatus']) $(id).onchange = () => { state.shiftPage = 0; renderWorkload(); };
  $('kprev').onclick = () => { state.shiftPage--; renderWorkload(); };
  $('knext').onclick = () => { state.shiftPage++; renderWorkload(); };
  $('export-rows').onclick = () => canExport('registry') && downloadCSV('appointments.csv', ['ID', 'Дата', 'Отделение', 'Врач', 'Пациент ID', 'Возраст', 'Кабинет', 'Ожидание, мин', 'Статус'], state.registry.map(row => [row.appointment_id, row.appointment_date, row.department, row.doctor, row.patient_id, row.age, row.cabinet_number, row.wait, categoryLabel(row.waitStatus)]));
  $('export-kpi').onclick = () => canExport('workload') && downloadCSV('workload.csv', ['Дата', 'Врач', 'Специальность', 'Пациентов', 'План', 'Статус'], state.shiftRegistry.map(row => [row.record_date, row.doctor, row.specialty, row.patients_count, workloadNorm(row).plan, categoryLabel(workloadCategory(row))]));
}
function showAuth(passwordChange = false, forced = false) {
  document.querySelector('.sidebar').hidden = true;
  document.querySelector('main').hidden = true;
  $('auth-screen').hidden = false;
  $('login-form').hidden = passwordChange;
  $('register-form').hidden = true;
  $('auth-notice').hidden = true;
  $('password-form').hidden = !passwordChange;
  $('auth-title').textContent = passwordChange ? 'Смена пароля' : 'Вход в систему';
  $('auth-description').textContent = passwordChange ? 'Введите текущий и новый пароль.' : 'Введите свой логин и пароль.';
  $('password-cancel').textContent = forced ? 'Выйти' : 'Назад';
  $('password-cancel').onclick = forced ? logout : () => location.reload();
  $('auth-error').hidden = true;
}

async function passwordPolicy() {
  try {
    const {password_min} = await api('public-config');
    for (const id of ['register-password','register-repeat','new-password','repeat-password']) {
      $(id).minLength = password_min;
      $(id).placeholder = `Не менее ${password_min} символов`;
    }
  } catch {}
}
$('open-register').onclick = () => {
  $('login-form').hidden = true;
  $('register-form').hidden = false;
  $('auth-title').textContent = 'Регистрация';
  $('auth-description').textContent = 'Доступ к системе выдаёт главный врач.';
  $('auth-error').hidden = $('auth-notice').hidden = true;
  passwordPolicy();
};
$('back-login').onclick = () => showAuth();
$('register-form').onsubmit = async event => {
  event.preventDefault();
  if ($('register-password').value !== $('register-repeat').value) return authError('Пароли не совпадают');
  event.submitter.disabled = true;
  try {
    await api('register','POST',{name:$('register-name').value,login:$('register-login').value,password:$('register-password').value});
    $('login').value = $('register-login').value;
    $('register-form').reset();
    showAuth();
    $('auth-notice').textContent = 'Заявка отправлена. После подтверждения главным врачом войдите с указанным паролем.';
    $('auth-notice').hidden = false;
  } catch(error) { authError(error.message); }
  finally { event.submitter.disabled = false; }
};

function authError(text) {
  $('auth-error').textContent = text;
  $('auth-error').hidden = false;
}

async function logout() {
  try { await api('logout', 'POST'); location.replace('/'); }
  catch (error) { alert(error.message); }
}

$('login-form').onsubmit = async event => {
  event.preventDefault();
  event.submitter.disabled = true;
  try {
    await api('login', 'POST', {login: $('login').value, password: $('password').value});
    location.replace('/');
  } catch (error) { authError(error.message); event.submitter.disabled = false; }
};

$('password-form').onsubmit = async event => {
  event.preventDefault();
  if ($('new-password').value !== $('repeat-password').value) {
    authError('Пароли не совпадают'); return;
  }
  event.submitter.disabled = true;
  try {
    await api('password', 'POST', {current: $('current').value, new: $('new-password').value});
    location.replace('/');
  } catch (error) { authError(error.message); event.submitter.disabled = false; }
};

async function checkSession() {
  try {
    const current = await api('me');
    if (current.id !== account.id || current.role !== account.role || current.must_change ||
        current.department_id !== account.department_id || current.doctor_id !== account.doctor_id) {
      location.reload(); return;
    }
    if (account.role !== 'technical' && $('auth-screen').hidden) {
      const latest = await api('data');
      if (JSON.stringify(latest.norms) !== JSON.stringify(data.norms) || JSON.stringify(latest.settings) !== JSON.stringify(data.settings)) {
        data = latest;
        model = prepare(data);
        applySettings(true);
        refresh();
      }
    }
  } catch (error) {
    if (error.status === 401 || error.status === 403) location.replace('/');
  }
}

async function init() {
  try {
    await passwordPolicy();
    try { account = await api('me'); }
    catch (error) {
      showAuth();
      if (error.status !== 401) authError(error.message);
      return;
    }
    if (account.must_change) { showAuth(true, true); return; }
    if (account.role === 'technical') {
      applyAccount();
      await initAdmin(account);
      $('admin-content').hidden = false;
    } else {
      data = await api('data');
      applyAccount();
      setupClinical();
      $('content').hidden = false;
      if (account.role === 'chief') { await initAdmin(account); $('admin-content').hidden = false; }
    }
    $('loading').hidden = true;
    $('dbstatus').textContent = 'База подключена';
    $('logout').onclick = logout;
    $('change-password').onclick = () => { showAuth(true); passwordPolicy(); };
    $('brand-home').onclick = event => { event.preventDefault(); window.scrollTo({top:0,behavior:'smooth'}); };
    document.querySelector('.sidebar').hidden = false;
    document.querySelector('main').hidden = false;
    if (account.role === 'technical') {
      window.addEventListener('scroll', updateNavigation, {passive:true});
      window.addEventListener('resize', updateNavigation);
    }
    if (canView(location.hash.slice(1))) $(location.hash.slice(1)).scrollIntoView({behavior:'instant'});
    else history.replaceState(null, '', '#' + roles[account.role].sections[0]);
    updateNavigation();
    document.addEventListener('visibilitychange', () => { if (!document.hidden) checkSession(); });
    window.addEventListener('pageshow', event => { if (event.persisted) checkSession(); });
    const poll = async () => { await checkSession(); setTimeout(poll, (data?.settings?.refresh_seconds ?? 30)*1000); };
    setTimeout(poll,(data?.settings?.refresh_seconds ?? 30)*1000);
  } catch (error) {
    showAuth();
    authError(error.message);
    console.error(error);
  }
}
init();
