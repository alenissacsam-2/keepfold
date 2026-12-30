import { Collapsible } from '@base-ui/react/collapsible';
import { ChevronRight, Download } from 'lucide-react';
import { useEffect, useRef, useState, type KeyboardEvent, type ReactNode } from 'react';
import DateLabel from '../DateLabel';
import { Lit, Button, Choices, CopyButton, ExtLink, Pre, Alert, Panel } from '../settings/ui';
import { Box, Input, State, Row as SettingsRow } from '../kit';
import { job, post } from '../actions';
import { SavedMark, announce, confirmDialog, savePulse, toast, useSaved } from '../feedback';
import { useMedia } from '../hooks';
import { AppLogo } from '../logos';
import { jobLabel } from '../jobnames';
import { onJobEnd, type Job } from '../job';
import { loadSection } from '../lifecycle';
import { t, tn, tr } from '../i18n';
import { createStore, useStore } from '../store';
import { dayMonth, heard, same, useCalls, type Call, type Seen } from '../setup/calls';
import { planThenApply } from '../setup/common';
import './connect.css';

/* R6 Connect AI apps (INVENTORY R6, S-4): AI apps, What cloud AI apps see, Claude Desktop skill, Context packs, Agent profiles.
   Rows are SettingsRow. Every word from the server (labels, files, snippets, notes, pack text) is set as text. The app boxes
   only choose: Apply (plan, a confirm that lists the exact files, then the job) is what changes anything. No vermilion:
   connecting an app is not memory moving. */
type Change = { change: string; label?: string; file?: string; detail?: string };
type Target = {
  id: string; label: string; detected: boolean; connected: boolean; stale?: boolean; private?: boolean; private_offer?: boolean;
  files: string[]; snippet?: string; commands?: boolean; note?: string; paste?: string; error?: string; undo?: { file: string; when: string }[];
};
type Size = { chars: number; text: string; hash: string; changed: boolean };
type Pack = { id: string; sizes: Size[] };
type Prof = { profiles: { match: string; scopes: string[] }[]; unknown: string[] };
type Spaces = { folders: { folder: string; space: string }[]; apps: { match: string; spaces: string[] }[]; names: string[] };
type Data = {
  targets: Target[]; vault: boolean; instructions: string; skill_zip: string; skill_zip_found: boolean; skill_url: string; hide_ids: boolean;
  skill_stale?: string[]; packs?: Pack[]; profiles?: Prof; scopes?: string[]; untrusted?: string[]; spaces?: Spaces;
};

const COPY_KEY = (navigator.platform || '').startsWith('Mac') ? 'Cmd+C' : 'Ctrl+C';
const SKILL_HOW = t('Skills cannot be installed by file. In Claude Desktop, open Settings \u2192 Capabilities. First turn on Code execution and file creation on that page, then upload this zip under Skills; /keepfold then works in Chat.');
const RESTART_DESKTOP = t('Claude Desktop loads Keepfold only when it starts, and closing its window does not stop it: right-click the Claude icon near the clock (the tray; on a Mac, the menu bar), choose Quit, then open Claude again.');
const COPY_FAIL = t('Copy failed; the text is in docs/CONNECT.md, and `keepfold setup` prints it.');
const OPS: Record<string, string> = { add: t('Add'), update: t('Update'), remove: t('Remove'), ran: t('Ran'), error: t('Error'), none: '', Restore: t('Restore') };

const reload = () => loadSection('connect');

/* ---- the last Apply: its rows, and what to do next (app.js resultNodes) ---- */
const last = createStore({ j: null as Job | null });
type Result = { rows?: Change[]; cancelled?: boolean; ok?: boolean; need?: string };
const resultOf = (j: Job) => (j.result ?? {}) as Result;
const failed = (j: Job) => !!j.error || (resultOf(j).ok === false && !resultOf(j).cancelled && !resultOf(j).need);
const desktopChanged = (j: Job) => (resultOf(j).rows ?? []).some((x) => (x as Change & { id?: string }).id === 'claude-desktop' && x.change !== 'error');
onJobEnd.push((j) => {
  if (j.section !== 'connect') return;
  last.set({ j });
  if (!failed(j) && desktopChanged(j)) toast(RESTART_DESKTOP, { long: true });
});

/** The files an Apply or an Undo touches: one line each, the file as code text. Scrolls past half the screen. */
function Changes({ rows, lead }: { rows: Change[]; lead?: string }) {
  return (
    <>
      {lead && <p className="soft">{lead}</p>}
      <ul className="cn-chg" tabIndex={0} aria-label={t('Files')}>
        {rows.map((r, i) => (
          <li key={i}>
            <span className="cn-op">{r.change === 'error' && <Alert />}{OPS[r.change] ?? r.change}</span>
            {r.label && <strong>{r.label}</strong>}
            {r.file && <code className="cn-file">{r.file}</code>}
            {r.detail && <span className="soft">{r.detail}</span>}
          </li>
        ))}
      </ul>
    </>
  );
}

