import { api, fields } from './api.js';

export default function Login({ signIn, say, fail }) {
  async function useKey(e) {
    e.preventDefault();
    say('');
    try { await signIn(fields(e.target).key.trim()); } catch (err) { fail(err); }
  }

  async function createTenant(e) {
    e.preventDefault();
    say('');
    const { name, token } = fields(e.target);
    try {
      const t = await api('/admin/tenants', { method: 'POST', body: { name }, headers: { 'X-Admin-Token': token } });
      say(`Tenant created. Copy this API key now, it is shown only once: ${t.api_key}`);
      await signIn(t.api_key);
    } catch (err) { fail(err); }
  }

  return (
    <main>
      <form onSubmit={useKey}>
        <h2>Sign in</h2>
        <label>Tenant API key <input name="key" type="password" placeholder="whk_..." required /></label>
        <button>Sign in</button>
      </form>
      <form onSubmit={createTenant}>
        <h2>Create a tenant</h2>
        <label>Name <input name="name" required maxLength={200} /></label>
        <label>Admin token <input name="token" type="password" required /></label>
        <button>Create tenant</button>
      </form>
    </main>
  );
}
