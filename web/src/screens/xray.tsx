import { Collapsible } from '@base-ui/react/collapsible';
import { Select } from '@base-ui/react/select';
import { Tabs } from '@base-ui/react/tabs';
import { Tooltip } from '@base-ui/react/tooltip';
import { Check, ChevronDown, ChevronRight } from 'lucide-react';
import { createContext, useContext, useRef, type KeyboardEvent, type MouseEvent, type ReactNode } from 'react';
import { Row, State } from '../Board';
import { Card, Empty } from './card';
import Chips from '../Chips';
import { show } from '../route';
import Button from '../Button';
import { post } from '../actions';
import { daysAgo } from '../ago';
import { toast } from '../feedback';
import { loadSection } from '../lifecycle';
import { t, tn, tr } from '../i18n';
import { createStore, useStore } from '../store';
import '../xray.css';

/* R12 (with R3d's Test recall tab) What AI apps were told (INVENTORY R12, S-3): Pinned and muted, Compare two apps, then one board
   per AI app (its wide-read warning, the Reads: chips, Served most often, a dry run, a trace, and each
   call as a folding row). Every word of a note or page is text; the server resolves ids to titles and
   a private page is only "a private page". Pin, Mute and Got it answer with the whole view: it replaces
   the screen's data until a newer GET arrives (`posted`). The kept state (open calls, dry runs, traces,
   the compare form) lives here, above the screen, so it survives a redraw and a visit elsewhere. */
type Item = { id?: string; token?: string; kind: string; title: string; where?: string; pinned?: boolean; muted?: boolean; count?: number };
type Block = { block: string; items: Item[] };
type Call = { ts?: string; tool: string; chars: number; served: Block[]; trimmed: Block[] };
type Wide = { n: number; day: string; end: string };
type Client = {
  client: string; name: string; total: number; scopes: string[]; rule: string | null; shared: string[]; often: Item[]; wide?: Wide | null; calls: Call[];
};
type Profiles = { profiles: { match: string; scopes: string[] }[]; unknown: string[] };
type Data = { clients: Client[]; pinned: Item[]; muted: Item[]; profiles: Profiles; profiles_max: number; all_scopes: string[] };
type Dry = { served: Block[]; trimmed: Block[]; chars: number };
type Hit = Item & { tool: string; ts?: string; words?: string[] };
type Traced = { calls: number; hits: Hit[] };
type Side = Dry & { withheld: string[] };
type Cmp = { a: Side; b: Side; an: string; bn: string };

const BLOCK: Record<string, string> = {
  core: t('Core lines'), profile: t('Profile'), preferences: t('Lines about you'), contract: t('Teaching contract'), related: t('Related pages'),
  mistakes: t('Open mistakes'), hub: t('Topic'), topic: t('Topic concepts'), claims: t('Lines about you'), found: t('Found'), recalled: t('Recalled'), read: t('Read'),
};
const PRIVATE = 'a private page';
const PROFILES = t('Connect, Agent profiles'); // where an app's rule is changed (the old words had an arrow)
const UNNAMED = '%unnamed'; // a Select item cannot hold "": an app that sends no name
const scopeName = (s: string) => (s === 'all' ? t('Everything except private') : s);

/* ---- kept state (INVENTORY R12 "Persistent state"): xrayOpen, xrayDry, xrayTrace, xrayCmp ---- */
const kept = createStore({ v: 0 });
const touch = () => kept.set({ v: kept.get().v + 1 });
const xrayOpen = new Set<string>();
const xrayDry = new Map<string, { prompt: string; r: Dry | null }>();
const xrayTrace = new Map<string, { text: string; r: Traced | null }>();
const xrayCmp = { prompt: '', a: null as string | null, b: null as string | null, r: null as Cmp | null };
const slot = <T,>(m: Map<string, T>, key: string, init: T): T => {
  if (!m.has(key)) m.set(key, init);
  return m.get(key)!;
};
// a Pin, Mute or Got it answers with the whole view; a newer GET (a reload) replaces it
let hadPins = false; // a list that was filled and is empty now says so quietly
const posted = createStore({ base: null as Data | null, view: null as Data | null });

type Ctx = { d: Data; now: (x: Item) => Item; act: (path: string, body: unknown, said: string) => Promise<unknown> };
const X = createContext<Ctx>(null!);
const ref = (x: Item) => (x.id ? { id: x.id } : { token: x.token });