function LastApply() {
  const j = useStore(last).j;
  if (!j) return null;
  const r = resultOf(j);
  return (
    <Panel title={t('Last action: {name}', { name: jobLabel(j.name) })} id="connect-last" note={failed(j) ? t('failed') : t('finished')}>
      {j.error && <SettingsRow label={t('Failed')} detail={j.error} />}
      {r.cancelled && <SettingsRow label={t('Cancelled')} detail={t('Stopped before it finished; run it again any time.')} />}
      {r.rows && (r.rows.length ? <div className="cn-pad"><Changes rows={r.rows} /></div> : <p className="pad soft">{t('Nothing changed.')}</p>)}
      {desktopChanged(j) && <SettingsRow label={t('Next: restart Claude Desktop')} detail={RESTART_DESKTOP} />}
    </Panel>
  );
}

/* ---- AI apps ---- */
const moveDialog = () => confirmDialog({
  title: t('Move Keepfold to Applications'), ok: t('Move'),
  body: (
    <>
      <p className="soft">{t('Keepfold is running from a temporary place, so it cannot connect AI apps yet. Move copies it to your Applications folder and opens it from there.')}</p>
      <p className="soft">{t('If Move does not work: quit Keepfold, drag Keepfold from its disk image or your Downloads folder to Applications in Finder, and open it from there.')}</p>
    </>
  ),
  run: async () => { if (await post('/api/app/move', {})) toast.ok(t('Keepfold is reopening from Applications.')); },
});

function App({ a, d, on, priv, setOn, setPriv }: { a: Target; d: Data; on: boolean; priv: boolean; setOn: (v: boolean) => void; setPriv: (v: boolean) => void }) {
  const [open, setOpen] = useState(false);
  const off = !a.detected && !a.connected;
  // the tag: Connected (filled glyph) or Out of date (half glyph); a changed state fades in once, never on the first draw
  const tag = a.stale ? 'warn' : a.connected ? 'ok' : '';
  const was = useRef('');
  const moved = was.current !== '' && was.current !== tag;
  useEffect(() => { was.current = tag || 'none'; });
  const sub = off ? t('Not found on this computer.') : a.stale ? t('Its Keepfold entry is out of date (another folder or program). Apply updates it.')
    : a.connected ? t('Keepfold is connected.') : t('Found on this computer; not connected.');
  const paste = !!a.paste && !off;
  const undo = () => confirmDialog({
    title: t('Undo the last change to {name}?', { name: a.label }), ok: t('Restore'), cancelFirst: true,
    body: <Changes lead={t('Keepfold puts these files back as they were before its last change. Each file as it is now is backed up first.')}
      rows={(a.undo ?? []).map((u) => ({ change: 'Restore', file: u.file, detail: t('backup from {when}', { when: u.when }) }))} />,
    run: async () => {
      const r = await post<{ rows: unknown[] }>('/api/connect/undo', { id: a.id });
      if (r) {
        toast.ok(r.rows.length === 1 ? t('Restored a file.') : t('Restored {n} files.', { n: String(r.rows.length) }));
        void reload();
      }
    },
  });
  return (
    <div className="cn-t" data-off={off ? '' : undefined} data-id={a.id}>
      <SettingsRow
        label={<span className="cn-name"><AppLogo id={a.id} /><span data-user-content>{a.label}</span></span>}
        value={tag ? <span key={tag} className={'cn-tag' + (moved ? ' cn-fade' : '')}><State s={tag} word={tag === 'ok' ? t('Connected') : t('Out of date')} /></span> : undefined}
        detail={<><span className="block">{sub + (a.error ? ` ${a.error}` : '')}</span>{paste && <span className="block">{a.paste}</span>}</>}
        check={{ id: `cb-${a.id}`, checked: on, disabled: off, quiet: true, onChange: (v) => setOn(v) }}
        actions={(paste || !!a.undo?.length) ? (
          <>
            {paste && <CopyButton label={t('Copy instructions')} text={() => d.instructions} fail={COPY_FAIL} />}
            {!!a.undo?.length && <Button variant="quiet" aria-label={t('Undo the last change to {name}', { name: a.label })} onClick={undo}>{t('Undo the last change')}</Button>}
          </>
        ) : undefined}
      />
      {a.private_offer && (
        <div className="cn-nest">
          <SettingsRow label={t('Include private browsing search (this computer only)')} check={{ id: `pv-${a.id}`, checked: priv, quiet: true, onChange: (v) => setPriv(v) }} />
        </div>
      )}
      <Collapsible.Root className="cn-what" open={open} onOpenChange={setOpen}>
        <Collapsible.Trigger className="st-more" aria-label={t('What this changes: {name}', { name: a.label })}>
          <ChevronRight className="st-chev" size={16} strokeWidth={1.75} aria-hidden="true" />
          {t('What this changes')}
        </Collapsible.Trigger>
        <Collapsible.Panel>
          <div className="cn-panel">
            {a.files.length > 0 && (
              <>
                <p className="soft">{t('Files:')}</p>
                <ul className="cn-files">{a.files.map((f) => <li key={f}><code>{f}</code></li>)}</ul>
              </>
            )}
            {a.snippet ? (
              <>
                <p className="soft">{a.commands ? t('Commands Keepfold runs:') : t('The entry Keepfold adds:')}</p>
                <Pre text={a.snippet} fail={COPY_FAIL} />
              </>
            ) : <p className="soft">{t('Set up a notes folder first; the entry points at it.')}</p>}
            {a.note && <p className="soft">{a.note}</p>}
          </div>
        </Collapsible.Panel>
      </Collapsible.Root>
    </div>
  );
}

