import { useEffect, useState } from 'react';
import { Input, State, Row as SettingsRow, Unfold } from '../kit';
import { Panel, Empty, Button } from '../settings/ui';
import { Eye, KeyRound, Pencil } from 'lucide-react';
import { job, post, setEdition } from '../actions';
import { confirmDialog, toast } from '../feedback';
import { t, tn, tr } from '../i18n';
import { loadSection } from '../lifecycle';
import { biz } from '../state';
import '../about.css';

/* R10 Business (INVENTORY R10, S-5): three choices for a team. Nothing is installed from here; the team server and the join flow are
   the business package's. The three join fields keep their values across redraws in BIZ (module state, as app.js), with no Enter handler. */
// `spaces` is not reported by the app server yet (the team server keeps them); the picker draws whatever it is given
type Space = { id: string; name: string; access: 'owner' | 'write' | 'read'; notes?: number; members?: number };
type Data = { edition?: string; installed?: boolean; join?: boolean; choice?: string | null; root?: string; spaces?: Space[] };
const ACCESS = { owner: [KeyRound, t('Owner')], write: [Pencil, t('Can edit')], read: [Eye, t('Can read')] } as const;

// the spaces of the team: a badge for the access you have and the counts; an empty row says what to do next
function Spaces({ d }: { d: Data }) {
  const list = d.spaces ?? [];
  const none = !d.installed ? t('No spaces yet. Install the keepfold-business package, then set up the team server to make the first one.')
    : d.choice === 'joined' ? t('No spaces are shared with you yet. Ask the team’s admin to add you to one.')
      : d.choice === 'server' ? t('No spaces yet. Open the team page with the admin link the setup showed, and create the first space there.')
        : t('No spaces yet. Set up the team server or join a team, and its spaces show here.');
  return (
    <div id="biz-spaces" className="r3-spaces-box">
      <h3 className="r3-spaces-h" id="biz-spaces-h">{t('Spaces')}</h3>
      {list.length === 0 ? <Empty kind="first">{none}</Empty> : (
        <ul className="r3-spaces" aria-labelledby="biz-spaces-h">
          {list.map((s) => {
            const [Icon, word] = ACCESS[s.access] ?? ACCESS.read;
            return (
              <li key={s.id}>
                <span className="sp-name">{s.name}</span>
                <span className="sp-count">{[s.notes != null && tn(s.notes, '{n} note', '{n} notes'), s.members != null && tn(s.members, '{n} member', '{n} members')].filter(Boolean).join(', ')}</span>
                <span className="sp-badge"><Icon size={14} strokeWidth={1.75} aria-hidden="true" />{word}</span>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}
const BIZ = { url: '', code: '', fingerprint: '' };
const BIZ_WORDS: Record<string, string> = { server: t('Set up'), joined: t('Joined'), solo: t('Chosen') };

function JoinFields() {
  const [v, set] = useState({ ...BIZ });
  const field = (k: keyof typeof BIZ, id: string, label: string, ph: string, cls = '') => (
    <div>
      <label htmlFor={id}>{label}</label>
      <Input id={id} className={'st-in ' + cls} type="text" value={v[k]} placeholder={ph} spellCheck={false} autoComplete="off"
        onChange={(e) => { BIZ[k] = e.target.value; set({ ...BIZ }); }} />
    </div>
  );
  return (
    <Unfold>
      <div className="biz-fields" role="group" aria-label={t('Join a team')}>
        {field('url', 'biz-url', t('Team address'), 'team.example.com:8443')}
        {field('code', 'biz-code', t('Code'), t('The join code from the team page'))}
        {field('fingerprint', 'biz-fingerprint', t('Fingerprint'), t('Server fingerprint (from your admin’s Settings page)'), 'biz-fp')}
        <div><Button id="biz-join-go" onClick={() => job('/api/business/join', { ...BIZ })}>{t('Join')}</Button></div>
      </div>
    </Unfold>
  );
}

function Business({ d }: { d: Data }) {
  useEffect(() => {
    setEdition(d.edition);
    biz.set({ choice: d.choice ?? null });
  }, [d.edition, d.choice]);
  const mark = (c: string) => (d.choice === c ? <State s="ok" word={BIZ_WORDS[c]} /> : undefined);
  const off = !d.installed;
  const why = off ? 'biz-need-d' : undefined;
  return (
    <Panel title={t('Your team')} id="biz-team" note={d.choice ? BIZ_WORDS[d.choice] : t('Not set up')}>
      {off && (
        <SettingsRow id="biz-need" state={<State s="warn" word={t('Check')} />} label={t('The keepfold-business package is missing')}
          detail={<span id="biz-need-d">{t('The team server comes from a separate package, keepfold-business, and it is not on this computer. Keepfold never installs it by itself. Next: install keepfold-business yourself (docs/TEAM.md has the steps), then open this screen again. “Just me for now” below works without it.')}</span>} />
      )}
      <SettingsRow id="biz-server" label={t('Run the team server on this computer')} value={mark('server')}
        detail={t('Makes the team folder {root}, starts the server and shows the link for the first admin. Other people join with its address.', { root: d.root })}
        actions={(
          <Button disabled={off} aria-describedby={why} onClick={() => confirmDialog({
            title: t('Run the team server here?'), ok: t('Set up'),
            body: <p className="soft">{tr('Keepfold will make {root}, start the team server on this computer and show the link that sets up the first admin.', { root: <b>{d.root}</b> })}</p>,
            run: () => job('/api/business/server', {}),
          })}>{t('Set up the team server')}</Button>
        )} />
      <SettingsRow id="biz-join" label={t('Join a team')} value={mark('joined')}
        detail={off || d.join ? t('Paste the team’s address, the join code and the server fingerprint its admin gave you. Your AI apps then use the team’s memory.') : <span className="soft">{t('Coming in this release.')}</span>}
        actions={off ? <Button disabled aria-describedby={why}>{t('Join')}</Button> : undefined} />
      {!off && d.join && <JoinFields />}
      <SettingsRow id="biz-solo" label={t('Just me for now')} value={mark('solo')}
        detail={t('Keep Keepfold to yourself. Nothing starts and nothing is installed; come back here when your team is ready.')}
        actions={<Button onClick={async () => { if (await post('/api/business/solo', {})) { toast.ok(t('Saved.')); void loadSection('business'); } }}>{t('Just me for now')}</Button>} />
      <Spaces d={d} />
    </Panel>
  );
}

export const businessScreen = (d: Data) => <Business d={d} />;
