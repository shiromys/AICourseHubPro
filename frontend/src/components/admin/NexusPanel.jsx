import React, { useCallback, useEffect, useState } from 'react';
import axios from 'axios';
import API_BASE_URL from '../../config';
import { Loader2, Copy, Check, KeyRound, RefreshCcw, Ban, Eye, Send, Plus, X, ShieldCheck, Link2 } from 'lucide-react';

const authHeaders = () => ({ Authorization: `Bearer ${localStorage.getItem('token')}` });
const fmt = (iso, empty = 'Never') => iso ? new Date(iso).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' }) : empty;
const errText = (e, fallback) => e.response?.data?.msg || fallback;

const SCOPE_INFO = {
  'support': { label: 'Support', help: 'Read and answer tickets, look up users, see their courses and progress, change ticket status.' },
  'billing:read': { label: 'Billing (view only)', help: 'See a user\'s plan, purchases and refunds. Never card or bank details. Cannot change anything.' },
  'activity:read': { label: 'Activity (view only)', help: 'See a user\'s sign-ins, purchases and learning events. Never IP addresses. Cannot change anything.' },
};
const STATUS_STYLE = {
  active: 'bg-green-100 text-green-700 border-green-200', expiring: 'bg-yellow-100 text-yellow-700 border-yellow-200',
  expired: 'bg-gray-100 text-gray-500 border-gray-200', revoked: 'bg-red-100 text-red-600 border-red-200',
  delivered: 'bg-green-100 text-green-700 border-green-200', pending: 'bg-yellow-100 text-yellow-700 border-yellow-200', failed: 'bg-red-100 text-red-600 border-red-200',
};

const Badge = ({ value }) => <span className={`px-2 py-0.5 rounded text-xs font-bold border capitalize ${STATUS_STYLE[value] || 'bg-gray-100 text-gray-600 border-gray-200'}`}>{value}</span>;
const Card = ({ title, children, right }) => (
  <div className="bg-white rounded-xl border border-gray-200 shadow-sm overflow-hidden">
    <div className="px-5 py-4 border-b border-gray-200 flex items-center justify-between gap-3">
      <h3 className="font-bold text-gray-900">{title}</h3>{right}
    </div>
    <div className="p-5 space-y-4">{children}</div>
  </div>
);

const CopyField = ({ value, secret = false }) => {
  const [done, setDone] = useState(false);
  const copy = async () => {
    try { await navigator.clipboard.writeText(value); }
    catch { const t = document.createElement('textarea'); t.value = value; document.body.appendChild(t); t.select(); document.execCommand('copy'); t.remove(); }
    setDone(true); setTimeout(() => setDone(false), 1500);
  };
  return (
    <div className="flex items-stretch gap-2">
      <code className={`flex-1 min-w-0 px-3 py-2 bg-gray-50 border border-gray-200 rounded-lg text-sm text-gray-800 break-all ${secret ? 'select-all' : ''}`}>{value}</code>
      <button onClick={copy} className="px-3 border border-gray-200 rounded-lg text-gray-600 hover:bg-gray-50 flex items-center gap-1 text-sm font-bold shrink-0">
        {done ? <><Check size={14} className="text-green-600" /> Copied</> : <><Copy size={14} /> Copy</>}
      </button>
    </div>
  );
};

