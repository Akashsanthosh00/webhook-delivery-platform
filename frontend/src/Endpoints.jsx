import { useCallback, useEffect, useState } from 'react';
import { fields } from './api.js';

export default function Endpoints({ call, say, fail }) {
  const [list, setList] = useState(null);

  const load = useCallback(async () => {
    try {
      const all = await call('/v1/endpoints?limit=200');
      setList(all.filter((e) => e.disabled_reason !== 'deleted by user'));
    } catch (err) { fail(err); }
  }, [call, fail]);

  useEffect(() => { load(); }, [load]);

  async function add(e) {
    e.preventDefault();
    say('');
    const form = e.target;
    const f = fields(form);
    try {
      const ep = await call('/v1/endpoints', { method: 'POST', body: {
        url: f.url,
        event_types: f.types.split(',').map((s) => s.trim()).filter(Boolean),
        description: f.description || null,
        secret: f.secret || null,
      } });
      form.reset();
      say(`Endpoint added. Signing secret: ${ep.secret}`);
      await load();
    } catch (err) { fail(err); }
  }

  async function act(ep, action) {
    say('');
    const path = `/v1/endpoints/${ep.id}`;
    try {
      if (action === 'delete') {
        if (!confirm('Delete this endpoint?')) return;
        await call(path, { method: 'DELETE' });
      } else if (action === 'rotate') {
        if (!confirm('Rotate the secret? The old one stops working.')) return;
        const r = await call(`${path}/rotate-secret`, { method: 'POST' });
        say(`New signing secret: ${r.secret}`);
      } else {
        await call(path, { method: 'PATCH', body: { is_active: !ep.is_active } });
      }
      await load();
    } catch (err) { fail(err); }
  }

  return (
    <section>
      <form onSubmit={add}>
        <label>URL <input name="url" type="url" required /></label>
        <label>Event types <input name="types" defaultValue="*" required /></label>
        <label>Description <input name="description" maxLength={500} /></label>
        <label>Signing secret (optional) <input name="secret" placeholder="whsec_..." minLength={24} /></label>
        <button>Add endpoint</button>
      </form>
      <div className="scroll"><table>
        <thead><tr><th>URL</th><th>Event types</th><th>State</th><th>Failures</th><th>Actions</th></tr></thead>
        <tbody>
          {list?.map((ep) => (
            <tr key={ep.id}>
              <td>{ep.url}<br /><small>{ep.description}</small></td>
              <td>{ep.event_types.join(', ')}</td>
              <td className={ep.is_active ? 'active' : 'disabled'}>{ep.is_active ? 'Active' : `Disabled: ${ep.disabled_reason}`}</td>
              <td>{ep.consecutive_failures}</td>
              <td>
                <button onClick={() => act(ep, 'toggle')}>{ep.is_active ? 'Disable' : 'Enable'}</button>
                <button onClick={() => act(ep, 'rotate')}>Rotate secret</button>
                <button onClick={() => act(ep, 'delete')}>Delete</button>
              </td>
            </tr>
          ))}
          {list?.length === 0 && <tr><td colSpan={5}>No endpoints yet. Add one above.</td></tr>}
        </tbody>
      </table></div>
    </section>
  );
}
