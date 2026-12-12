/* "Add your history" (INVENTORY R5): one card per source, each export source opening a three-step guide; the Browser card is
   HistoryRows, the one list the Browsing section (R8) shares; watched folders. Behaviour is app.js's (CARDS, guidePanel,
   historyRows, watchedRows); the guide's state lives in state.ts. Everything a source or a file says is set as text. */
import { Checkbox } from '@base-ui/react/checkbox';
import { Check } from 'lucide-react';
import { useEffect, useId, useState, type ReactNode } from 'react';
import Button from '../Button';
import ExtLink from '../ExtLink';
import SettingsRow from '../SettingsRow';
import Torn from '../Torn';
import { job, post } from '../actions';
import { toast } from '../feedback';
import { useMedia } from '../hooks';
import { useStore } from '../store';
import { AUDIENCE, Field, Filled, Pick, TextInput } from './common';
import { check, guided, importTicked, reload, sentText, seedUntick, setGuide, setOpened, ui, untick, upload, type Guide } from './state';

const BROWSERS: Record<string, string> = { chrome: 'Chrome', edge: 'Edge', brave: 'Brave', comet: 'Comet', chromium: 'Chromium', firefox: 'Firefox' };

/** A tick row for a local choice (nothing is saved on a tick, so no Saved mark): the box, its label, a value and a detail. */
export function Tick({ id, label, value, detail, checked, onChange }: { id: string; label: ReactNode; value?: ReactNode; detail?: ReactNode; checked: boolean; onChange: (on: boolean) => void }) {
  const u = useId();
  const [on, setOn] = useState(checked);
  useEffect(() => setOn(checked), [checked]);
  return (
    <div className="srow">
      <div className="srow-head">
        <label className="srow-label srow-check">
          <Checkbox.Root id={id} className="cb" checked={on} aria-labelledby={`${u}-l`} aria-describedby={detail ? `${u}-d` : undefined}
            onCheckedChange={(n) => { setOn(n); onChange(n); }}>
            <Checkbox.Indicator className="cb-i"><Check size={14} strokeWidth={2.5} aria-hidden="true" /></Checkbox.Indicator>
          </Checkbox.Root>
          <span id={`${u}-l`}>{label}</span>
        </label>
      </div>
      {value != null && value !== '' && <div className="srow-v"><span className="srow-val">{value}</span></div>}
      {detail && <div className="srow-detail" id={`${u}-d`}>{detail}</div>}
    </div>
  );
}

/* ---- the browsers on this computer: shared by Setup's Browser card and the Browsing section (R8) ---- */
type Hist = { available?: boolean; imported?: string | null; sources: { key: string; browser: string; profile: string; skip?: boolean; error?: unknown; visits?: number | null; first?: string; last?: string; dropped?: number; private?: number }[] };
export function HistoryRows({ hist, from }: { hist: Hist | undefined; from: string }) {
  if (!hist || !hist.available) return <p className="pad soft">Not available in this version yet.</p>;
  const intro = <p className="pad soft">Keepfold can read the history your browsers already keep, on this computer only, and turn it into private day pages. The first time can take a while. If the local model is on, it writes the day summaries; when its time budget runs out, later days get simple rule-made lines.</p>;
  if (!hist.sources.length) return <>{intro}<p className="pad soft">No browser history found on this computer (looked for Comet, Chrome, Edge, Brave and Firefox).</p></>;
  seedUntick(hist);
  return (
    <>
      {intro}
      {hist.sources.map((s) => {
        const counted = s.visits != null;
        const sub = s.error ? 'Could not be read; close that browser and scan again.'
          : !counted ? 'Not counted yet: Scan reads the counts only.'
            : s.first ? `From ${s.first} to ${s.last}. The privacy filter would leave out ${s.dropped} and keep ${s.private} private.` : 'No visits.';
        return (
          <Tick key={s.key} id={`h-${from}-${s.key.replace(/[^A-Za-z0-9]/g, '_')}`} checked={!untick.has(s.key)}
            label={`${BROWSERS[s.browser] || s.browser}, ${s.profile}`} value={counted ? `${s.visits!.toLocaleString()} visits` : undefined} detail={sub}
            onChange={(on) => { if (on) untick.delete(s.key); else untick.add(s.key); }} />
        );
      })}
      <p className="pad help">Unticked profiles are also left out of the automatic imports.</p>
      <div className="pad foot">
        <Button onClick={() => job('/api/browse/scan', { from })}>Scan (counts only)</Button>
        <Button variant="primary" onClick={() => importTicked(hist, from)}>Import my past history</Button>
        <span className="soft">{hist.imported ? `Last import ${hist.imported}.` : 'Never imported.'}</span>
      </div>
    </>
  );
}