const NexusPanel = () => {
  const [data, setData] = useState(null);
  const [calls, setCalls] = useState({ items: [], total: 0 });
  const [deliveries, setDeliveries] = useState([]);
  const [loading, setLoading] = useState(true);
  const [msg, setMsg] = useState(null);                       // { ok: bool, text }
  const [label, setLabel] = useState('Nexus');
  const [scopes, setScopes] = useState(['support', 'billing:read', 'activity:read']);
  const [creating, setCreating] = useState(false);
  const [newKey, setNewKey] = useState(null);                 // { key, title } - shown once
  const [webhookUrl, setWebhookUrl] = useState('');
  const [secret, setSecret] = useState(null);
  const [secretIn, setSecretIn] = useState('');
  const [ipList, setIpList] = useState('');
  const [history, setHistory] = useState(365);
  const [busy, setBusy] = useState('');

  const load = useCallback(async () => {
    try {
      const [o, c, d] = await Promise.all([
        axios.get(`${API_BASE_URL}/api/admin/nexus`, { headers: authHeaders() }),
        axios.get(`${API_BASE_URL}/api/admin/nexus/calls`, { headers: authHeaders(), params: { per_page: 15 } }),
        axios.get(`${API_BASE_URL}/api/admin/nexus/deliveries`, { headers: authHeaders() }),
      ]);
      setData(o.data); setCalls(c.data); setDeliveries(d.data.items);
      setWebhookUrl(o.data.config.webhook_url); setIpList(o.data.config.ip_allowlist); setHistory(o.data.config.history_days);
    } catch (e) { setMsg({ ok: false, text: errText(e, 'Could not load the Nexus settings.') }); }
    finally { setLoading(false); }
  }, []);
  useEffect(() => { load(); }, [load]);

  const run = async (name, fn, okText) => {
    setBusy(name); setMsg(null);
    try { const r = await fn(); if (okText) setMsg({ ok: true, text: okText }); await load(); return r; }
    catch (e) { setMsg({ ok: false, text: errText(e, 'That did not work. Please try again.') }); }
    finally { setBusy(''); }
  };

  const createKey = () => run('create', async () => {
    const r = await axios.post(`${API_BASE_URL}/api/admin/nexus/keys`, { label, scopes }, { headers: authHeaders() });
    setNewKey({ key: r.data.key, title: `Key "${label}" created` }); setCreating(false);
  });
  const rotate = (k) => {
    if (!window.confirm(`Create a replacement for "${k.label}"?\n\nThe old key keeps working for 24 hours so the Nexus can switch over without any downtime, then stops.`)) return;
    return run('rotate' + k.id, async () => {
      const r = await axios.post(`${API_BASE_URL}/api/admin/nexus/keys/${k.id}/rotate`, { grace_hours: 24 }, { headers: authHeaders() });
      setNewKey({ key: r.data.key, title: `Replacement for "${k.label}" created` });
    });
  };
  const revoke = (k) => {
    if (!window.confirm(`Stop "${k.label}" (${k.prefix}…) working right now?\n\nThe Nexus loses access with this key immediately.`)) return;
    return run('revoke' + k.id, () => axios.post(`${API_BASE_URL}/api/admin/nexus/keys/${k.id}/revoke`, {}, { headers: authHeaders() }), 'Key stopped.');
  };
  const saveWebhook = () => run('webhook', () => axios.put(`${API_BASE_URL}/api/admin/nexus/config`, { webhook_url: webhookUrl }, { headers: authHeaders() }), 'Webhook address saved.');
  const saveSecurity = () => run('security', () => axios.put(`${API_BASE_URL}/api/admin/nexus/config`, { ip_allowlist: ipList, history_days: Number(history) }, { headers: authHeaders() }), 'Security settings saved.');
  const saveSecret = () => run('secretin', async () => {
    await axios.put(`${API_BASE_URL}/api/admin/nexus/config`, { webhook_secret: secretIn }, { headers: authHeaders() });
    setSecretIn(''); setSecret(null);
  }, 'Signing secret saved.');
  const reveal = () => run('reveal', async () => { const r = await axios.get(`${API_BASE_URL}/api/admin/nexus/webhook-secret`, { headers: authHeaders() }); setSecret(r.data.secret); });
  const regenerate = () => {
    if (!window.confirm('Create a new signing secret?\n\nThe old one stops working. Give the new secret to the Nexus team straight away, or its updates will be rejected.')) return;
    return run('regen', async () => { const r = await axios.post(`${API_BASE_URL}/api/admin/nexus/webhook-secret/regenerate`, {}, { headers: authHeaders() }); setSecret(r.data.secret); }, 'New signing secret created.');
  };
  const sendTest = () => run('test', async () => {
    const r = await axios.post(`${API_BASE_URL}/api/admin/nexus/webhook-test`, {}, { headers: authHeaders() });
    const d = r.data.delivery;
    setMsg(d.status === 'delivered' ? { ok: true, text: 'Test sent and the Nexus accepted it.' } : { ok: false, text: `Test not accepted: ${d.last_error || 'no answer'}` });
  });
  const retry = (d) => run('retry' + d.id, () => axios.post(`${API_BASE_URL}/api/admin/nexus/deliveries/${d.id}/retry`, {}, { headers: authHeaders() }), 'Retried.');
  const toggleScope = (s) => setScopes(cur => cur.includes(s) ? cur.filter(x => x !== s) : [...cur, s]);

  if (loading) return <div className="py-16 text-center"><Loader2 className="animate-spin inline text-red-600" /></div>;
  if (!data) return msg ? <div className="p-3 rounded-lg bg-red-50 text-red-700 text-sm font-semibold border border-red-200">{msg.text}</div> : null;
  const st = data.stats;
  const activeKeys = data.keys.filter(k => k.status === 'active' || k.status === 'expiring');

  return (
    <div className="space-y-6 max-w-5xl">
      {msg && <div className={`p-3 rounded-lg text-sm font-semibold border ${msg.ok ? 'bg-green-50 text-green-700 border-green-200' : 'bg-red-50 text-red-700 border-red-200'}`}>{msg.text}</div>}

      <Card title="1. Connection details for the Nexus team" right={data.environment && <span className="text-xs font-bold px-2 py-1 rounded bg-gray-100 text-gray-600 uppercase">{data.environment}</span>}>
        <p className="text-sm text-gray-600">Give the Nexus team these three things. The Nexus uses them to read {data.app_name} support data and to send replies through {data.app_name}'s own email.</p>
        <div>
          <p className="text-xs font-bold text-gray-500 uppercase mb-1">Support API address</p>
          <CopyField value={data.support_api_url} />
        </div>
        <div className="grid sm:grid-cols-2 gap-3">
          <div className="flex items-start gap-2 text-sm"><span className="font-bold text-red-600">2.</span><span className="text-gray-700"><b>API key</b>: create one in section 2 below. It is shown only once, so copy it straight into your password manager.</span></div>
          <div className="flex items-start gap-2 text-sm"><span className="font-bold text-red-600">3.</span><span className="text-gray-700"><b>Signing secret</b>: from section 3 below. The Nexus uses it to confirm updates really came from {data.app_name}.</span></div>
        </div>
        <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 pt-2">
          {[['Calls in last 24h', st.calls_24h], ['Last call', fmt(st.last_call_at)], ['Open tickets', st.open_tickets], ['Updates failed to send', st.failed_deliveries]].map(([l, v]) => (
            <div key={l} className="bg-gray-50 border border-gray-200 rounded-lg p-3"><p className="text-xs text-gray-500">{l}</p><p className={`font-bold ${l.startsWith('Updates') && v > 0 ? 'text-red-600' : 'text-gray-900'}`}>{v}</p></div>
          ))}
        </div>
      </Card>

      <Card title="2. API keys" right={<button onClick={() => setCreating(c => !c)} className="px-3 py-1.5 bg-red-600 text-white rounded-lg text-sm font-bold flex items-center gap-1"><Plus size={14} /> New key</button>}>
        <p className="text-sm text-gray-600">A key lets the Nexus in. Use a separate key for staging and for production. Keys can only do what you tick below, and can never delete users, take payments, give refunds or see passwords or card details.</p>
        {creating && (
          <div className="border border-gray-200 rounded-lg p-4 space-y-3 bg-gray-50">
            <label className="block text-xs font-bold text-gray-500 uppercase">Name
              <input value={label} onChange={e => setLabel(e.target.value)} maxLength={100} placeholder="e.g. Nexus - production" className="mt-1 w-full border border-gray-300 rounded-lg px-3 py-2 text-sm font-normal normal-case text-gray-900" /></label>
            <div className="space-y-2">
              {Object.entries(SCOPE_INFO).map(([s, i]) => (
                <label key={s} className="flex items-start gap-2 text-sm cursor-pointer">
                  <input type="checkbox" checked={scopes.includes(s)} onChange={() => toggleScope(s)} className="mt-1" />
                  <span><b className="text-gray-900">{i.label}</b><br /><span className="text-gray-500">{i.help}</span></span>
                </label>
              ))}
            </div>
            <div className="flex gap-2">
              <button disabled={busy === 'create' || !label.trim() || scopes.length === 0} onClick={createKey} className="px-4 py-2 bg-red-600 text-white rounded-lg text-sm font-bold disabled:opacity-50 flex items-center gap-1">
                {busy === 'create' ? <Loader2 size={14} className="animate-spin" /> : <KeyRound size={14} />} Create key</button>
              <button onClick={() => setCreating(false)} className="px-4 py-2 border border-gray-300 rounded-lg text-sm font-bold text-gray-600">Cancel</button>
            </div>
          </div>
        )}
        <div className="overflow-x-auto">
          <table className="w-full text-left text-sm min-w-[720px]">
            <thead className="bg-gray-100 text-gray-600 text-xs uppercase font-bold"><tr><th className="px-4 py-3">Name</th><th className="px-4 py-3">Permissions</th><th className="px-4 py-3">Status</th><th className="px-4 py-3">Last used</th><th className="px-4 py-3 text-right">Actions</th></tr></thead>
            <tbody className="divide-y divide-gray-100">
              {data.keys.length === 0 && <tr><td colSpan={5} className="px-4 py-8 text-center text-gray-500">No keys yet. Create one to connect the Nexus.</td></tr>}
              {data.keys.map(k => (
                <tr key={k.id} className={k.status === 'revoked' || k.status === 'expired' ? 'opacity-60' : ''}>
                  <td className="px-4 py-3"><div className="font-bold text-gray-900">{k.label}</div><div className="text-xs text-gray-400 font-mono">{k.prefix}…</div></td>
                  <td className="px-4 py-3 text-gray-600">{k.scopes.map(s => SCOPE_INFO[s]?.label || s).join(', ')}</td>
                  <td className="px-4 py-3"><Badge value={k.status} />{k.status === 'expiring' && <div className="text-xs text-gray-500 mt-1">stops {fmt(k.expires_at)}</div>}</td>
                  <td className="px-4 py-3 text-gray-500">{fmt(k.last_used_at)}{k.last_used_ip && <div className="text-xs text-gray-400">{k.last_used_ip}</div>}</td>
                  <td className="px-4 py-3 text-right whitespace-nowrap">
                    {(k.status === 'active' || k.status === 'expiring') && <>
                      <button disabled={!!busy} onClick={() => rotate(k)} title="Replace this key (old one keeps working for 24 hours)" className="p-2 bg-blue-50 text-blue-600 rounded hover:bg-blue-100 mr-2"><RefreshCcw size={16} /></button>
                      <button disabled={!!busy} onClick={() => revoke(k)} title="Stop this key now" className="p-2 bg-red-50 text-red-600 rounded hover:bg-red-100"><Ban size={16} /></button></>}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <p className="text-xs text-gray-500">Good practice: replace each key every 90 days. {activeKeys.length === 0 ? 'No key is working at the moment.' : `${activeKeys.length} key${activeKeys.length === 1 ? ' is' : 's are'} working.`}</p>
      </Card>

      <Card title="3. Live updates to the Nexus (webhook)">
        <p className="text-sm text-gray-600">So support staff see new tickets within seconds, {data.app_name} sends a short signed message to an address the Nexus team gives you. Events sent: {data.webhook.events.join(', ')}.</p>
        <div>
          <p className="text-xs font-bold text-gray-500 uppercase mb-1">Nexus address for updates (must start with https://)</p>
          <div className="flex gap-2">
            <input value={webhookUrl} onChange={e => setWebhookUrl(e.target.value)} placeholder="https://nexus.yourcompany.com/webhooks/aicoursehubpro" className="flex-1 border border-gray-300 rounded-lg px-3 py-2 text-sm" />
            <button disabled={busy === 'webhook'} onClick={saveWebhook} className="px-4 py-2 bg-red-600 text-white rounded-lg text-sm font-bold disabled:opacity-50">Save</button>
          </div>
        </div>
        <div>
          <p className="text-xs font-bold text-gray-500 uppercase mb-1">Signing secret</p>
          {secret ? <CopyField value={secret} secret /> : (
            <button onClick={reveal} disabled={busy === 'reveal'} className="px-3 py-2 border border-gray-300 rounded-lg text-sm font-bold text-gray-700 flex items-center gap-1"><Eye size={14} /> Show secret</button>)}
          <p className="text-xs text-gray-500 mt-1">Each update carries an <code>{data.webhook.signature_header}</code> header. The Nexus checks it with this secret. Viewing it is recorded in the Audit Logs.</p>
          <p className="text-xs font-bold text-gray-500 uppercase mt-3 mb-1">Or paste the secret the Nexus gave you</p>
          <div className="flex gap-2">
            <input type="password" autoComplete="off" value={secretIn} onChange={e => setSecretIn(e.target.value)} placeholder="Paste the Nexus signing secret" className="flex-1 border border-gray-300 rounded-lg px-3 py-2 text-sm" />
            <button disabled={busy === 'secretin' || secretIn.trim().length < 16} onClick={saveSecret} className="px-4 py-2 bg-red-600 text-white rounded-lg text-sm font-bold disabled:opacity-50">Save secret</button>
          </div>
        </div>
        <div className="flex flex-wrap gap-2">
          <button onClick={sendTest} disabled={busy === 'test' || !data.config.webhook_url} className="px-3 py-2 bg-gray-900 text-white rounded-lg text-sm font-bold disabled:opacity-50 flex items-center gap-1">{busy === 'test' ? <Loader2 size={14} className="animate-spin" /> : <Send size={14} />} Send a test update</button>
          <button onClick={regenerate} disabled={!!busy} className="px-3 py-2 border border-gray-300 rounded-lg text-sm font-bold text-gray-700 flex items-center gap-1"><RefreshCcw size={14} /> Create a new secret</button>
        </div>
        {deliveries.length > 0 && (
          <div className="overflow-x-auto"><table className="w-full text-left text-sm min-w-[600px]">
            <thead className="bg-gray-100 text-gray-600 text-xs uppercase font-bold"><tr><th className="px-4 py-2">Update</th><th className="px-4 py-2">Status</th><th className="px-4 py-2">Tries</th><th className="px-4 py-2">Detail</th><th className="px-4 py-2" /></tr></thead>
            <tbody className="divide-y divide-gray-100">{deliveries.slice(0, 10).map(d => (
              <tr key={d.id}><td className="px-4 py-2"><div className="font-bold text-gray-900">{d.event}</div><div className="text-xs text-gray-400">{fmt(d.created_at)}</div></td>
                <td className="px-4 py-2"><Badge value={d.status} /></td><td className="px-4 py-2 text-gray-600">{d.attempts}</td>
                <td className="px-4 py-2 text-gray-500 text-xs">{d.last_error || (d.status === 'pending' && d.next_attempt_at ? `next try ${fmt(d.next_attempt_at)}` : '')}</td>
                <td className="px-4 py-2 text-right">{d.status !== 'delivered' && <button onClick={() => retry(d)} disabled={!!busy} className="text-xs font-bold text-blue-600 hover:underline">Retry now</button>}</td></tr>))}</tbody>
          </table></div>)}
        <p className="text-xs text-gray-500">If the Nexus is down, failed updates are retried automatically for about two days (needs the scheduled job that is set up with CRON_SECRET: call <code>POST /api/nexus/cron/webhooks</code> every 5 minutes). Anything missed can also be caught up by the Nexus.</p>
      </Card>

      <Card title="4. Security" right={<ShieldCheck size={18} className="text-green-600" />}>
        <div>
          <p className="text-xs font-bold text-gray-500 uppercase mb-1">Only accept the Nexus from these addresses (optional)</p>
          <textarea value={ipList} onChange={e => setIpList(e.target.value)} rows={2} placeholder="One IP address or range per line. Leave empty to allow any address." className="w-full border border-gray-300 rounded-lg px-3 py-2 text-sm font-mono" />
          <p className="text-xs text-gray-500 mt-1">If you fill this in, send a test from the Nexus straight away to be sure it is not locked out.</p>
        </div>
        <div>
          <p className="text-xs font-bold text-gray-500 uppercase mb-1">How far back support can see billing and activity (days)</p>
          <input type="number" min={1} max={data.config.max_history_days} value={history} onChange={e => setHistory(e.target.value)} className="w-32 border border-gray-300 rounded-lg px-3 py-2 text-sm" />
          <span className="text-xs text-gray-500 ml-2">Maximum {data.config.max_history_days} (12 months)</span>
        </div>
        <button onClick={saveSecurity} disabled={busy === 'security'} className="px-4 py-2 bg-red-600 text-white rounded-lg text-sm font-bold disabled:opacity-50">Save security settings</button>
      </Card>

      <Card title="Recent calls from the Nexus" right={<button onClick={load} className="text-sm font-bold text-blue-600 flex items-center gap-1"><Link2 size={14} /> Refresh</button>}>
        <div className="overflow-x-auto"><table className="w-full text-left text-sm min-w-[620px]">
          <thead className="bg-gray-100 text-gray-600 text-xs uppercase font-bold"><tr><th className="px-4 py-2">Time</th><th className="px-4 py-2">Support person</th><th className="px-4 py-2">Request</th><th className="px-4 py-2">Result</th></tr></thead>
          <tbody className="divide-y divide-gray-100">
            {calls.items.length === 0 && <tr><td colSpan={4} className="px-4 py-6 text-center text-gray-500">No calls yet.</td></tr>}
            {calls.items.map((c, i) => (<tr key={i}><td className="px-4 py-2 text-gray-500 whitespace-nowrap">{fmt(c.at)}</td><td className="px-4 py-2 text-gray-700">{c.agent || '-'}</td>
              <td className="px-4 py-2 font-mono text-xs text-gray-700">{c.method} {c.path}</td>
              <td className="px-4 py-2"><span className={`font-bold ${c.status < 400 ? 'text-green-600' : 'text-red-600'}`}>{c.status}</span></td></tr>))}
          </tbody></table></div>
        <p className="text-xs text-gray-500">Every call made with a Nexus key is recorded here with the support person who made it, and kept for 90 days.</p>
      </Card>

      {newKey && (
        <div className="fixed inset-0 z-50 bg-black/50 flex items-center justify-center p-4">
          <div className="bg-white rounded-xl shadow-xl max-w-lg w-full p-6 space-y-4">
            <div className="flex items-start justify-between"><h3 className="font-bold text-lg text-gray-900">{newKey.title}</h3>
              <button onClick={() => setNewKey(null)} className="text-gray-400 hover:text-gray-700"><X size={20} /></button></div>
            <div className="p-3 rounded-lg bg-yellow-50 border border-yellow-200 text-sm text-yellow-800 font-semibold">Copy this key now. For security it is shown only once and cannot be looked up again. Store it in your password manager, not in email or chat.</div>
            <CopyField value={newKey.key} secret />
            <button onClick={() => setNewKey(null)} className="w-full py-2 bg-gray-900 text-white rounded-lg font-bold text-sm">I have saved it</button>
          </div>
        </div>
      )}
    </div>
  );
};

export default NexusPanel;