/* ---- small pieces ---- */
function Tog({ x, which }: { x: Item; which: 'pin' | 'mute' }) {
  const { act } = useContext(X);
  const pin = which === 'pin';
  const on = !!(pin ? x.pinned : x.muted);
  const word = pin ? (on ? t('Unpin') : t('Pin')) : on ? t('Unmute') : t('Mute');
  const said = pin ? (on ? t('Unpinned.') : t('Pinned. Keepfold now serves it in every first call.')) : on ? t('Unmuted.') : t('Muted. Keepfold will not serve it again.');
  // the word flips (Pin, Unpin), so no aria-pressed: both would announce the state twice
  return (
    <Button variant="quiet" className="xtog" aria-label={t('{word}: {title}', { word, title: x.title })}
      onClick={() => act(pin ? '/api/xray/pin' : '/api/xray/mute', { ...ref(x), on: !on }, said)}>{word}</Button>
  );
}

const Title = ({ x, tag }: { x: Item; tag?: string }) => (
  <>
    {x.title === PRIVATE && !x.id ? <em className="soft">{x.title}</em> : x.title}
    {tag && <span className="xtag">{tag}</span>}
  </>
);

function ItemRow({ x, block, cut, tag }: { x: Item; block: string; cut?: boolean; tag?: string }) {
  const { now } = useContext(X);
  const y = now(x);
  return (
    <Row title={<Title x={y} tag={tag} />} value={BLOCK[block] || block} sub={cut ? t('cut for space') : y.where || undefined}
      actions={y.id && y.kind !== 'me' ? <><Tog x={y} which="pin" /><Tog x={y} which="mute" /></> : undefined} />
  );
}

const Blocks = ({ served, trimmed }: { served: Block[]; trimmed: Block[] }) => (
  <>
    {served.flatMap((b) => b.items.map((x, i) => <ItemRow key={`s${b.block}${i}`} x={x} block={b.block} />))}
    {trimmed.flatMap((b) => b.items.map((x, i) => <ItemRow key={`t${b.block}${i}`} x={x} block={b.block} cut />))}
  </>
);

/* a field and its button on one line (stacked under 600 px); the busy line sweeps under the field while
   the button is aria-busy (CSS :has) */
function useRun() {
  const box = useRef<HTMLDivElement>(null);
  const click = () => box.current?.querySelector<HTMLButtonElement>('.btn')?.click(); // the click marks the button busy
  return { box, click };
}
const enter = (go: () => void, ctrl = false) => (e: KeyboardEvent) => {
  if (e.key !== 'Enter' || e.nativeEvent.isComposing || (ctrl && !(e.ctrlKey || e.metaKey))) return;
  e.preventDefault();
  go();
};

/* ---- Reads: the scope chips ---- */
function Chip({ label, pressed, why, onClick }: { label: string; pressed: boolean; why?: string; onClick: () => unknown }) {
  // a save that is still running ignores a second click and shows aria-busy (the shared Button's rule; a chip is not a Button)
  const click = (e: MouseEvent<HTMLButtonElement>) => {
    const b = e.currentTarget;
    if (why || b.getAttribute('aria-busy') === 'true') return;
    const r = onClick() as Promise<unknown> | null;
    if (!r || typeof r.then !== 'function') return;
    b.setAttribute('aria-busy', 'true');
    const done = () => b.removeAttribute('aria-busy');
    r.then(done, done);
  };
  // the reason is the button's description too (aria-description), so it is read without a tooltip
  const btn = (
    <button type="button" className="chip" aria-pressed={pressed} aria-disabled={why ? true : undefined} aria-description={why}
      onClick={click}>{label}</button>
  );
  if (!why) return btn;
  return (
    <Tooltip.Root>
      <Tooltip.Trigger render={btn} />
      <Tooltip.Portal>
        <Tooltip.Positioner className="tip-pos" side="top" sideOffset={6}>
          <Tooltip.Popup className="tip">{why}</Tooltip.Popup>
        </Tooltip.Positioner>
      </Tooltip.Portal>
    </Tooltip.Root>
  );
}

