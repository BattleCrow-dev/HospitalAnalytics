// Все данные и настройки загружаются с сервера после входа.
export class ApiError extends Error {
  constructor(message, status) { super(message); this.status = status; }
}

export async function api(path, method = 'GET', body) {
  const response = await fetch('/api/' + path, {
    method, credentials: 'same-origin', cache: 'no-store',
    headers: { 'Content-Type': 'application/json', 'X-Clinic-Request': '1' },
    ...(body !== undefined ? { body: JSON.stringify(body) } : {})
  });
  const result = await response.json();
  if (!response.ok) throw new ApiError(typeof result.detail === 'string' ? result.detail : 'Проверьте заполнение полей', response.status);
  return result;
}
