import { useEffect, useState, type FormEvent } from 'react';
import { Input, Row as SettingsRow, State } from '../kit';
import { Alert, Button, Panel, lead } from '../settings/ui';
import { api } from '../api';
import { post } from '../actions';
import { confirmDialog, toast } from '../feedback';
import { t, tn } from '../i18n';
import { loadSection, putSection } from '../lifecycle';
import { moment } from './moment';
import './devices.css';
import './phone.css';

/* Settings > Phone: the Telegram bot (keepfold.bot). Off until you set it up and switch it on; while it is off nothing is sent to Telegram.
   The token goes to the credential store and is never shown again. One chat, paired with a 6-digit code, is the only one the bot answers. */
type Data = { on: boolean; token: boolean; paired: boolean; code: string | null; code_left: number; ignored: number; last?: { ok: boolean; at: string; why: string } | null; store: string };

const WATCH_MS = 4000;

/** While a code is waiting to be used, ask again every few seconds, so the page shows Paired the moment the phone sends it. */
function useWaitForPairing(d: Data) {
  const waiting = !!d.code && !d.paired;
  useEffect(() => {
    if (!waiting) return;
    const id = setInterval(() => void loadSection('phone'), WATCH_MS);
    return () => clearInterval(id);
  }, [waiting]);
}

function TokenForm({ d }: { d: Data }) {
  const [token, setToken] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setError('');
    if (!token.trim()) { setError(t('Paste the token BotFather gave you.')); return; }
    setBusy(true);
    try {
      putSection('phone', await api<Data>('/api/phone/token', { token }));
      setToken('');
      toast.ok(t('Token saved.'));
    } catch (x) { setError((x as Error).message); } finally { setBusy(false); }
  };
  return (
    <form className="dv-form pad" onSubmit={submit} noValidate>
      <label htmlFor="ph-token">{d.token ? t('Replace the bot token') : t('Bot token')}</label>
      <p className="help" id="ph-token-h">{t('Kept in {store}, never in your notes. It is not shown again.', { store: d.store })}</p>
      <div className="st-field-row">
        <Input id="ph-token" className="st-in wide" type="password" value={token} autoComplete="off" spellCheck={false}
          aria-invalid={error ? true : undefined} aria-describedby="ph-token-h ph-token-e" onChange={(e) => setToken(e.target.value)} />
        <Button type="submit" variant={lead(!d.token)} aria-busy={busy || undefined}>{t('Save token')}</Button>
      </div>
      <p id="ph-token-e" className="dv-err" role="alert">{error && <><Alert />{error}</>}</p>
    </form>
  );
}

function Pairing({ d }: { d: Data }) {
  const [busy, setBusy] = useState(false);
  const show = async () => {
    setBusy(true);
    const r = await post<Data>('/api/phone/code');
    setBusy(false);
    if (r) putSection('phone', r);
  };
  const minutes = Math.max(1, Math.ceil(d.code_left / 60));
  return (
    <div className="pad ph-pair">
      {d.code && !d.paired ? (
        <>
          <p className="dv-code t-display" id="ph-code" aria-label={d.code.split('').join(' ')}>{d.code}</p>
          <p>{t('On your phone, send this to your bot: {cmd}', { cmd: `/pair ${d.code}` })}</p>
          <p className="help">{tn(minutes, 'The code works for about {n} more minute.', 'The code works for about {n} more minutes.')}</p>
        </>
      ) : (
        <p className="help">{d.paired ? t('Your phone is paired. A new code pairs a different chat instead.') : t('Open your bot in Telegram, then get a code and send it back to the bot.')}</p>
      )}
      <div><Button onClick={show} variant={lead(d.token && !d.paired && !d.code)} disabled={!d.token} aria-busy={busy || undefined}>{d.code && !d.paired ? t('Get a new code') : t('Show a pairing code')}</Button></div>
    </div>
  );
}