/* ---- the cards ---- */
const CARDS = ['claude', 'chatgpt', 'gemini', 'perplexity', 'google-activity', 'notes', 'calendar', 'docs', 'repos', 'highlights', 'mail', 'selfchat', 'location', 'photos', 'spotify', 'voice-memos', 'anki', 'browser'];
const CARD: Record<string, string | string[]> = {
  claude: 'Your claude.ai chats.', chatgpt: 'Your ChatGPT chats.', gemini: 'Your Gemini prompts, from Google Takeout.',
  perplexity: 'Perplexity threads, exported as Markdown.',
  'google-activity': 'Searches, YouTube and Chrome activity, from Google Takeout: My Activity, or YouTube\'s own watch and search history.',
  notes: 'An Obsidian vault, a Notion export or a folder of .md and .txt notes.',
  calendar: 'Your events, from an .ics calendar file.',
  docs: 'A folder of PDFs, Word documents and text files.',
  repos: 'Your own git projects: READMEs, languages and your commit messages, never the code.',
  highlights: 'Kindle clippings, a Readwise export or a Pocket list.',
  mail: 'The mail you sent, from an .mbox file: your own words, never addresses.',
  selfchat: 'Notes you sent yourself: a WhatsApp chat with yourself or Telegram Saved Messages.',
  location: 'Where you were: one city per day from your Google Timeline, never an address.',
  photos: 'When you took photos, and in which albums: dates and folder names only, never the images.',
  spotify: 'Your Spotify years: hours, top artists, tracks and podcasts; nothing per play.',
  'voice-memos': 'Your recordings, transcribed on this computer; the audio never leaves it.',
  anki: 'Your Anki decks: cards, reviews, how much you recall and the cards you keep forgetting.',
  browser: ['Browser history', 'The history your browsers keep on this computer.'],
};
const GSTEPS = ['Get your export', 'Add it', 'Check and import'];

// eslint-disable-next-line @typescript-eslint/no-explicit-any
type D = any;

function Drop({ guide }: { guide: Guide }) {
  const [over, setOver] = useState(false);
  const busy = !!guide.busy;
  return (
    <div className="drop" data-over={over ? '' : undefined}
      onDragOver={(e) => { e.preventDefault(); setOver(true); }} onDragLeave={() => setOver(false)}
      onDrop={(e) => { e.preventDefault(); setOver(false); const f = e.dataTransfer.files[0]; if (!busy && f) void upload(f); }}>
      <strong>{guide.busy || 'Drop the file here'}</strong>
      {busy && guide.sent && (
        <>
          <progress id="up-bar" className="upbar" max={guide.sent.total || 1} value={guide.sent.loaded} aria-label="Upload progress" />
          <span id="up-text" className="soft num">{sentText(guide.sent)}</span>
        </>
      )}
      <label className="btn btn-secondary drop-pick" aria-disabled={busy || undefined}>
        Choose a file
        <input type="file" id="imp-file" className="visually-hidden" accept=".zip,.json,.html,.md,.txt,.ics,.csv,.pdf,.docx,.mbox,.apkg,.colpkg" disabled={busy}
          onChange={(e) => { const f = e.currentTarget.files?.[0]; if (f) void upload(f); e.currentTarget.value = ''; }} />
      </label>
    </div>
  );
}

function PathCheck({ guide }: { guide: Guide }) {
  const [path, setPath] = useState(guide.path || '');
  return (
    <Field id="imp-path" label="Or paste its full path (a file or a folder)" help="Windows: hold Shift, right-click the file and choose Copy as path. macOS: select the file in Finder and press Option-Command-C.">
      <TextInput id="imp-path" placeholder="C:\Users\you\Downloads\export.zip" value={path} onChange={(e) => setPath(e.target.value)} />
      <Button onClick={() => {
        if (!path.trim()) { toast('Paste the path first.'); return; }
        setGuide({ upload: null, path });
        return check();
      }}>Check this file</Button>
    </Field>
  );
}

// a finished job's words (resultNodes): a failure, a cancel, counts, the search model it needs, its lines
export function JobResult({ j }: { j: D }) {
  const r = j.result || {};
  return (
    <>
      {j.error && <SettingsRow label={<span className="taken"><Torn />Failed</span>} detail={j.error} />}
      {r.cancelled && <SettingsRow label="Cancelled" detail="Stopped before it finished; run it again any time." />}
      {r.counts && (Object.keys(r.counts).length ? (
        <div className="pad"><table className="counts"><thead><tr><th scope="col">What</th><th scope="col" className="n">Count</th></tr></thead>
          <tbody>{Object.keys(r.counts).sort().map((k) => <tr key={k}><td>{k.replace(/_/g, ' ')}</td><td className="n">{String(r.counts[k])}</td></tr>)}</tbody></table></div>
      ) : <p className="pad soft">Nothing to count.</p>)}
      {r.need === 'embed' && <SettingsRow label="Search model needed" detail={r.lines?.[0]} actions={<Button onClick={() => job('/api/setup/embed', {})}>Download the search model</Button>} />}
      {r.need !== 'embed' && Array.isArray(r.lines) && r.lines.length > 0 && <pre className="out inset">{r.lines.join('\n')}</pre>}
    </>
  );
}

