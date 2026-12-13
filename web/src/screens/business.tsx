import { useEffect, useState } from 'react';
import { Board, State } from '../Board';
import Button from '../Button';
import SettingsRow from '../SettingsRow';
import { job, post, setEdition } from '../actions';
import { confirmDialog, toast } from '../feedback';
import { loadSection } from '../lifecycle';
import { biz } from '../state';
import '../about.css';

/* R10 Business (INVENTORY R10, S-5): three choices for a team. Nothing is installed from here; the team server and the join flow are
   the business package's. The three join fields keep their values across redraws in BIZ (module state, as app.js), with no Enter handler. */
type Data = { edition?: string; installed?: boolean; join?: boolean; choice?: string | null; root?: string };
const BIZ = { url: '', code: '', fingerprint: '' };
const BIZ_WORDS: Record<string, string> = { server: 'Set up', joined: 'Joined', solo: 'Chosen' };

function JoinFields() {
  const [v, set] = useState({ ...BIZ });
  const field = (k: keyof typeof BIZ, id: string, label: string, ph: string, cls = '') => (
    <div>
      <label htmlFor={id}>{label}</label>
      <input id={id} className={'field-in ' + cls} type="text" value={v[k]} placeholder={ph} spellCheck={false} autoComplete="off"
        onChange={(e) => { BIZ[k] = e.target.value; set({ ...BIZ }); }} />
    </div>
  );
  return (
    <div className="biz-fields" role="group" aria-label="Join a team">
      {field('url', 'biz-url', 'Team address', 'team.example.com:8443')}
      {field('code', 'biz-code', 'Code', 'The join code from the team page')}
      {field('fingerprint', 'biz-fingerprint', 'Fingerprint', 'Server fingerprint (from your admin’s Settings page)', 'biz-fp')}
    </div>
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
    <Board title="Your team" id="biz-team">
      {off && (
        <SettingsRow id="biz-need" state={<State s="warn" word="Check" />} label="The team server is a separate package"
          detail={<span id="biz-need-d">The business package (keepfold-business) is not on this computer. Keepfold never installs it by itself: install it yourself, then open this screen again.</span>} />
      )}
      <SettingsRow id="biz-server" label="Run the team server on this computer" value={mark('server')}
        detail={`Makes the team folder ${d.root}, starts the server and shows the link for the first admin. Other people join with its address.`}
        actions={(
          <Button disabled={off} aria-describedby={why} onClick={() => confirmDialog({
            title: 'Run the team server here?', ok: 'Set up',
            body: <p className="soft">{`Keepfold will make ${d.root}, start the team server on this computer and show the link that sets up the first admin.`}</p>,
            run: () => job('/api/business/server', {}),
          })}>Set up the team server</Button>
        )} />
      <SettingsRow id="biz-join" label="Join a team" value={mark('joined')}
        detail={off || d.join ? 'Paste the team’s address, the join code and the server fingerprint its admin gave you. Your AI apps then use the team’s memory.' : <span className="soft">Coming in this release.</span>}
        actions={off || d.join ? <Button disabled={off} aria-describedby={why} onClick={() => job('/api/business/join', { ...BIZ })}>Join</Button> : undefined} />
      {!off && d.join && <JoinFields />}
      <SettingsRow id="biz-solo" label="Just me for now" value={mark('solo')}
        detail="Keep Keepfold to yourself. Nothing starts and nothing is installed; come back here when your team is ready."
        actions={<Button onClick={async () => { if (await post('/api/business/solo', {})) { toast.ok('Saved.'); void loadSection('business'); } }}>Just me for now</Button>} />
    </Board>
  );
}

export const businessScreen = (d: Data) => <Business d={d} />;