const forget = () => confirmDialog({
  title: t('Remove the phone bot?'), ok: t('Remove'),
  body: <p className="soft">{t('This switches the bot off, deletes its token from this computer and unpairs your phone. The bot itself stays in Telegram until you delete it with BotFather.')}</p>,
  run: async () => {
    const d = await post<Data>('/api/phone/forget');
    if (d) { putSection('phone', d); toast.ok(t('Phone bot removed.')); }
  },
});

function Switch({ d }: { d: Data }) {
  const set = async (on: boolean) => {
    const r = await post<Data>('/api/phone/set', { on });
    if (!r) return false; // the switch goes back; post() has said why
    putSection('phone', r);
    return undefined;
  };
  const status = !d.token ? t('Add the bot token below to switch it on.')
    : !d.paired ? t('Waiting for your phone. Pair it below.')
    : d.last && !d.last.ok ? t('The last check failed ({why}). It tries again by itself.', { why: d.last.why })
    : d.last?.at && d.on ? t('Last checked {time}.', { time: moment(d.last.at) })
    : t('Paired.');
  return (
    <Panel title={t('Phone bot')} id="ph-main" note={d.on ? t('On') : t('Off')}>
      <SettingsRow id="ph-switch" label={t('Use Telegram on my phone')}
        check={d.token ? { checked: d.on, onChange: set, switch: true } : undefined}
        state={<State s={d.paired ? 'ok' : 'off'} word={d.paired ? t('Paired') : t('Not paired')} />}
        detail={status}
        actions={d.token ? <Button onClick={forget}>{t('Remove')}</Button> : undefined} />
      <p className="help pad">{t('Send your bot a note to save it. /due lists what is due, /review asks three questions, /ask searches your notes. Reminders arrive here too. Keepfold has to be running.')}</p>
      {d.ignored > 0 && <p className="help pad">{tn(d.ignored, '{n} message from another chat was ignored.', '{n} messages from other chats were ignored.')}</p>}
    </Panel>
  );
}

function Steps({ d }: { d: Data }) {
  return (
    <Panel title={t('Set up')} id="ph-steps">
      <ol className="pad ph-steps">
        <li>{t('In Telegram, open @BotFather, send /newbot and follow it. It gives you a token.')}</li>
        <li>{t('Paste the token here.')}</li>
      </ol>
      <TokenForm d={d} />
      <ol className="pad ph-steps" start={3}>
        <li>{t('Get a pairing code here and send it to your new bot from your phone.')}</li>
      </ol>
      <Pairing d={d} />
      <ol className="pad ph-steps" start={4}>
        <li>{t('Switch the bot on at the top of this page.')}</li>
      </ol>
    </Panel>
  );
}

/** What goes where, in plain words, for a student deciding whether to switch it on. */
function Leaves() {
  return (
    <Panel title={t('What leaves your computer')} id="ph-leaves">
      <ul className="pad ph-list">
        <li>{t('Only while the switch is on, Keepfold asks api.telegram.org for new messages with one request held open up to 25 s, again and again. While it is off, nothing is sent.')}</li>
        <li>{t('What you send your bot, and its replies, pass through Telegram: the due list, the questions and answers of a review, the title of a reminder, and the title and first line of each note /ask finds. Telegram can read them; bot chats are not end-to-end encrypted.')}</li>
        <li>{t('Private notes and your browsing are never in a reply. Nothing else in your notes leaves unless you ask for it with /ask.')}</li>
        <li>{t('Only the chat you paired is answered. Anyone else who messages the bot is ignored and counted.')}</li>
        <li>{t('The token stays in the credential store of this computer, not in your notes or in settings.')}</li>
      </ul>
    </Panel>
  );
}

function Phone({ d }: { d: Data }) {
  useWaitForPairing(d);
  return (
    <>
      <Switch d={d} />
      <Steps d={d} />
      <Leaves />
    </>
  );
}

export const phoneScreen = (d: Data) => <Phone d={d} />;