function GuidePanel({ d, id }: { d: D; id: string }) {
  const guide = useStore(ui).guide as Guide;
  const g = d.guides[id], s = guide.step;
  const [tier, setTier] = useState<string | null>(null);
  const back = (to: 1 | 2 | 3) => <Button onClick={() => setGuide({ step: to, error: null })}>Back</Button>;
  const p = guide.preview, done = guide.done, again = !!(done && done.result && done.result.need);
  let host = '';
  try { host = new URL(g.link).hostname; } catch { /* no link */ }
  let body: ReactNode;
  if (s === 1) {
    body = (
      <>
        <ol className="how">{g.steps.map((t: string, i: number) => <li key={i}>{t}</li>)}</ol>
        <p className="help">{g.link && <><ExtLink href={g.link} name={`Open ${host}, opens a website`}>{`Open ${host}`}</ExtLink>{' '}</>}{`Typical wait: ${g.wait}.`}</p>
        <p className="help">{`The file to pick: ${g.pick}.`}</p>
        <div className="inline"><Button variant="primary" onClick={() => setGuide({ step: 2 })}>I have the file</Button></div>
      </>
    );
  } else if (s === 2) {
    body = <><Drop guide={guide} /><PathCheck guide={guide} /><div className="inline">{back(1)}</div></>;
  } else {
    const cur = tier ?? guide.tier ?? p?.tier;
    body = (
      <>
        {guide.error ? <div className="inline">{back(2)}</div> : !p ? <p className="pad soft">Checking the file…</p> : (
          <>
            <div className="gfound">{p.lines.map((t: string, i: number) => <p key={i}>{t}</p>)}{p.note && <p className="help">{p.note}</p>}</div>
            {p.need === 'embed' ? ( // said at Check, before any Import (R3-3)
              <div className="inline"><Button onClick={() => job('/api/setup/embed', {})}>Download the search model</Button><Button onClick={() => check()}>Check again</Button>{back(2)}</div>
            ) : p.need === 'voice' ? ( // installed only on this click (keepfold model download --voice)
              <div className="inline"><Button onClick={() => job('/api/setup/voice', {})}>Install</Button><Button onClick={() => check()}>Check again</Button>{back(2)}</div>
            ) : (!done || again) && (
              <>
                {p.tier && (
                  <SettingsRow label="Who may read these pages" actions={
                    <Pick id="imp-tier" name={`${g.name}: who may read it`} value={cur} options={Object.entries(AUDIENCE).map(([value, label]) => ({ value, label }))}
                      onChange={(v) => { setTier(v); setGuide({ tier: v }); }} />} />
                )}
                <div className="inline">
                  <Button variant="primary" disabled={!!guide.wait || !p.found} onClick={() => guided('/api/import/run', 'import', p.tier ? { tier: cur } : {})}>Import</Button>
                  {guide.wait ? <span className="soft">Importing; the progress shows at the top.</span> : back(2)}
                </div>
              </>
            )}
          </>
        )}
        {done && <><JobResult j={done} />{!again && <div className="inline"><Button onClick={() => { setGuide(null); void reload(); }}>Done</Button></div>}</>}
      </>
    );
  }
  return (
    <div className="gpanel"><div className="gpanel-in">
      {guide.error && s !== 1 && <SettingsRow label={<span className="taken"><Torn />That did not work</span>} detail={guide.error} />}
      <ol className="gsteps">
        {GSTEPS.map((t, i) => (
          <li key={t} className={i + 1 === s ? 'on' : i + 1 < s ? 'done' : undefined} aria-current={i + 1 === s ? 'step' : undefined}>
            <span className="gstep-t">{i + 1 < s && <Filled />}{`${i + 1}. ${t}`}</span>
            {i + 1 === s && <div className="gstep-b">{body}</div>}
          </li>
        ))}
      </ol>
    </div></div>
  );
}