function Scopes({ g }: { g: Client }) {
  const { d } = useContext(X);
  const all = g.scopes.includes('all');
  const named = !!g.name;
  const reads = (list: string[]) => (list.includes('all') ? t('everything except private') : d.all_scopes.filter((s) => list.includes(s)).join(', ') || t('nothing'));
  const set = (s: string) => {
    const data: Profiles = { profiles: d.profiles.profiles.map((p) => ({ ...p, scopes: [...p.scopes] })), unknown: [...d.profiles.unknown] };
    // the first rule with this match is the one the server matched; none: a new rule for this app at the
    // end, starting from a copy of "Any other app" (never widened from here)
    let p = g.rule == null ? undefined : data.profiles.find((x) => x.match === g.rule);
    if (!p) {
      if (data.profiles.length >= d.profiles_max) {
        toast.error(t('Keepfold keeps at most {max} rules. Remove one under {where}, then try again.', { max: String(d.profiles_max), where: PROFILES }));
        return null;
      }
      p = { match: g.name.slice(0, 60), scopes: [...data.unknown] };
      data.profiles.push(p);
    }
    const i = p.scopes.indexOf(s);
    if (i >= 0) p.scopes.splice(i, 1);
    else p.scopes.push(s);
    const mine = p;
    return post('/api/profiles', data).then((r) => r && loadSection('xray').then(() => toast.ok(t('Saved. {client} reads: {reads}.', { client: g.client, reads: reads(mine.scopes) }))));
  };
  const why = !named ? t('This app sends no name, so it gets what “Any other app” gets. Change that under {where}.', { where: PROFILES })
    : g.rule != null ? (g.shared.length ? t('Set by the rule for apps named “{rule}”, shared with {apps}.', { rule: g.rule, apps: g.shared.join(', ') }) : t('Set by the rule for apps named “{rule}”.', { rule: g.rule }))
      : t('No rule names this app, so it gets what “Any other app” gets. Changing a chip adds a rule for “{name}”.', { name: g.name });
  return (
    <div className="xfield">
      <div className="xchips" role="group" aria-label={t('What {client} reads', { client: g.client })}>
        <span className="lbl">{t('Reads:')}</span>
        {d.all_scopes.map((s) => {
          const locked = !named || (all && s !== 'all');
          return (
            <Chip key={s} label={scopeName(s)} pressed={all || g.scopes.includes(s)} onClick={() => set(s)}
              why={locked ? (!named ? t('Change “Any other app” under {where}', { where: PROFILES }) : t('Turn off Everything first')) : undefined} />
          );
        })}
      </div>
      <p className="help">{why}</p>
    </div>
  );
}

/* ---- dry run and trace ---- */
function Dryrun({ g, k }: { g: Client; k: number }) {
  useStore(kept);
  const key = `${g.name}|${g.client}`, id = `xray-dry-${k}`;
  const st = slot(xrayDry, key, { prompt: '', r: null });
  const { box, click } = useRun();
  const go = () => post<Dry>('/api/xray/dryrun', { client: g.name, prompt: st.prompt }).then((r) => { if (r) { st.r = r; touch(); } });
  const r = st.r;
  return (
    <>
      <div className="xfield" ref={box}>
        <label htmlFor={id}>{t('What would {client} get for this prompt?', { client: g.client })}</label>
        <div className="xline">
          <input id={id} className="xin" type="text" value={st.prompt} maxLength={2000} spellCheck={false} autoComplete="off"
            onChange={(e) => { st.prompt = e.target.value; touch(); }} onKeyDown={enter(() => st.prompt.trim() && click())} />
          <Button disabled={!st.prompt.trim()} onClick={go}>{t('Show')}</Button>
        </div>
      </div>
      {r && (
        <div className="xout inset unfold">
          <p className="pad soft" role="status">{t('Dry run: {n} characters. Nothing was sent or logged.', { n: String(r.chars) })}</p>
          <Blocks served={r.served} trimmed={r.trimmed} />
          {!r.served.length && !r.trimmed.length && <p className="pad soft">{t('Nothing would be served.')}</p>}
        </div>
      )}
    </>
  );
}