function Apps({ d }: { d: Data }) {
  // the apps on this computer are full rows; the rest are one folded group of names
  const here = (x: Target) => x.detected || x.connected;
  const rows = d.targets.filter(here), missing = d.targets.filter((x) => !here(x));
  const phone = useMedia('(max-width: 767.98px)');
  const init = () => Object.fromEntries(d.targets.map((t) => [t.id, t.connected]));
  const initPv = () => Object.fromEntries(d.targets.map((t) => [t.id, !!t.private]));
  const [want, setWant] = useState<Record<string, boolean>>(init);
  const [pv, setPv] = useState<Record<string, boolean>>(initPv);
  useEffect(() => { setWant(init()); setPv(initPv()); }, [d.targets]); // eslint-disable-line react-hooks/exhaustive-deps
  const found = d.targets.filter((t) => t.detected).length, on = d.targets.filter((t) => t.connected).length;
  // Apply leads the page only when a box differs from what is connected now
  const ticked = d.targets.filter((x) => here(x) && (!!want[x.id] !== x.connected || (!!x.private_offer && !!want[x.id] && !!pv[x.id] !== !!x.private))).length;
  const changed = ticked > 0;
  const bar = phone && changed; // on a phone the Apply waits in a bar above the tab bar while something is ticked, so it is never 15 rows away
  const apply = async () => {
    const w: Record<string, boolean | 'private'> = {};
    for (const t of d.targets) if (t.detected || t.connected) w[t.id] = want[t.id] && t.private_offer && pv[t.id] ? 'private' : !!want[t.id];
    const p = await post<{ rows?: Change[]; move?: boolean }>('/api/connect/plan', { want: w });
    if (!p) return;
    if (p.move) { moveDialog(); return; } // a translocated Mac app connects nothing
    if (!p.rows?.length) { toast(t('Nothing to change.')); return; }
    confirmDialog({
      title: t('Apply these changes?'), ok: t('Apply'),
      body: <Changes lead={t('Keepfold will change these files, backing each one up first:')} rows={p.rows} />,
      run: () => job('/api/connect/apply', { want: w }),
    });
  };
  return (
    <>
      <Panel title={t('AI apps')} id="connect-apps" note={<span className="num">{t('{found} found, {on} connected', { found, on })}</span>}
        action={bar ? undefined : <Button variant={changed ? 'primary' : 'secondary'} onClick={apply}>{t('Apply…')}</Button>}>
        {rows.map((t) => (
          <App key={t.id} a={t} d={d} on={!!want[t.id]} priv={!!pv[t.id]}
            setOn={(v) => setWant((w) => ({ ...w, [t.id]: v }))} setPriv={(v) => setPv((w) => ({ ...w, [t.id]: v }))} />
        ))}
        {rows.length === 0 && <p className="pad soft">{t('No AI app was found on this computer yet.')}</p>}
        {missing.length > 0 && (
          <Collapsible.Root className="cn-miss" id="connect-missing">
            <Collapsible.Trigger className="st-more">
              <ChevronRight className="st-chev" size={16} strokeWidth={1.75} aria-hidden="true" />
              {t('Not found on this computer ({n})', { n: String(missing.length) })}
            </Collapsible.Trigger>
            <Collapsible.Panel keepMounted>
              <ul className="cn-missing">{missing.map((x) => <li key={x.id} data-id={x.id}><AppLogo id={x.id} /><span data-user-content>{x.label}</span></li>)}</ul>
            </Collapsible.Panel>
          </Collapsible.Root>
        )}
        <p className="cn-foot">{d.vault ? t('Apply shows the exact files first. Backups are named <file>.keepfold-<date>.bak, next to each file.') : t('Set up a notes folder first (Setup); each entry points at it.')}</p>
      </Panel>
      {bar && (
        <div className="cn-bar" id="connect-bar" role="group" aria-label={t('Apply your choices')}>
          <span className="cn-bar-t">{tn(ticked, '{n} change ready', '{n} changes ready')}</span>
          <Button variant="primary" onClick={apply}>{t('Apply…')}</Button>
        </div>
      )}
    </>
  );
}

