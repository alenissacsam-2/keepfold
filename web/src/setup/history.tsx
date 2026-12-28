/* "Add your history" (INVENTORY R5): one card per source, each export source opening a three-step guide; the Browser card is
   HistoryRows (web/src/HistoryRows.tsx), the one list the Browsing section (R8) shares; watched folders. Behaviour is app.js's (CARDS, guidePanel,
   historyRows, watchedRows); the guide's state lives in state.ts. Everything a source or a file says is set as text. */
import { useEffect, useState, type ReactNode } from 'react';
import { Button, ExtLink, Steps, Alert } from '../settings/ui';
import { StartButton } from '../StartButton';
import HistoryRows from '../HistoryRows';
import { Box, ProgressBtn, Row as SettingsRow } from '../kit';
import { job, post } from '../actions';
import { api } from '../api';
import { toast } from '../feedback';
import { useMedia } from '../hooks';
import { t } from '../i18n';
import { jobs, useJobWait } from '../job';
import { useStore } from '../store';
import { AUDIENCE, Field, Filled, Pick, TextInput } from './common';
import Silo from './silo';
import { check, guided, reload, setGuide, setOpened, ui, upload, type Guide } from './state';

/** A tick row for a local choice (nothing is saved on a tick, so no Saved mark): the box, its label, a value and a detail. */
export function Tick({ id, label, value, detail, checked, onChange, sw }: { id: string; label: ReactNode; value?: ReactNode; detail?: ReactNode; checked: boolean; onChange: (on: boolean) => void; sw?: boolean }) {
  return <SettingsRow id={id} label={label} value={value} detail={detail} check={{ checked, onChange, quiet: true, switch: sw }} />;
}

/* ---- the cards ---- */
const CARDS = ['claude', 'chatgpt', 'gemini', 'perplexity', 'google-activity', 'notes', 'calendar', 'docs', 'repos', 'highlights', 'mail', 'selfchat', 'location', 'photos', 'spotify', 'voice-memos', 'anki', 'browser'];
const CARD: Record<string, string | string[]> = {
  claude: t('Your claude.ai chats.'), chatgpt: t('Your ChatGPT chats.'), gemini: t('Your Gemini prompts, from Google Takeout.'),
  perplexity: t('Perplexity threads, exported as Markdown.'),
  'google-activity': t("Searches, YouTube and Chrome activity, from Google Takeout: My Activity, or YouTube's own watch and search history."),
  notes: t('An Obsidian vault, a Notion export or a folder of .md and .txt notes.'),
  calendar: t('Your events, from an .ics calendar file.'),
  docs: t('A folder of PDFs, Word documents and text files.'),
  repos: t('Your own git projects: READMEs, languages and your commit messages, never the code.'),
  highlights: t('Kindle clippings, a Readwise export or a Pocket list.'),
  mail: t('The mail you sent, from an .mbox file: your own words, never addresses.'),
  selfchat: t('Notes you sent yourself: a WhatsApp chat with yourself or Telegram Saved Messages.'),
  location: t('Where you were: one city per day from your Google Timeline, never an address.'),
  photos: t('When you took photos, and in which albums: dates and folder names only, never the images.'),
  spotify: t('Your Spotify years: hours, top artists, tracks and podcasts; nothing per play.'),
  'voice-memos': t('Your recordings, transcribed on this computer; the audio never leaves it.'),
  anki: t('Your Anki decks: cards, reviews, how much you recall and the cards you keep forgetting.'),
  browser: [t('Browser history'), t('The history your browsers keep on this computer.')],
};
const GSTEPS = [t('Get your export'), t('Add it'), t('Check and import')];

// eslint-disable-next-line @typescript-eslint/no-explicit-any
type D = any;

function Drop({ guide }: { guide: Guide }) {
  const [over, setOver] = useState(false);
  const busy = !!guide.busy;
  return (
    <div className="drop" data-over={over ? '' : undefined}
      onDragOver={(e) => { e.preventDefault(); setOver(true); }} onDragLeave={() => setOver(false)}
      onDrop={(e) => { e.preventDefault(); setOver(false); const f = e.dataTransfer.files[0]; if (!busy && f) void upload(f); }}>
      <strong>{guide.busy || t('Drop the file here')}</strong>
      {busy && <Steps id="up-bar" done={0} total={1} label={guide.busy!} name={t('Upload progress')} />}
      <label className="k-btn drop-pick" data-sm data-variant="secondary" aria-disabled={busy || undefined}>
        {t('Choose a file')}
        <input type="file" id="imp-file" className="visually-hidden" accept=".zip,.json,.html,.md,.txt,.ics,.csv,.pdf,.docx,.mbox,.apkg,.colpkg" disabled={busy}
          onChange={(e) => { const f = e.currentTarget.files?.[0]; if (f) void upload(f); e.currentTarget.value = ''; }} />
      </label>
    </div>
  );
}