function Trace({ g, k }: { g: Client; k: number }) {
  const { now } = useContext(X);
  useStore(kept);
  const key = `${g.name}|${g.client}`, id = `xray-trace-${k}`;
  const st = slot(xrayTrace, key, { text: '', r: null });
  const { box, click } = useRun();
  const go = () => post<Traced>('/api/xray/trace', { client: g.name, text: st.text }).then((r) => { if (r) { st.r = r; touch(); } });
  const retire = (x: Hit) => post('/api/review/retire', { id: x.id!.slice(1) }).then((r) => {
    if (!r) return;
    st.r = { ...st.r!, hits: st.r!.hits.filter((y) => y.id !== x.id) };
    toast.ok(t('Retired. AI apps no longer get this line.'));
    touch();
    void loadSection('xray');
  });
  const r = st.r;
  return (
    <>
      <div className="xfield" ref={box}>
        <label htmlFor={id}>{t('Paste a reply from {client} that surprised you', { client: g.client })}</label>
        <div className="xline">
          <textarea id={id} className="xin" rows={4} maxLength={4000} spellCheck={false} value={st.text}
            onChange={(e) => { st.text = e.target.value; touch(); }} onKeyDown={enter(() => st.text.trim() && click(), true)} />
          <Button disabled={!st.text.trim()} onClick={go}>{t('Trace')}</Button>
        </div>
      </div>
      {r && (
        <div className="xout inset unfold">
          <p className="pad soft" role="status">{t('Matched against what Keepfold gave {client} in its last {calls}. The reply was not saved.', { client: g.client, calls: tn(r.calls, '{n} call', '{n} calls') })}</p>
          {r.hits.length
            ? r.hits.map((h, i) => {
              const x = now(h) as Hit;
              return (
                <Row key={`${h.id ?? h.token ?? 'p'}${i}`} title={<Title x={x} />}
                  sub={<><span className="block">{t('served by {tool}, {when}', { tool: h.tool, when: h.ts ? daysAgo(h.ts, true) : '' })}</span>{h.words && h.words.length > 0 && <span className="block">{t('Shared words: {words}', { words: h.words.join(', ') })}</span>}</>}
                  actions={<>{h.id && h.kind !== 'me' && <Tog x={x} which="mute" />}{h.id && h.kind === 'claim' && <Button variant="quiet" aria-label={t('Retire: {title}', { title: h.title })} onClick={() => retire(h)}>{t('Retire')}</Button>}</>} />
              );
            })
            : <p className="pad soft">{t("None of what Keepfold gave {client} recently matches this reply. The reply may come from the app's own memory or the model itself.", { client: g.client })}</p>}
        </div>
      )}
    </>
  );
}

/* ---- a call: a folding row, open state kept in xrayOpen ---- */
function CallRow({ c, client }: { c: Call; client: string }) {
  useStore(kept);
  const key = `${client}|${c.ts}|${c.tool}`;
  const n = (bs: Block[]) => bs.reduce((s, b) => s + b.items.length, 0);
  const when = c.ts ? daysAgo(c.ts, true) : '';
  return (
    <Collapsible.Root className="xcall" open={xrayOpen.has(key)} onOpenChange={(o) => { if (o) xrayOpen.add(key); else xrayOpen.delete(key); touch(); }}>
      <Collapsible.Trigger className="xcall-trigger">
        <ChevronRight className="xcall-chev" size={16} strokeWidth={1.75} aria-hidden="true" />
        <span className="xcall-tool">{c.tool}<span className="visually-hidden">, </span></span>
        <span className="xcall-rest">
          {when && <span>{when}<span className="visually-hidden">, </span></span>}
          <span>{t('{n} characters', { n: String(c.chars) })}<span className="visually-hidden">, </span></span>
          <span>{c.trimmed.length ? t('{n} served, {cut} cut for space', { n: String(n(c.served)), cut: String(n(c.trimmed)) }) : t('{n} served', { n: String(n(c.served)) })}</span>
        </span>
      </Collapsible.Trigger>
      <Collapsible.Panel>
        <Blocks served={c.served} trimmed={c.trimmed} />
        {!c.served.length && !c.trimmed.length && <p className="pad soft">{t('Nothing was served.')}</p>}
      </Collapsible.Panel>
    </Collapsible.Root>
  );
}

function Wide({ g }: { g: Client }) {
  const { act } = useContext(X);
  const w = g.wide;
  if (!w) return null;
  const s = daysAgo(w.end);
  const when = /^\d{4}-/.test(s) ? t('on {date}', { date: s }) : s;
  return (
    <Row title={<State s="warn" word={t("{client} read {n} pages in 15 minutes {when}. Chats rarely need that many. If you didn't ask for it, narrow what it reads below, or remove the app under Connect.", { client: g.client, n: String(w.n), when })} />}
      actions={<Button aria-label={t('Got it: {client} read {n} pages', { client: g.client, n: String(w.n) })}
        onClick={() => act('/api/xray/ack', { client: g.name, end: w.end }, t('Hidden until it reads that widely again.'))}>{t('Got it')}</Button>} />
  );
}

