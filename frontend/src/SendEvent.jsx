import { fields } from './api.js';

export default function SendEvent({ call, say, fail }) {
  async function send(e) {
    e.preventDefault();
    say('');
    const f = fields(e.target);
    let payload;
    try { payload = JSON.parse(f.payload); } catch { return say('Payload is not valid JSON.', true); }
    try {
      const r = await call('/v1/events', {
        method: 'POST', body: { type: f.type, payload },
        headers: f.idem ? { 'Idempotency-Key': f.idem } : {},
      });
      say(r.idempotent_replay
        ? `Already sent with this key: ${r.id}. Nothing new was queued.`
        : `Event sent: ${r.id}. Deliveries queued: ${r.delivery_ids.length}.`);
    } catch (err) { fail(err); }
  }

  return (
    <section>
      <form onSubmit={send}>
        <label>Event type <input name="type" defaultValue="payment.succeeded" required /></label>
        <label>Payload (JSON object) <textarea name="payload" rows={8} defaultValue='{ "order": 1, "amount": 100 }' /></label>
        <label>Idempotency key (optional) <input name="idem" maxLength={255} /></label>
        <button>Send event</button>
      </form>
    </section>
  );
}