/* ---- What cloud AI apps see ---- */
function Seen({ d }: { d: Data }) {
  const [ids, setIds] = useState(d.hide_ids);
  useEffect(() => setIds(d.hide_ids), [d.hide_ids]);
  const put = async (v: boolean) => {
    if (!(await post('/api/privacy', { hide_ids: v }))) return false;
    void reload();
    return true;
  };
  // hiding applies at once with Undo; showing the numbers to cloud apps waits for a yes (instant apply would already have shared them)
  const flip = async (v: boolean) => {
    const was = ids;
    const go = async () => {
      if (!(await put(v))) return false;
      setIds(v);
      toast(t('Saved.'), { kind: 'ok', action: [t('Undo'), () => { setIds(was); void put(was); }] });
      return true;
    };
    if (v || !was) return go();
    confirmDialog({
      title: t('Show ID numbers to cloud AI apps?'), ok: t('Show them'), cancelFirst: true,
      body: <p>{t('Aadhaar, PAN, passport and card numbers on your pages will reach Claude, ChatGPT, Gemini and other cloud AI apps as they are.')}</p>,
      run: () => { void go(); },
    });
    return false;
  };
  return (
    <Panel title={t('What cloud AI apps see')} id="connect-see">
      <SettingsRow label={t('Hide ID numbers from cloud AI apps')} check={{ id: 'c-ids', switch: true, checked: ids, onChange: flip }}
        detail={t('On (the default): Aadhaar, PAN, passport and card numbers are replaced with a note before Claude, ChatGPT, Gemini or any other cloud AI app gets your pages. Your notes folder and your local model keep the full numbers.')} />
    </Panel>
  );
}

/* ---- Claude Desktop skill ---- */
function Skill({ d }: { d: Data }) {
  return (
    <Panel title={t('Claude Desktop skill')} id="connect-skill">
      <SettingsRow label={<span data-user-content>keepfold-skill.zip</span>} value={d.skill_zip_found ? <code>{d.skill_zip}</code> : undefined} detail={SKILL_HOW}
        actions={d.skill_zip_found ? (
          <>
            <Button aria-label={t('Open folder: Claude Desktop skill')} onClick={() => post('/api/open', { what: 'skill_zip' })}>{t('Open folder')}</Button>
            <CopyButton text={() => d.skill_zip} fail={t('Copy failed; select the path and copy it.')} />
          </>
        ) : /^https?:\/\//i.test(d.skill_url ?? '') ? (
          <a className="k-btn" data-sm data-variant="secondary" href={d.skill_url} target="_blank" rel="noopener noreferrer" aria-label={t('Download {file}, opens a website', { file: 'keepfold-skill.zip' })}>
            {t('Download {file}', { file: 'keepfold-skill.zip' })}
            <Download size={14} strokeWidth={1.75} aria-hidden="true" />
          </a>
        ) : undefined} />
      {(d.skill_stale ?? []).map((m, i) => <SettingsRow key={i} state={<State s="warn" />} label={t('A skill copy is older than this Keepfold')} detail={m} />)}
    </Panel>
  );
}

/* ---- Context packs: for web chats with no MCP; Copy, else the text is selected ---- */
const PACK_NAMES: Record<string, string> = { general: t('General'), coding: t('Coding'), writing: t('Writing'), interview: t('Interview'), research: t('Research'), review: t('Review') };
const PACK_PREFS: Record<string, string> = {
  interview: t('career and communication preferences, for a job interview practice chat'),
  research: t('learning, project and communication preferences, for a research collaboration chat'),
  review: t('coding and communication preferences, for a code review chat'),
};
const n0 = (n: number) => n.toLocaleString('en-US');