function PathCheck({ guide }: { guide: Guide }) {
  const [path, setPath] = useState(guide.path || '');
  return (
    <Field id="imp-path" label={t('Or paste its full path (a file or a folder)')} help={t('Windows: hold Shift, right-click the file and choose Copy as path. macOS: select the file in Finder and press Option-Command-C.')}>
      <TextInput id="imp-path" placeholder="C:\Users\you\Downloads\export.zip" value={path} onChange={(e) => setPath(e.target.value)} />
      <Button onClick={() => {
        if (!path.trim()) { toast(t('Paste the path first.')); return; }
        setGuide({ upload: null, path });
        return check();
      }}>{t('Check this file')}</Button>
    </Field>
  );
}

// a finished job's words (resultNodes): a failure, a cancel, counts, the search model it needs, its lines
function JobResult({ j }: { j: D }) {
  const r = j.result || {};
  return (
    <>
      {j.error && <SettingsRow label={<span className="taken"><Alert />{t('Failed')}</span>} detail={j.error} />}
      {r.cancelled && <SettingsRow label={t('Cancelled')} detail={t('Stopped before it finished; run it again any time.')} />}
      {r.counts && (Object.keys(r.counts).length ? (
        <div className="pad"><table className="counts"><thead><tr><th scope="col">{t('What')}</th><th scope="col" className="n">{t('Count')}</th></tr></thead>
          <tbody>{Object.keys(r.counts).sort().map((k) => <tr key={k}><td>{k.replace(/_/g, ' ')}</td><td className="n">{String(r.counts[k])}</td></tr>)}</tbody></table></div>
      ) : <p className="pad soft">{t('Nothing to count.')}</p>)}
      {r.need === 'embed' && <SettingsRow label={t('Search model needed')} detail={r.lines?.[0]} actions={<StartButton onClick={() => job('/api/setup/embed', {})}>{t('Download the search model')}</StartButton>} />}
      {r.need !== 'embed' && Array.isArray(r.lines) && r.lines.length > 0 && <pre className="st-well">{r.lines.join('\n')}</pre>}
    </>
  );
}

