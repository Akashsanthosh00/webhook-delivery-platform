import { useCallback, useEffect, useRef, useState } from 'react';
import { when } from './api.js';

export default function Deliveries({ call, say, fail }) {
  const [status, setStatus] = useState('');
  const [rows, setRows] = useState(null);
  const [openId, setOpenId] = useState(null);
  const [detail, setDetail] = useState(null);
  const latest = useRef(0);

  const load = useCallback(async () => {
    const request = ++latest.current;
    try {
      const [list, events, endpoints, one] = await Promise.all([
        call(`/v1/deliveries?limit=50${status && '&status=' + status}`),
        call('/v1/events?limit=200'),
        call('/v1/endpoints?limit=200'),
        openId ? call(`/v1/deliveries/${openId}`) : null,
      ]);
      if (request !== latest.current) return; // a newer load has started
      const types = Object.fromEntries(events.map((e) => [e.id, e.type]));
      const urls = Object.fromEntries(endpoints.map((e) => [e.id, e.url]));
      setRows(list.map((d) => ({ ...d, type: types[d.event_id] || d.event_id, url: urls[d.endpoint_id] || d.endpoint_id })));
      setDetail(one);
    } catch (err) { fail(err); }
  }, [call, fail, status, openId]);

  useEffect(() => {
    load();
    const timer = setInterval(() => !document.hidden && load(), 5000);
    return () => { clearInterval(timer); latest.current++; };
  }, [load]);

  async function replay(id) {
    say('');
    try {
      await call(`/v1/deliveries/${id}/replay`, { method: 'POST' });
      if (id === openId) await load(); else setOpenId(id);
    } catch (err) { fail(err); }
  }

  return (
    <section>
      <label className="inline">Status
        <select value={status} onChange={(e) => setStatus(e.target.value)}>
          <option value="">All</option><option>pending</option><option>retrying</option>
          <option>succeeded</option><option>dead</option>
        </select>
      </label>
      <div className="scroll"><table>
        <thead><tr><th>Status</th><th>Event</th><th>Endpoint</th><th>Attempts</th><th>Code</th><th>Created</th><th>Actions</th></tr></thead>
        <tbody>
          {rows?.map((d) => (
            <tr key={d.id}>
              <td className={d.status}>{d.status}</td><td>{d.type}</td><td>{d.url}</td>
              <td>{d.attempts}</td><td>{d.last_status_code ?? '-'}</td><td>{when(d.created_at)}</td>
              <td>
                <button onClick={() => setOpenId(d.id)}>View</button>
                <button disabled={!['dead', 'succeeded'].includes(d.status)} onClick={() => replay(d.id)}>Replay</button>
              </td>
            </tr>
          ))}
          {rows?.length === 0 && <tr><td colSpan={7}>No deliveries yet. Send an event to create one.</td></tr>}
          {!rows && <tr><td colSpan={7}>Loading...</td></tr>}
        </tbody>
      </table></div>
      {detail && detail.id === openId && (
        <>
          <h2>Attempts for {detail.id}</h2>
          {detail.status === 'retrying' && <p>Next attempt: {when(detail.next_attempt_at)}</p>}
          <ol>
            {detail.attempt_logs.map((a) => (
              <li key={a.attempt_number + a.created_at}>
                <b>Attempt {a.attempt_number}</b>: {a.status_code ?? 'no response'}, {a.latency_ms} ms, {when(a.created_at)}
                <pre>{[a.error, a.response_snippet].filter(Boolean).join('\n')}</pre>
              </li>
            ))}
            {detail.attempt_logs.length === 0 && <li>No attempts yet.</li>}
          </ol>
        </>
      )}
    </section>
  );
}
