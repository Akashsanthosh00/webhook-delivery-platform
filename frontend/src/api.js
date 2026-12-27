export async function api(path, { key, method = 'GET', body, headers = {} } = {}) {
  if (key) headers['X-API-Key'] = key;
  if (body) headers['Content-Type'] = 'application/json';
  const res = await fetch(path, { method, headers, body: body && JSON.stringify(body) });
  const data = await res.json().catch(() => null);
  if (!res.ok) {
    const d = data?.detail;
    const text = Array.isArray(d) ? d.map((e) => `${e.loc.at(-1)}: ${e.msg}`).join('; ') : d;
    throw Object.assign(new Error(text || `Request failed (${res.status})`), { status: res.status });
  }
  return data;
}

export const when = (v) => new Date(v).toLocaleString();
export const fields = (form) => Object.fromEntries(new FormData(form));