function GuidePanel({ d, id }: { d: D; id: string }) {
  const guide = useStore(ui).guide as Guide;
  const g = d.guides[id], s = guide.step;
  const [tier, setTier] = useState<string | null>(null);
  const view = useStore(jobs).view, running = view?.j.running ? view.j : null; // the Import button shows this job's percent
  const waitFor = useJobWait(), held = !!waitFor && guide.wait !== 'import'; // another job runs: Import waits for it (its own run does not hold it)
  const back = (to: 1 | 2 | 3) => <Button onClick={() => setGuide({ step: to, error: null })}>{t('Back')}</Button>;
  const p = guide.preview, done = guide.done, again = !!(done && done.result && done.result.need);
  let host = '';
  try { host = new URL(g.link).hostname; } catch { /* no link */ }
  let body: ReactNode;
  if (s === 1) {
    body = (
      <>
        <ol className="how">{g.steps.map((x: string, i: number) => <li key={i}>{x}</li>)}</ol>
        {g.link && <p className="help"><ExtLink href={g.link} name={t('Open {host}, opens a website', { host })}>{t('Open {host}', { host })}</ExtLink></p>}
        <p className="help">{t('Typical wait: {wait}.', { wait: g.wait })}</p>
        <p className="help">{t('The file to pick: {pick}.', { pick: g.pick })}</p>
        <div className="inline"><Button variant="primary" onClick={() => setGuide({ step: 2 })}>{t('I have the file')}</Button></div>
      </>
    );
  } else if (s === 2) {
    body = <><Drop guide={guide} /><PathCheck guide={guide} /><div className="inline">{back(1)}</div></>;
  } else {
    const cur = tier ?? guide.tier ?? p?.tier;
    body = (
      <>
        {guide.error ? <div className="inline">{back(2)}</div> : !p ? <p className="pad soft">{t('Checking the file…')}</p> : (
          <>
            <div className="gfound">{p.lines.map((x: string, i: number) => <p key={i}>{x}</p>)}{p.note && <p className="help">{p.note}</p>}</div>
            {p.need === 'embed' ? ( // said at Check, before any Import (R3-3)
              <div className="inline"><StartButton onClick={() => job('/api/setup/embed', {})}>{t('Download the search model')}</StartButton><Button onClick={() => check()}>{t('Check again')}</Button>{back(2)}</div>
            ) : p.need === 'voice' ? ( // installed only on this click (keepfold model download --voice)
              <div className="inline"><StartButton onClick={() => job('/api/setup/voice', {})}>{t('Install')}</StartButton><Button onClick={() => check()}>{t('Check again')}</Button>{back(2)}</div>
            ) : (!done || again) && (
              <>
                {p.tier && (
                  <SettingsRow label={t('Who may read these pages')} actions={
                    <Pick id="imp-tier" name={t('{name}: who may read it', { name: g.name })} value={cur} options={Object.entries(AUDIENCE).map(([value, label]) => ({ value, label }))}
                      onChange={(v) => { setTier(v); setGuide({ tier: v }); }} />} />
                )}
                <div className="inline">
                  <ProgressBtn sm variant="primary" disabled={!p.found} busy={guide.wait === 'import'} value={running?.progress?.overall ?? null} ok={view?.kind === 'ok'}
                    aria-disabled={held || undefined} // focus stays on it while it waits (a disabled button would drop focus)
                    busyLabel={(pct) => (pct == null ? t('Importing…') : t('Importing {pct}%', { pct: String(pct) }))} doneLabel={t('Done')}
                    onClick={() => { if (!held) guided('/api/import/run', 'import', p.tier ? { tier: cur } : {}); }}>{waitFor && held ? t('Waiting for {job}', { job: waitFor }) : t('Import')}</ProgressBtn>
                  {guide.wait ? <span className="soft">{t('Importing; the progress shows at the top.')}</span> : back(2)}
                </div>
              </>
            )}
          </>
        )}
        {done && <><JobResult j={done} />{!again && <div className="inline"><Button onClick={() => { setGuide(null); void reload(); }}>{t('Done')}</Button></div>}</>}
      </>
    );
  }
  return (
    <div className="gpanel"><div className="gpanel-in">
      {guide.error && s !== 1 && <SettingsRow label={<span className="taken"><Alert />{t('That did not work')}</span>} detail={guide.error} />}
      <ol className="gsteps">
        {GSTEPS.map((x, i) => (
          <li key={x} className={i + 1 === s ? 'on' : i + 1 < s ? 'done' : undefined} aria-current={i + 1 === s ? 'step' : undefined}>
            <h3 className="gstep-t">{i + 1 < s && <Filled />}{x}</h3>
            {i + 1 === s && <div className="gstep-b">{body}</div>}
          </li>
        ))}
      </ol>
    </div></div>
  );
}

/* ---- watched folders (keepfold.watch); the app's periodic pass imports their new and changed files ---- */
const WATCH_KINDS: Record<string, string> = { docs: t('Documents'), notes: t('Notes'), repos: t('Code projects'), calendar: t('Calendar'), zotero: 'Zotero' };
function Watched({ wd }: { wd: D }) {
  const [path, setPath] = useState('');
  const [kind, setKind] = useState('docs');
  const [tier, setTier] = useState<string>(wd.tiers.docs || 'cloud');
  const [images, setImages] = useState(false);
  const aud = Object.entries(AUDIENCE).map(([value, label]) => ({ value, label }));
  return (
    <>
      <SettingsRow label={t('Watched folders')} value={wd.rows.length ? String(wd.rows.length) : t('none')}
        detail={t('Keepfold imports the new and changed files in these folders by itself, every 10 minutes while the app runs; files it has read are not read again until they change.')} />
      {wd.rows.map((w: D) => {
        const last = w.missing ? t('Not found; kept, and checked again on the next pass.')
          : w.last ? t('{at}: {line}', { at: w.last.at.replace('T', ' ').slice(0, 16), line: w.last.line }) : t('Not read yet: the first pass runs within 10 minutes.');
        return (
          <SettingsRow key={w.path} label={w.path} value={`${WATCH_KINDS[w.source] || w.source}, ${AUDIENCE[w.tier] || w.tier}`} detail={last}
            actions={<Button variant="quiet" aria-label={t('Stop watching: {path}', { path: w.path })} onClick={async () => { if (await post('/api/import/watch/remove', { path: w.path })) await reload(); }}>{t('Stop watching')}</Button>} />
        );
      })}
      <div className="pad">
        <Field id="w-path" label={t('Watch a folder (its full path)')} help={t('For Zotero, leave the path empty to use the library on this computer, or paste its data folder.')}>
          <TextInput id="w-path" placeholder="C:\Users\you\Documents\Papers" value={path} onChange={(e) => setPath(e.target.value)} />
          {kind === 'docs' && (
            <div style={{ flexBasis: '100%' }}><label><Box checked={images} onChange={setImages} /><span>{t('Include images')}</span></label></div>
          )}
          <Pick id="w-source" name={t('What the folder holds')} value={kind} options={Object.entries(WATCH_KINDS).map(([value, label]) => ({ value, label }))}
            onChange={(v) => { setKind(v); setTier(wd.tiers[v] || 'cloud'); }} />
          <Pick id="w-tier" name={t('Who may read its pages')} value={tier} options={aud} onChange={setTier} />
          <Button onClick={async () => { if (await post('/api/import/watch/add', { path, source: kind, tier, ...(kind === 'docs' ? { images } : {}) })) { toast.ok(t('Watching it: the first pass runs within 10 minutes.')); await reload(); } }}>{t('Watch')}</Button>
        </Field>
      </div>
    </>
  );
}