function App({ g, k }: { g: Client; k: number }) {
  return (
    <Card id={`xray-app-${k}`} title={g.client} note={tn(g.total, '{n} call', '{n} calls')}>
      <Wide g={g} />
      <Scopes g={g} />
      {g.often.length > 0 && (
        <>
          <p className="xhead">{t('Served most often')}</p>
          {g.often.map((x, i) => (
            <Row key={`${x.id ?? x.token}${i}`} title={<Title x={x} />} value={tn(x.count ?? 0, 'served {n} time', 'served {n} times')} sub={x.where || undefined}
              actions={x.id && x.kind !== 'me' ? <><Tog x={x} which="pin" /><Tog x={x} which="mute" /></> : undefined} />
          ))}
        </>
      )}
      <Dryrun g={g} k={k} />
      <Trace g={g} k={k} />
      {g.calls.map((c, i) => <CallRow key={`${c.ts}|${c.tool}|${i}`} c={c} client={g.client} />)}
    </Card>
  );
}

/* ---- Compare two apps ---- */
function Pick({ id, label, value, apps, onChange }: { id: string; label: string; value: string; apps: Client[]; onChange: (name: string) => void }) {
  const to = (n: string) => n || UNNAMED;
  return (
    <div className="xpick">
      <span className="lbl">{label}</span>
      <Select.Root value={to(value)} items={apps.map((g) => ({ value: to(g.name), label: g.client }))} onValueChange={(v) => onChange(v === UNNAMED ? '' : (v as string))}>
        <Select.Trigger id={id} className="select" aria-label={label}>
          <Select.Value />
          <Select.Icon><ChevronDown size={16} strokeWidth={1.75} aria-hidden="true" /></Select.Icon>
        </Select.Trigger>
        <Select.Portal>
          <Select.Positioner className="select-pos" sideOffset={4} alignItemWithTrigger={false}>
            <Select.Popup className="select-popup">
              <Select.List>
                {apps.map((g) => (
                  <Select.Item key={to(g.name)} value={to(g.name)} className="select-item">
                    <Select.ItemIndicator className="select-check"><Check size={14} strokeWidth={2} aria-hidden="true" /></Select.ItemIndicator>
                    <Select.ItemText>{g.client}</Select.ItemText>
                  </Select.Item>
                ))}
              </Select.List>
            </Select.Popup>
          </Select.Positioner>
        </Select.Portal>
      </Select.Root>
    </div>
  );
}

function Column({ s, name, other }: { s: Side; name: string; other: Side }) {
  const theirs = new Set(other.served.flatMap((b) => b.items.map((x) => x.id || x.token)));
  const none = !s.served.length && !s.trimmed.length && !s.withheld.length;
  return (
    <div className="xcol">
      <h3>{name}</h3>
      <p className="help">{t('{n} characters', { n: String(s.chars) })}</p>
      {s.served.flatMap((b) => b.items.map((x, i) => <ItemRow key={`s${b.block}${i}`} x={x} block={b.block} tag={theirs.has(x.id || x.token) ? undefined : t('only {name}', { name })} />))}
      {s.trimmed.flatMap((b) => b.items.map((x, i) => <ItemRow key={`t${b.block}${i}`} x={x} block={b.block} cut />))}
      {s.withheld.map((w) => <Row key={w} title={<State s="off" word={t('Not given: {scope}', { scope: scopeName(w) })} />} />)}
      {none && <p className="pad soft">{t('Nothing would be served.')}</p>}
    </div>
  );
}

