import { useCallback, useState } from 'react';
import { api } from './api.js';
import Login from './Login.jsx';
import Deliveries from './Deliveries.jsx';
import Endpoints from './Endpoints.jsx';
import SendEvent from './SendEvent.jsx';

const TABS = { deliveries: ['Deliveries', Deliveries], endpoints: ['Endpoints', Endpoints], send: ['Send event', SendEvent] };

export default function App() {
  const [key, setKey] = useState(() => sessionStorage.getItem('apiKey'));
  const [tab, setTab] = useState('deliveries');
  const [msg, setMsg] = useState({ text: '' });

  const say = useCallback((text, error) => setMsg({ text, error }), []);
  const signOut = useCallback(() => {
    sessionStorage.removeItem('apiKey');
    setKey(null);
    setTab('deliveries');
  }, []);
  const fail = useCallback((err) => {
    if (err.status === 401) signOut();
    say(err.message, true);
  }, [say, signOut]);
  const call = useCallback((path, opts) => api(path, { ...opts, key }), [key]);

  async function signIn(k) {
    await api('/v1/endpoints?limit=1', { key: k });
    sessionStorage.setItem('apiKey', k);
    setKey(k);
  }

  const Page = TABS[tab][1];
  return (
    <>
      <header>
        <h1>Webhook Delivery Console</h1>
        {key && <button className="quiet" onClick={() => { say(''); signOut(); }}>Sign out</button>}
      </header>
      {msg.text && <p id="msg" role="status" className={msg.error ? 'error' : ''}>{msg.text}</p>}
      {!key ? <Login signIn={signIn} say={say} fail={fail} /> : (
        <main>
          <nav>
            {Object.entries(TABS).map(([id, [label]]) => (
              <button key={id} aria-current={id === tab ? 'page' : undefined}
                onClick={() => { say(''); setTab(id); }}>{label}</button>
            ))}
          </nav>
          <Page call={call} say={say} fail={fail} />
        </main>
      )}
    </>
  );
}