export function HistoryBody({ d }: { d: D }) {
  const guide = useStore(ui).guide;
  const wide = useMedia('(min-width: 1100px)');
  const cols = wide ? 2 : 1;
  const hi = d.history;
  const [dial, setDial] = useState<Record<string, { enters: string; stays_out: string }>>({}); // Source Dial: two lines on every card
  useEffect(() => { void api<{ dial?: typeof dial }>('/api/silo/dial').then((r) => setDial(r.dial || {}), () => {}); }, []);
  const open = guide ? CARDS.indexOf(guide.source) : -1;
  // the open card's panel spans the grid under that card's row: after the last card of the row
  const after = open < 0 ? -1 : Math.min(CARDS.length - 1, Math.ceil((open + 1) / cols) * cols - 1);
  const items: ReactNode[] = [];
  CARDS.forEach((id, i) => {
    if (!d.guides[id]?.name && id !== 'browser') return; // an answer without this source's guide (an empty one) draws no card for it
    const imp = d.imports[id], isOpen = open === i;
    const [name, blurb] = d.guides[id] ? [d.guides[id].name, CARD[id] as string] : (CARD[id] as string[]);
    const stat = imp ? (imp.count ? t('imported {count} on {date}', { count: imp.count.toLocaleString(), date: imp.when.slice(0, 10) }) : t('Not yet'))
      : id === 'browser' || id === 'google-activity' ? (hi.imported ? t('browsing last imported {date}', { date: hi.imported.slice(0, 10) }) : t('Not yet')) : '';
    items.push(
      <div className="gcard" key={id} id={`card-${id}`} data-open={isOpen ? '' : undefined}>
        <div className="gcard-main">
          <div className="gcard-top"><strong className="gcard-name">{name}</strong>{stat && <span className="st-tag gcard-stat num">{stat}</span>}</div>
          <span className="gcard-blurb soft">{blurb}</span>
          {dial[id] && <dl className="gcard-dial"><dt>{t('What enters')}</dt><dd>{dial[id].enters}</dd><dt>{t('What stays out')}</dt><dd>{dial[id].stays_out}</dd></dl>}
        </div>
        <Button aria-expanded={isOpen} aria-label={isOpen ? t('Close: {name}', { name }) : t('Start: {name}', { name })}
          onClick={() => { ui.set({ guide: isOpen ? null : { source: id, step: 1 } }); setOpened('history', true); }}>{isOpen ? t('Close') : t('Start')}</Button>
      </div>,
    );
    if (i === after) {
      items.push(<div className="gpanel-slot" key="panel" id="guide-panel">{open >= 0 && CARDS[open] === 'browser' ? <div className="gpanel"><div className="gpanel-in"><HistoryRows hist={d.history} from="setup" /></div></div> : <GuidePanel key={CARDS[open]} d={d} id={CARDS[open]} />}</div>);
    }
  });
  return (
    <>
      <p className="pad soft">{t('Bring in what you already have, one source at a time. Each guide shows how to get the file, then checks it before anything is imported.')}</p>
      <div className="gcards">{items}</div>
      <Silo />
      {d.watched && <Watched wd={d.watched} />}
    </>
  );
}