function Compare({ apps }: { apps: Client[] }) {
  useStore(kept);
  const { box, click } = useRun();
  const has = (n: string | null) => apps.some((g) => g.name === n);
  if (!has(xrayCmp.a) || !has(xrayCmp.b)) {
    xrayCmp.a = apps[0].name;
    xrayCmp.b = apps[1].name;
  }
  const a = xrayCmp.a!, b = xrayCmp.b!;
  const go = () => post<{ a: Side; b: Side }>('/api/xray/compare', { prompt: xrayCmp.prompt, a, b }).then((r) => {
    if (!r) return;
    const name = (n: string) => apps.find((g) => g.name === n)!.client;
    xrayCmp.r = { ...r, an: name(a), bn: name(b) };
    touch();
  });
  const ok = !!xrayCmp.prompt.trim() && a !== b;
  const r = xrayCmp.r;
  return (
    <Card id="xray-compare" title={t('Compare two apps')}>
      <div className="xfield" ref={box}>
        <label htmlFor="xray-cmp-prompt">{t('Prompt')}</label>
        <input id="xray-cmp-prompt" className="xin" type="text" value={xrayCmp.prompt} maxLength={2000} spellCheck={false} autoComplete="off"
          onChange={(e) => { xrayCmp.prompt = e.target.value; touch(); }} onKeyDown={enter(() => ok && click())} />
        <div className="xline xpicks">
          <Pick id="xray-cmp-a" label={t('First app')} value={a} apps={apps} onChange={(n) => { xrayCmp.a = n; touch(); }} />
          <Pick id="xray-cmp-b" label={t('Second app')} value={b} apps={apps} onChange={(n) => { xrayCmp.b = n; touch(); }} />
          <Button disabled={!ok} onClick={go}>{t('Show')}</Button>
        </div>
      </div>
      {r && (
        <div className="xcols unfold">
          <Column s={r.a} name={r.an} other={r.b} />
          <Column s={r.b} name={r.bn} other={r.a} />
        </div>
      )}
      <p className="pad soft">{t('Dry run: nothing was sent or logged.')}</p>
    </Card>
  );
}

/* ---- Test recall (parity #6): a question, the notes it would find ranked with a score and the reason, in the profile of one AI app,
   with a switch to see what the app gets without memory. POST /api/xray/recall is read-only: no eval row, no log, nothing saved. ---- */
type RHit = { id?: string; kind?: string; title: string; score: number; why: string };
type RRes = { hits: RHit[]; ms: number; keyword_only: boolean };
const xrayRecall = { q: '', app: null as string | null, mode: 'with' as 'with' | 'without', r: null as (RRes & { asked: string; who: string }) | null, cleared: false };
const xrayTab = { v: 'apps' };

function Recall({ apps }: { apps: Client[] }) {
  useStore(kept);
  const { box, click } = useRun();
  const st = xrayRecall;
  const list = apps.length ? apps : [{ name: '', client: t('Any other app') } as Client]; // an app that sends no name gets what “Any other app” gets
  if (st.app == null || !list.some((g) => g.name === st.app)) st.app = list[0].name;
  const who = list.find((g) => g.name === st.app)!.client;
  const go = () => post<RRes>('/api/xray/recall', { client: st.app, query: st.q }).then((r) => {
    if (!r) return;
    st.r = { ...r, asked: st.q.trim(), who };
    st.cleared = false;
    touch();
  });
  const r = st.r;
  return (
    <Card id="xray-recall" title={t('Test recall')} note={r ? tn(r.hits.length, '{n} result', '{n} results') : undefined}>
      <div className="r3-recall-form" ref={box}>
        <div>
          <label htmlFor="xray-recall-q">{t('Question')}</label>
          <div className="xline">
            <input id="xray-recall-q" className="xin" type="text" value={st.q} maxLength={500} spellCheck={false} autoComplete="off" placeholder={t('What did I decide about the exam date?')}
              onChange={(e) => { st.q = e.target.value; touch(); }} onKeyDown={enter(() => st.q.trim() && click())} />
            <Button variant="primary" disabled={!st.q.trim()} onClick={go}>{t('Test recall')}</Button>
          </div>
        </div>
        <div className="r3-recall-opts">
          <Pick id="xray-recall-app" label={t('As this app')} value={st.app ?? ''} apps={list} onChange={(n) => { st.app = n; touch(); }} />
          <Chips kind="one" label={t('Memory')} value={st.mode} onChange={(v) => { st.mode = v as 'with' | 'without'; touch(); }}
            options={[{ value: 'with', label: t('With memory') }, { value: 'without', label: t('Without memory') }]} />
        </div>
      </div>
      {!r && (st.cleared
        ? <Empty kind="cleared">{t('Cleared. Type another question to test again.')}</Empty>
        : <Empty kind="first">{tr('Type a question above and Keepfold shows the notes {who} would get for it, ranked, with a score and the reason for each.', { who })}</Empty>)}
      {r && (
        <>
          <div className="r3-recall-head" role="status">
            <span>{t('{results} for “{asked}” as {who}, in {ms} ms', { results: tn(r.hits.length, '{n} result', '{n} results'), asked: r.asked, who: r.who, ms: String(r.ms) })}</span>
            <Button variant="quiet" onClick={() => { st.r = null; st.cleared = true; touch(); }}>{t('Clear')}</Button>
          </div>
          {st.mode === 'without' && (
            <p className="r3-without">{t('Without memory, {who} answers from the model alone: nothing from your notes goes with the question. Switch to With memory to see the {notes} it would get.', { who: r.who, notes: tn(r.hits.length, '{n} note', '{n} notes') })}</p>
          )}
          {st.mode === 'with' && r.keyword_only && (
            <Empty kind="none" action={<Button variant="quiet" onClick={() => show('setup', true)}>{t('Open Setup')}</Button>}>{t('Ranked by keywords only: the search model is not on this computer. Download it in Setup.')}</Empty>
          )}
          {st.mode === 'with' && !r.hits.length && (
            <Empty kind="none">{t('Nothing in your notes matched “{asked}” for {who}. Try other words, or pick another app above.', { asked: r.asked, who: r.who })}</Empty>
          )}
          {st.mode === 'with' && r.hits.length > 0 && (
            <ol className="r3-hits">
              {r.hits.map((h, i) => (
                <li key={`${h.id ?? 'p'}${i}`}>
                  <span className="r3-hit-t"><Title x={{ ...h, kind: h.kind ?? 'page' }} /></span>
                  <span className="r3-hit-score">{h.score.toFixed(3)}</span>
                  <span className="r3-hit-why">{h.why}</span>
                </li>
              ))}
            </ol>
          )}
        </>
      )}
    </Card>
  );
}