function PackRow({ p }: { p: Pack }) {
  const name = PACK_NAMES[p.id] ?? p.id;
  const [chars, setChars] = useState(p.sizes[0]?.chars ?? 0); // 1,500 characters each time the page opens
  const [open, setOpen] = useState(false);
  const [copied, setCopied] = useState('');
  const [pick, setPick] = useState(0);
  const area = useRef<HTMLTextAreaElement>(null);
  useEffect(() => {
    if (!pick) return;
    const f = requestAnimationFrame(() => { area.current?.focus(); area.current?.select(); });
    return () => cancelAnimationFrame(f);
  }, [pick]);
  if (!p.sizes.some((s) => s.text)) return <SettingsRow label={name} detail={t('Nothing to pack yet: add lines to your core or preferences page.')} />;
  const cur = p.sizes.find((s) => s.chars === chars) ?? p.sizes[0];
  const changed = cur.changed && copied !== cur.hash;
  const sizeLabel = (s: Size) => <>{n0(s.chars)}<span className="visually-hidden"> {t('characters')}</span></>;
  return (
    <SettingsRow
      id={`pack-${p.id}`}
      label={name}
      value={<span className="num">{tn(cur.text.length, '{n} character', '{n} characters')}</span>}
      detail={(
        <>
          <span className="block">{t('Your pinned core, then your {what}. Paste it at the start of a chat. Private pages are never in it.', { what: PACK_PREFS[p.id] ?? (p.id === 'general' ? t('preferences') : t('{name} preferences', { name: name.toLowerCase() })) })}</span>
          {changed && <span className="cn-stale"><span className="cn-dot" aria-hidden="true" />{t('Changed since your last copy')}</span>}
          <Choices kind="many" label={t('{name} pack size', { name })} options={p.sizes.map((s) => ({ value: String(s.chars), label: sizeLabel(s) }))}
            value={[String(cur.chars)]} onToggle={(v) => setChars(Number(v))} />
          <Collapsible.Root className="cn-what" open={open} onOpenChange={setOpen}>
            <Collapsible.Trigger className="st-more cn-text-trigger">
              <ChevronRight className="st-chev" size={16} strokeWidth={1.75} aria-hidden="true" />
              {t('Show the text')}
            </Collapsible.Trigger>
            <Collapsible.Panel>
              <textarea ref={area} className="st-well" readOnly rows={12} value={cur.text} aria-label={t('{name} pack text', { name })} onFocus={(e) => e.currentTarget.select()} />
            </Collapsible.Panel>
          </Collapsible.Root>
        </>
      )}
      actions={(
        <CopyButton text={() => cur.text}
          fail={() => { setOpen(true); setPick((n) => n + 1); toast(t('Copy is blocked here; the text is selected, press {key}.', { key: COPY_KEY })); }}
          onDone={() => { void post('/api/connect/copied', { pack: p.id, chars: cur.chars, hash: cur.hash }).then((r) => r && setCopied(cur.hash)); }} />
      )}
    />
  );
}

/* ---- Agent profiles: which scopes each AI app gets over MCP; saved at once, from this page only ---- */
const clone = (p: Prof): Prof => ({ profiles: p.profiles.map((x) => ({ ...x, scopes: [...x.scopes] })), unknown: [...p.unknown] });
const scopeName = (s: string) => (s === 'all' ? t('everything except private') : s);

function PBox({ id, label, text, checked, change }: { id: string; label: string; text?: string; checked: boolean; change: (on: boolean) => Promise<boolean> }) {
  const [saved, save] = useSaved();
  const [on, setOn] = useState(checked);
  const ref = useRef<HTMLLabelElement>(null);
  useEffect(() => setOn(checked), [checked]);
  return (
    <label className="cn-pbox" ref={ref}>
      <Box id={id} checked={on} aria-label={label}
        onChange={async (n) => {
          setOn(n);
          if (await change(n)) save(ref.current);
          else setOn(!n);
        }} />
      {text && <span>{text}</span>}
      <SavedMark on={saved} />
    </label>
  );
}