/* ---- watched folders (keepfold.watch); the app's periodic pass imports their new and changed files ---- */
const WATCH_KINDS: Record<string, string> = { docs: 'Documents', notes: 'Notes', repos: 'Code projects', calendar: 'Calendar', zotero: 'Zotero' };
function Watched({ wd }: { wd: D }) {
  const [path, setPath] = useState('');
  const [kind, setKind] = useState('docs');
  const [tier, setTier] = useState<string>(wd.tiers.docs || 'cloud');
  const aud = Object.entries(AUDIENCE).map(([value, label]) => ({ value, label }));
  return (
    <>
      <SettingsRow label="Watched folders" value={wd.rows.length ? String(wd.rows.length) : 'none'}
        detail="Keepfold imports the new and changed files in these folders by itself, every 10 minutes while the app runs; files it has read are not read again until they change." />
      {wd.rows.map((w: D) => {
        const last = w.missing ? 'Not found; kept, and checked again on the next pass.'
          : w.last ? `${w.last.at.replace('T', ' ').slice(0, 16)}: ${w.last.line}` : 'Not read yet: the first pass runs within 10 minutes.';
        return (
          <SettingsRow key={w.path} label={w.path} value={`${WATCH_KINDS[w.source] || w.source}, ${AUDIENCE[w.tier] || w.tier}`} detail={last}
            actions={<Button variant="quiet" aria-label={`Stop watching: ${w.path}`} onClick={async () => { if (await post('/api/import/watch/remove', { path: w.path })) await reload(); }}>Stop watching</Button>} />
        );
      })}
      <div className="pad">
        <Field id="w-path" label="Watch a folder (its full path)" help="For Zotero, leave the path empty to use the library on this computer, or paste its data folder.">
          <TextInput id="w-path" placeholder="C:\Users\you\Documents\Papers" value={path} onChange={(e) => setPath(e.target.value)} />
          <Pick id="w-source" name="What the folder holds" value={kind} options={Object.entries(WATCH_KINDS).map(([value, label]) => ({ value, label }))}
            onChange={(v) => { setKind(v); setTier(wd.tiers[v] || 'cloud'); }} />
          <Pick id="w-tier" name="Who may read its pages" value={tier} options={aud} onChange={setTier} />
          <Button onClick={async () => { if (await post('/api/import/watch/add', { path, source: kind, tier })) { toast.ok('Watching it: the first pass runs within 10 minutes.'); await reload(); } }}>Watch</Button>
        </Field>
      </div>
    </>
  );
}

export function HistoryBody({ d }: { d: D }) {
  const guide = useStore(ui).guide;
  const wide = useMedia('(min-width: 1100px)'), mid = useMedia('(min-width: 720px)');
  const cols = wide ? 3 : mid ? 2 : 1;
  const hi = d.history;
  const open = guide ? CARDS.indexOf(guide.source) : -1;
  // the open card's panel spans the grid under that card's row: after the last card of the row
  const after = open < 0 ? -1 : Math.min(CARDS.length - 1, Math.ceil((open + 1) / cols) * cols - 1);
  const items: ReactNode[] = [];
  CARDS.forEach((id, i) => {
    const imp = d.imports[id], isOpen = open === i;
    const [name, blurb] = d.guides[id] ? [d.guides[id].name, CARD[id] as string] : (CARD[id] as string[]);
    const stat = imp ? (imp.count ? `imported ${imp.count.toLocaleString()} on ${imp.when.slice(0, 10)}` : 'not yet')
      : id === 'browser' || id === 'google-activity' ? (hi.imported ? `browsing last imported ${hi.imported.slice(0, 10)}` : 'not yet') : '';
    items.push(
      <div className="gcard" key={id} id={`card-${id}`} data-open={isOpen ? '' : undefined}>
        <div className="gcard-top"><strong className="gcard-name">{name}</strong>
          <Button aria-expanded={isOpen} aria-label={`${isOpen ? 'Close' : 'Start'}: ${name}`}
            onClick={() => { ui.set({ guide: isOpen ? null : { source: id, step: 1 } }); setOpened('history', true); }}>{isOpen ? 'Close' : 'Start'}</Button></div>
        {stat && <span className="gcard-stat soft num">{stat}</span>}
        <span className="gcard-blurb soft">{blurb}</span>
      </div>,
    );
    if (i === after) {
      items.push(<div className="gpanel-slot" key="panel" id="guide-panel">{open >= 0 && CARDS[open] === 'browser' ? <div className="gpanel"><div className="gpanel-in"><HistoryRows hist={d.history} from="setup" /></div></div> : <GuidePanel key={CARDS[open]} d={d} id={CARDS[open]} />}</div>);
    }
  });
  return (
    <>
      <p className="pad soft">Bring in what you already have, one source at a time. Each guide shows how to get the file, then checks it before anything is imported.</p>
      <div className="gcards">{items}</div>
      {d.watched && <Watched wd={d.watched} />}
    </>
  );
}