/* ---- the screen ---- */
function Xray({ d: got }: { d: Data }) {
  useStore(kept);
  const p = useStore(posted);
  const d = p.view && p.base === got ? p.view : got;
  const pins = new Set(d.pinned.map((x) => x.id || x.token));
  const mutes = new Set(d.muted.map((x) => x.id || x.token));
  const ctx: Ctx = {
    d,
    now: (x) => ({ ...x, pinned: pins.has(x.id || x.token), muted: mutes.has(x.id || x.token) }),
    act: async (path, body, said) => {
      const r = await post<Data>(path, body);
      if (r) { posted.set({ base: got, view: r }); toast.ok(said); }
      return r;
    },
  };
  const flags = (xs: Item[], which: 'pin' | 'mute') => xs.map((x, i) => (
    <Row key={`${which}${x.id ?? x.token}${i}`} title={<Title x={x} />} value={x.kind === 'claim' ? t('Line about you') : t('Page')} sub={x.where || undefined} actions={<Tog x={x} which={which} />} />
  ));
  const none = !d.pinned.length && !d.muted.length;
  if (!none) hadPins = true;
  return (
    <X.Provider value={ctx}>
      <Tabs.Root value={xrayTab.v} onValueChange={(v) => { xrayTab.v = String(v); touch(); }}>
        <Tabs.List className="r3-tabs" aria-label={t('What to look at')}>
          <Tabs.Tab value="apps" className="r3-tab">{t('AI apps')}</Tabs.Tab>
          <Tabs.Tab value="recall" className="r3-tab">{t('Test recall')}</Tabs.Tab>
        </Tabs.List>
        <Tabs.Panel value="apps">
          <Card id="xray-pinned" title={t('Pinned and muted')} note={String(d.pinned.length + d.muted.length)}>
            {none
              ? <Empty kind={hadPins ? 'cleared' : 'first'}>{hadPins ? t('Nothing pinned or muted now.') : t('Nothing pinned or muted. Pin or mute a page or line from a call below.')}</Empty>
              : <>{flags(d.pinned, 'pin')}{flags(d.muted, 'mute')}</>}
          </Card>
          {d.clients.length >= 2 && <Compare apps={d.clients} />}
          {d.clients.length
            ? d.clients.map((g, k) => <App key={`${g.name}|${g.client}`} g={g} k={k} />)
            : (
              <Card id="xray-none" title={t('No calls yet')}>
                <Empty kind="first" action={<Button onClick={() => show('connect', true)}>{t('Connect an AI app')}</Button>}>{t('When an AI app asks Keepfold about you, each call shows here. Connect one to see the first.')}</Empty>
              </Card>
            )}
        </Tabs.Panel>
        <Tabs.Panel value="recall"><Recall apps={d.clients} /></Tabs.Panel>
      </Tabs.Root>
    </X.Provider>
  );
}

export const xrayScreen = (d: Data): ReactNode => <Xray d={d} />;