function Profiles({ profiles, scopes }: { profiles: Prof; scopes: string[] }) {
  const [data, setData] = useState(() => clone(profiles));
  const dr = useRef(data);
  useEffect(() => { dr.current = clone(profiles); setData(dr.current); }, [profiles]);
  const wide = useMedia('(min-width: 720px)');
  const flip = (p: Prof, key: number | 'other', s: string, on: boolean) => {
    const list = key === 'other' ? p.unknown : p.profiles[key].scopes;
    const i = list.indexOf(s);
    if (on && i < 0) list.push(s);
    if (!on && i >= 0) list.splice(i, 1);
  };
  const change = (key: number | 'other', s: string) => async (on: boolean) => {
    const next = clone(dr.current);
    flip(next, key, s, on);
    dr.current = next;
    setData(next);
    if (await post('/api/profiles', next)) return true;
    const back = clone(dr.current); // the post failed: the box goes back
    flip(back, key, s, !on);
    dr.current = back;
    setData(back);
    return false;
  };
  type Line = { key: number | 'other'; title: string; sub: string; list: string[] };
  const lines: Line[] = [
    ...data.profiles.map((p, i) => ({ key: i, title: t('Apps whose name contains “{match}”', { match: p.match }), sub: t('The first name that matches the app wins.'), list: p.scopes })),
    { key: 'other', title: t('Any other app'), sub: t('Apps no name above matches.'), list: data.unknown },
  ];
  const box = (l: Line, s: string, text?: string) => (
    <PBox id={`pf-${l.key}-${s}`} label={t('{rule}: {scope}', { rule: l.title, scope: scopeName(s) })} text={text} checked={l.list.includes(s)} change={change(l.key, s)} />
  );
  return (
    <Panel title={t('Agent profiles')} id="connect-profiles" note={t('what each AI app may read')}>
      {wide ? (
        <div className="cn-tbl" role="region" aria-label={t('Agent profiles table')} tabIndex={0}>
          <table>
            <caption className="visually-hidden">{t('Which scopes each AI app may read')}</caption>
            <thead>
              <tr>
                <th scope="col"><span className="visually-hidden">{t('Rule')}</span></th>
                {scopes.map((s) => <th key={s} scope="col" data-user-content={s === 'all' ? undefined : ''}>{scopeName(s)}</th>)}
              </tr>
            </thead>
            <tbody>
              {lines.map((l) => (
                <tr key={l.key}>
                  <th scope="row">{l.title}<span className="block soft">{l.sub}</span></th>
                  {scopes.map((s) => <td key={s}>{box(l, s)}</td>)}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : lines.map((l) => (
        <fieldset key={l.key} className="cn-fs">
          <legend>{l.title}</legend>
          <p className="soft">{l.sub}</p>
          {scopes.map((s) => <div key={s}>{box(l, s, scopeName(s))}</div>)}
        </fieldset>
      ))}
      <p className="cn-foot">{t('core: your pinned lines. projects: your project pages. learning: also the teaching contract. Each other scope: that section of your preferences. personal: your profile, goals, journal, people and past chats.')}</p>
      <p className="cn-foot">{t('Private pages never go to an AI app over MCP, under any profile.')}</p>
    </Panel>
  );
}

/* ---- Borrowed this week: the circulation ledger. Per AI app on this computer its last call and the lines it was served, from the
   X-ray's calls (setup/calls.ts); a not-connected app has its Connect in the row. Counts cover each app's last 20 calls. ---- */
function Ledger({ d, seen }: { d: Data; seen: Seen[] | null }) {
  const apps = d.targets.filter((t) => t.detected || t.connected);
  const now = Date.now();
  const rows = apps.map((t) => ({ t, s: (seen ?? []).find((x) => same(x.client, t)) }));
  const total = rows.reduce((n, r) => n + (r.s?.weekLines ?? 0), 0);
  const blocked = !d.vault;
  const connect = (t: Target) => planThenApply({ [t.id]: true }, () => job('/api/connect/apply', { want: { [t.id]: true } }));
  return (
    <Panel title={t('Borrowed this week')} id="connect-ledger" note={t('{from} to {to}', { from: dayMonth(now - 6 * 86400e3), to: dayMonth(now) })}>
      {!rows.length ? (
        <p className="pad soft">
          {tr('No AI app was found on this computer. {link}, or paste Keepfold into an agent below.', { link: <ExtLink href="https://claude.ai/download" name={t('Get Claude Desktop, opens a website')}>{t('Get Claude Desktop')}</ExtLink> })}
        </p>
      ) : (
        <div className="cn-lw">
          <table className="cn-ledger" aria-label={t('What each AI app borrowed from Keepfold this week')}>
            <thead><tr><th scope="col">{t('App')}</th><th scope="col">{t('Last borrowed')}</th><th scope="col" className="n">{t('Cards')}</th></tr></thead>
            <tbody>
              {rows.map(({ t: a, s }) => {
                const last = s?.calls[0];
                return (
                  <tr key={a.id} data-id={a.id}>
                    <th scope="row"><span className="cn-ln" data-user-content>{a.label}</span><span className="cn-st">{a.stale ? t('Out of date') : a.connected ? t('Connected') : t('Not connected')}</span></th>
                    {a.connected ? (
                      <>
                        <td>{!seen ? <span className="cn-sk" aria-hidden="true" /> : last ? <DateLabel ts={last.ts} words={dayMonth(last.ts)} /> : <span className="date-label">{t('Not yet')}</span>}</td>
                        <td className="n">{!seen ? <span className="cn-sk cn-sk-n" aria-hidden="true" /> : s ? s.weekLines.toLocaleString('en-US') : '0'}</td>
                      </>
                    ) : (
                      <td colSpan={2} className="cn-go">
                        <Button aria-label={t('Connect {name}', { name: a.label })} disabled={blocked} aria-describedby={blocked ? 'cn-need' : undefined} onClick={() => connect(a)}>{t('Connect')}</Button>
                      </td>
                    )}
                  </tr>
                );
              })}
            </tbody>
            <tfoot><tr><th scope="row">{t('Lent this week')}</th><td colSpan={2} className="n">{seen ? total.toLocaleString('en-US') : ''}</td></tr></tfoot>
          </table>
        </div>
      )}
      {blocked && rows.length > 0 && <p className="pad soft" id="cn-need">{t('Set up a notes folder first (Setup); each entry points at it.')}</p>}
      {rows.some((r) => r.t.connected) && !total && seen && <p className="pad soft">{t('No app has borrowed a card yet. Ask a connected app anything and its first call shows here.')}</p>}
    </Panel>
  );
}

/* ---- Paste this into your agent: for an agent Keepfold cannot set up by file. Copy starts the watch; the first call from any app
   after it is the one-line confirmation, with the save pulse. ---- */
function PasteCard({ d, seen }: { d: Data; seen: Seen[] | null }) {
  const [since, setSince] = useState<number | null>(null);
  const ref = useRef<HTMLDivElement>(null);
  const got: Call | undefined = since === null ? undefined : (seen ?? []).flatMap((x) => x.calls).filter((c) => new Date(c.ts).getTime() >= since).sort((a, b) => (a.ts < b.ts ? 1 : -1))[0];
  const gotTs = got?.ts;
  useEffect(() => {
    if (!got) return;
    savePulse(ref.current);
    announce(heard(got)); // after the pulse, whose own "Saved" would otherwise be what is read
  }, [gotTs]); // eslint-disable-line react-hooks/exhaustive-deps
  if (!d.instructions) return null;
  return (
    <Panel title={t('Paste this into your agent')} id="connect-paste">
      <p className="pad soft">{t('For an agent Keepfold cannot set up by file: paste this into it once, and it reads Keepfold in every chat.')}</p>
      <div className="cn-paste inset" ref={ref}>
        <pre data-user-content tabIndex={0} aria-label={t('Instructions for your agent')}>{d.instructions}</pre>
        <CopyButton label={t('Copy for your agent')} text={() => d.instructions} fail={COPY_FAIL} onDone={() => setSince(Date.now())} />
      </div>
      <div role="status" className="cn-watch">
        {got ? <Lit>{t('{client} connected. {heard}', { client: got.client, heard: heard(got) })}</Lit>
          : since !== null ? <p className="soft">{t('Waiting for your agent’s first call. Paste it into the agent, then ask it anything.')}</p> : null}
      </div>
    </Panel>
  );
}

/* ---- The summary at the top: the three things to know before ticking an app. Words only; every line restates what the page below
   already does, and changes nothing. It starts closed. ---- */
function Summary() {
  return (
    <Collapsible.Root className="k-tile st-panel st-foldpanel" data-tone="card" id="connect-summary" defaultOpen={false}>
      <h2 className="st-foldh">
        <Collapsible.Trigger className="st-foldtrigger">
          <ChevronRight className="st-chev" size={16} strokeWidth={1.75} aria-hidden="true" />
          {t('Before you connect an app')}
        </Collapsible.Trigger>
      </h2>
      <Collapsible.Panel keepMounted>
        <dl className="cn-sum">
          <div><dt>{t('What a connected app can read')}</dt><dd>{t('Your pinned lines and the pages your profile allows, as it asks for them. Under Advanced you can change what each app may read.')}</dd></div>
          <div><dt>{t('What it cannot read')}</dt><dd>{t('Private pages, never, under any profile. Cloud apps also never get your ID numbers unless you turn that off below.')}</dd></div>
          <div><dt>{t('What Apply changes')}</dt><dd>{t('Only the settings files of the apps you tick: it adds or removes Keepfold there, after listing each file, and backs each one up first. Your notes are not touched.')}</dd></div>
        </dl>
      </Collapsible.Panel>
    </Collapsible.Root>
  );
}

/* ---- Trusted apps: stop trusting an AI app (keepfold.trust). Its notes stay but leave every app's answers, its new saves are
   refused, its grades leave your levels; ticking it again restores all of it. Saved at once, from this page only. ---- */
function Trusted({ untrusted, seen }: { untrusted: string[]; seen: Seen[] | null }) {
  const [off, setOff] = useState(() => new Set(untrusted));
  useEffect(() => setOff(new Set(untrusted)), [untrusted]);
  const names = [...new Set([...(seen ?? []).map((x) => x.client), ...off])].filter((a) => a !== 'keepfold-app' && a !== 'unknown').sort();
  const change = (app: string) => async (on: boolean) => {
    if (!(await post('/api/trust', { app, trusted: on }))) return false;
    setOff((was) => { const next = new Set(was); if (on) next.delete(app); else next.add(app); return next; });
    return true;
  };
  return (
    <Panel title={t('Trusted apps')} id="connect-trust" note={t('what each AI app may save')}>
      <p className="pad soft">{t('Untick an app to stop trusting it. Its notes stay, but Keepfold leaves them out of every app’s answers, refuses what it tries to save, and leaves its grades out of your levels. Tick it again and all of it comes back.')}</p>
      {names.length ? names.map((a) => (
        <PBox key={a} id={`tr-${a}`} label={t('Trust {app}', { app: a })} text={a} checked={!off.has(a)} change={change(a)} />
      )) : <p className="pad soft">{t('No AI app has called Keepfold yet.')}</p>}
    </Panel>
  );
}

/* ---- Spaces: School, Work, Family or your own names (keepfold.spaces). Tick the spaces an app may read; with none ticked it reads
   everything, as today. Only ever hides more, at read time; untick or remove a rule and every page is back. Saved at once, from
   this page only. A page is in a space by a folder rule here or by a `space:` line of its own. ---- */
function SpacesPanel({ cfg, seen }: { cfg: Spaces; seen: Seen[] | null }) {
  const [data, setData] = useState(cfg);
  useEffect(() => setData(cfg), [cfg]);
  const [folder, setFolder] = useState('');
  const [space, setSpace] = useState('');
  const save = async (folders: Spaces['folders'], apps: Spaces['apps']) => {
    const r = await post<{ spaces: Spaces }>('/api/spaces', { folders, apps });
    if (r) setData(r.spaces);
    return !!r;
  };
  const apps = [...new Set([...(seen ?? []).map((x) => x.client), ...data.apps.map((a) => a.match)])].filter((a) => a !== 'keepfold-app' && a !== 'unknown').sort();
  const change = (app: string, s: string) => async (on: boolean) => {
    const have = data.apps.find((a) => a.match === app)?.spaces ?? [];
    const list = on ? [...have, s] : have.filter((x) => x !== s);
    return save(data.folders, [...data.apps.filter((a) => a.match !== app), ...(list.length ? [{ match: app, spaces: list }] : [])]);
  };
  const add = async () => {
    if (!folder.trim() || !space.trim() || !(await save([...data.folders, { folder, space }], data.apps))) return;
    setFolder('');
    setSpace('');
  };
  const enter = (e: KeyboardEvent) => { if (e.key === 'Enter' && !e.nativeEvent.isComposing) { e.preventDefault(); void add(); } };
  return (
    <Panel title={t('Spaces')} id="connect-spaces" note={t('which pages each AI app may read')}>
      <p className="pad soft">{t('Spaces keep your pages apart: School, Work, Family or names of your own. Tick the spaces an app may read. With none ticked it reads everything, as today; with some ticked it reads only those, and gets no past chats. A page is in a space by a folder rule below or by a space: line at the top of the page.')}</p>
      {data.names.length && apps.length ? apps.map((a) => (
        <fieldset key={a} className="cn-fs">
          <legend>{a}</legend>
          {data.names.map((s) => (
            <div key={s}>
              <PBox id={`sp-${a}-${s}`} label={t('{app} may read {space}', { app: a, space: s })} text={s} checked={!!data.apps.find((x) => x.match === a)?.spaces.includes(s)} change={change(a, s)} />
            </div>
          ))}
        </fieldset>
      )) : <p className="pad soft">{data.names.length ? t('No AI app has called Keepfold yet.') : t('No space yet. Add a folder rule below to make one.')}</p>}
      {data.folders.map((r) => (
        <SettingsRow key={r.folder} label={t('{folder} holds {space}', { folder: r.folder, space: r.space })}
          actions={<Button variant="quiet" onClick={() => save(data.folders.filter((x) => x !== r), data.apps)}>{t('Remove')}</Button>} />
      ))}
      <SettingsRow
        label={(
          <span className="cn-new">
            <label htmlFor="sp-folder">{t('Folder')}</label>
            <Input id="sp-folder" className="st-in" type="text" value={folder} maxLength={200} spellCheck={false} autoComplete="off" placeholder="notes" onChange={(e) => setFolder(e.target.value)} onKeyDown={enter} />
            <label htmlFor="sp-space">{t('Space')}</label>
            <Input id="sp-space" className="st-in" type="text" value={space} maxLength={40} autoComplete="off" placeholder={t('Work')} onChange={(e) => setSpace(e.target.value)} onKeyDown={enter} />
          </span>
        )}
        actions={<Button variant={folder.trim() && space.trim() ? 'primary' : 'secondary'} onClick={add}>{t('Add folder rule')}</Button>} />
    </Panel>
  );
}

/* ---- Advanced: the agent profiles and the history of what each app borrowed. Folded, but kept in the page (keepMounted). ---- */
function Advanced({ d, seen }: { d: Data; seen: Seen[] | null }) {
  return (
    <Collapsible.Root className="cn-adv" id="connect-advanced">
      <Collapsible.Trigger className="st-more">
        <ChevronRight className="st-chev" size={16} strokeWidth={1.75} aria-hidden="true" />
        {t('Advanced: profiles and history')}
      </Collapsible.Trigger>
      <Collapsible.Panel keepMounted>
        {d.profiles && <Profiles profiles={d.profiles} scopes={d.scopes ?? []} />}
        {d.untrusted && <Trusted untrusted={d.untrusted} seen={seen} />}
        {d.spaces && <SpacesPanel cfg={d.spaces} seen={seen} />}
        <Ledger d={d} seen={seen} />
      </Collapsible.Panel>
    </Collapsible.Root>
  );
}

function Connect({ d }: { d: Data }) {
  const seen = useCalls();
  return (
    <>
      <Summary />
      <Apps d={d} />
      <PasteCard d={d} seen={seen} />
      <Seen d={d} />
      <Skill d={d} />
      {d.packs && (
        <Panel title={t('Context packs')} id="connect-packs" note={t('for ChatGPT, Gemini and other web chats')}>
          {d.packs.map((p) => <PackRow key={p.id} p={p} />)}
        </Panel>
      )}
      <Advanced d={d} seen={seen} />
      <LastApply />
    </>
  );
}

export const connectScreen = (d: Data): ReactNode => <Connect d={d} />;
