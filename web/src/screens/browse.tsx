import { useEffect, useRef, useState, type ReactNode } from 'react';
import { Input, Seg, State, Row as SettingsRow, Textarea } from '../kit';
import { Button, Pre, Alert, Panel, Pick, Details } from '../settings/ui';
import HistoryRows, { importTicked, type History } from '../HistoryRows';
import { api, reopen } from '../api';
import { job, post } from '../actions';
import { SavedMark, announceLater, confirmDialog, toast, useSaved } from '../feedback';
import { LastAction } from '../lastaction';
import { t, tn } from '../i18n';
import { loadSection } from '../lifecycle';
import { daysAgo } from '../ago';
import { jobs } from '../job';
import { useStore } from '../store';
import { IMPORTS, lastImport, lifeOf } from '../setup/life';
import '../browse.css';

/* R8 Browsing (INVENTORY R8, S-5). PRIVACY: this page shows counts and states, never a page title, an address or a search. The one
   exception is the chat titles under "Chats kept private", and only while that board is unlocked. So every field below is read by
   name from the answer (never spread), and nothing here is written to a toast, a live region or the console except fixed words and
   numbers. The three domain lists are the user's own settings, not browsing records. */
type Settings = {
  available?: boolean; visible_to_claude?: boolean; private_mcp?: boolean; categories?: string[]; audience?: Record<string, string>;
  deny?: string[]; allow?: string[]; private?: string[]; auto_import_hours?: number;
};
type Cloud = {
  cloud_processing?: boolean; provider?: string | null; model?: string | null; base_url?: string | null; api_key_env?: string | null;
  key_set?: boolean; presets: string[]; runs: { ts?: string; provider?: string; model?: string; items?: number; chars?: number; skipped?: number }[];
};
type Login = { supported?: boolean; exists?: boolean; command?: string };
type Data = { available?: boolean; settings?: Settings; last_processed?: string | null; login: Login; history?: History; cloud?: Cloud };

const CATEGORY_NAMES: Record<string, string> = { adult: t('Adult'), health: t('Health'), money: t('Money and banking'), betting: t('Betting'), dating: t('Dating'), sexuality: t('Sexuality'), drugs: t('Drugs'), selfharm: t('Self-harm') };
const AUDIENCE = [{ value: 'skip', label: t("Don't save") }, { value: 'local', label: t('Local AI only') }, { value: 'cloud', label: t('Cloud AI apps can read') }];
const PROVIDERS: Record<string, string> = { openai: 'OpenAI', openrouter: 'OpenRouter', gemini: 'Google Gemini', anthropic: 'Anthropic', custom: t('Custom (OpenAI-compatible)') };
const LOGIN_HINT = t('New history comes in only while Keepfold runs. Start the receiver at login to keep it going in the background.');
const reload = () => loadSection('browse');

type ListKey = 'deny' | 'allow' | 'private';
type Priv = { vis: boolean; local: boolean; aud: Record<string, string>; lists: Record<ListKey, string> };

/** The line numbers (from 1) of a domain list that are not a domain: the server's own rule (letters, digits, dots and hyphens, 253 at most, a leading dot ignored). */
function badLines(text: string): number[] {
  return text.split('\n').flatMap((raw, i) => {
    const d = raw.trim().toLowerCase().replace(/^\.+/, '');
    return d && !(d.length <= 253 && /^[\p{L}\p{N}.-]+$/u.test(d)) ? [i + 1] : [];
  });
}

// the audience pick of one category: it applies at once and shows the Saved mark beside it
function Audience({ id, name, value, change }: { id: string; name: string; value: string; change: (v: string) => Promise<boolean> }) {
  const [on, mark] = useSaved();
  const box = useRef<HTMLSpanElement>(null);
  return (
    <>
      <Pick id={id} name={name} value={value} onChange={async (v) => { if (await change(v)) mark(box.current); }} groups={[{ items: AUDIENCE }]} />
      <span ref={box}><SavedMark on={on} /></span>
    </>
  );
}

const HELP = 'b-domains-help', ERR = 'b-domains-err'; // the ids a list's box is described by
const LISTS: { id: ListKey; label: string; help: string }[] = [
  { id: 'deny', label: t('Never record'), help: t('These sites are dropped before anything is stored.') },
  { id: 'allow', label: t('Only record'), help: t('When not empty, every other site is dropped.') },
  { id: 'private', label: t('Private only'), help: t('Kept, but only on your private pages.') },
];

/* The three domain lists: one Seg over one box. A list saves when its box loses focus with a change in it and every line is a domain (a box
   still being typed in posts nothing); a bad line is named under the box and holds the Seg, so a list never stays half-fixed out of sight. */
function DomainLists({ lists, set, save }: { lists: Record<ListKey, string>; set: (k: ListKey, v: string) => void; save: (k: ListKey) => Promise<boolean> }) {
  const [which, setWhich] = useState<ListKey>('deny');
  const [shown, setShown] = useState(false); // the error shows after the first blur, then follows what is typed
  const [on, mark] = useSaved();
  const box = useRef<HTMLDivElement>(null);
  const area = useRef<HTMLTextAreaElement>(null);
  const cur = LISTS.find((l) => l.id === which)!;
  const bad = badLines(lists[which]);
  const err = shown && bad.length > 0;
  const lines = bad.map(String).join(', ');
  return (
    <Panel title={t('Domain lists')} id="b-lists">
      <div className="bro-lists">
        <Seg label={t('Domain lists')} value={which} items={LISTS.map((l) => ({ id: l.id, label: l.label }))}
          onChange={(v) => { if (bad.length) { setShown(true); area.current?.focus(); return; } setShown(false); setWhich(v as ListKey); }} />
        <div className="bro-field" ref={box}>
          <label htmlFor="b-domains">{cur.help}</label>
          <Textarea ref={area} id="b-domains" className="bro-area" rows={4} spellCheck={false} placeholder="example.com" aria-invalid={err ? true : undefined}
            aria-describedby={err ? `${HELP} ${ERR}` : HELP} value={lists[which]}
            onChange={(e) => set(which, e.target.value)}
            onBlur={async () => { setShown(true); if (!badLines(lists[which]).length && await save(which)) mark(box.current); }} />
          <SavedMark on={on} />
          <p className="bro-help" id={HELP}>{t('One domain per line, like example.com; a domain covers its subdomains.')}</p>
          {err && <p className="bro-err" id={ERR} role="alert"><Alert />{tn(bad.length, 'Line {lines} is not a domain. Use a name like example.com.', 'Lines {lines} are not domains. Use names like example.com.', { lines })}</p>}
        </div>
      </div>
    </Panel>
  );
}

/** Post the whole privacy form (the server holds it all at once, so every post carries every field). */
const saveSettings = (cats: string[], n: Priv) => post('/api/browse/settings', {
  visible_to_claude: n.vis, private_mcp: n.local, audience: Object.fromEntries(cats.map((c) => [c, n.aud[c]])),
  deny: n.lists.deny, allow: n.lists.allow, private: n.lists.private,
});

/** A change that lets cloud AI apps read more of the browsing waits for a yes (instant apply with Undo would already have shared it); narrowing applies at once. */
function widen(go: () => Promise<boolean>) {
  confirmDialog({
    title: t('Let cloud AI apps read your browsing?'), ok: t('Let them read'), cancelFirst: true,
    body: <p>{t("Cloud AI apps such as Claude, Gemini and ChatGPT will read the sites you visit, their page titles and your searches through Keepfold, except the categories set to Local AI only or Don't save.")}</p>,
    run: () => { void go(); },
  });
  return false;
}

/** The three plain-words notes under the privacy switches. */
function howDetails() {
  return (
    <Details id="b-how">
      <p>{t("Off (the default): browsing goes only to private pages that Obsidian and local models read; no cloud AI app (Claude, Gemini, ChatGPT, Cursor…) sees it. On: Keepfold also writes pages that cloud AI apps read through Keepfold: your topics and time, interest lines in your journal, and the sites you visit with their page titles, the searches that led to them and the searches made on them. That covers all your browsing except the categories below set to Local AI only (or Don't save), which never reach a cloud AI app.")}</p>
      <p>{t("Don't save: dropped before anything is stored. Local AI only: kept on your private pages; only models on this computer read them. Cloud AI apps can read: treated like the rest of your browsing, so cloud AI apps read its sites, page titles and searches while the switch above is on.")}</p>
      <p>{t('Off (the default). On: Connect AI apps offers LM Studio a private search over all your browsing, private pages included. It runs only with a model on this computer; no other app is ever given it.')}</p>
    </Details>
  );
}

/* Privacy: the two switches and the category picks apply the moment they change (with Undo in the toast); the three domain lists apply when
   their field loses focus. Every post carries the whole form, and the posts go one after another, each built from what the one before left
   on the server, so a list saved a moment ago is never written back old by the switch that follows it. */
function Privacy({ s }: { s: Settings }) {
  const cats = s.categories ?? [];
  const start: Priv = {
    vis: s.visible_to_claude === true, local: s.private_mcp === true,
    aud: Object.fromEntries(cats.map((c) => [c, (s.audience ?? {})[c] || 'local'])),
    lists: { deny: (s.deny ?? []).join('\n'), allow: (s.allow ?? []).join('\n'), private: (s.private ?? []).join('\n') },
  };
  const [vis, setVis] = useState(start.vis);
  const [local, setLocal] = useState(start.local);
  const [aud, setAud] = useState(start.aud);
  const [lists, setLists] = useState(start.lists);
  const kept = useRef<Priv>(start); // what the server holds now
  const line = useRef<Promise<unknown>>(Promise.resolve());
  // one change, posted after the ones before it; `edit` says what changes in what the server holds, and false comes back when it is refused
  const put = (edit: (cur: Priv) => Priv): Promise<boolean> => {
    const run = line.current.then(async () => {
      const n = edit(kept.current);
      const r = await saveSettings(cats, n);
      if (!r) return false;
      kept.current = n;
      void reload();
      return true;
    });
    line.current = run;
    return run;
  };
  // a switch or pick: apply it, then offer Undo, which puts back that one value
  const apply = async (edit: (cur: Priv) => Priv, undo: () => void, back: (cur: Priv) => Priv) => {
    if (!(await put(edit))) return false;
    toast(t('Saved.'), { kind: 'ok', action: [t('Undo'), () => { undo(); void put(back); }] });
    return true;
  };
  return (
    <>
      <Panel title={t('Privacy')} id="b-privacy">
        <SettingsRow id="b-vis" label={t('Cloud AI apps can read')}
          detail={t('Lets cloud AI apps such as Claude and ChatGPT read your browsing through Keepfold.')}
          check={{ switch: true, checked: vis, onChange: async (v) => {
            const was = vis;
            const go = async () => {
              if (!(await apply((c) => ({ ...c, vis: v }), () => setVis(was), (c) => ({ ...c, vis: was })))) return false;
              setVis(v);
              return true;
            };
            return v && !was ? widen(go) : go();
          } }} />
        <SettingsRow label={t('Sensitive categories')} detail={t('Choose what happens to each kind of site.')} />
        {cats.map((c) => (
          <SettingsRow key={c} label={CATEGORY_NAMES[c] || c}
            actions={<Audience id={`b-aud-${c}`} name={CATEGORY_NAMES[c] || c} value={aud[c]} change={async (v) => {
              const was = aud[c];
              const go = async () => {
                setAud((a) => ({ ...a, [c]: v }));
                const set = (to: string) => (k: Priv) => ({ ...k, aud: { ...k.aud, [c]: to } });
                if (await apply(set(v), () => setAud((a) => ({ ...a, [c]: was })), set(was))) return true;
                setAud((a) => ({ ...a, [c]: was }));
                return false;
              };
              return v === 'cloud' && vis ? widen(go) : go();
            }} />} />
        ))}
        <SettingsRow id="b-local" label={t('Local AI access (LM Studio only)')}
          detail={t('Lets LM Studio search all your browsing, private pages included.')}
          check={{ switch: true, checked: local, onChange: async (v) => {
            const was = local;
            if (!(await apply((c) => ({ ...c, local: v }), () => setLocal(was), (c) => ({ ...c, local: was })))) return false;
            setLocal(v);
            return true;
          } }} />
        {howDetails()}
      </Panel>
      <DomainLists lists={lists} set={(k, v) => setLists((o) => ({ ...o, [k]: v }))}
        save={async (k) => (lists[k] === kept.current.lists[k] ? false : put((c) => ({ ...c, lists: { ...c.lists, [k]: lists[k] } })))} />
    </>
  );
}

/* A table that stacks under 720 px: each row becomes its first cell as a line and the rest as a sub line. The roles are written out
   because a table drawn as blocks loses its own in some browsers. */
type Col = { key: string; label: string; num?: boolean };
function Table({ cols, rows, labelled, titleCell }: { cols: Col[]; rows: Record<string, string | number>[]; labelled?: boolean; titleCell?: (i: number) => { ref: (e: HTMLTableCellElement | null) => void } }) {
  return (
    <div className={'bro-tw' + (labelled ? ' bro-lab' : '')}>
      <table className="bro-table" role="table">
        <thead role="rowgroup">
          <tr role="row">{cols.map((c) => <th key={c.key} scope="col" role="columnheader" className={c.num ? 'n' : undefined}>{c.label}</th>)}</tr>
        </thead>
        <tbody role="rowgroup">
          {rows.map((r, i) => (
            <tr key={i} role="row">
              {cols.map((c, j) => (
                <td key={c.key} role="cell" className={c.num ? 'n' : undefined} data-label={c.label}
                  {...(j === 0 && titleCell ? { tabIndex: -1, ...titleCell(i) } : {})}>{r[c.key]}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

type Chat = { title: string; app: string; date: string; category: string };
type Page = { total?: number; offset?: number; locked?: boolean; by_category?: Record<string, number>; rows?: Chat[] };
type KeptState = { phase: 'loading' | 'ready' | 'error'; error: string; total: number; locked: boolean; cats: Record<string, number>; rows: Chat[] };

// imported AI chats the import made private for a sensitive category: titles, never chat text, and only while Private is open
function Kept({ refresh }: { refresh: unknown }) {
  const [k, setK] = useState<KeptState>({ phase: 'loading', error: '', total: 0, locked: false, cats: {}, rows: [] });
  const seq = useRef(0);
  const had = useRef<Chat[]>([]); // the rows drawn so far (a later page adds to them)
  const cells = useRef<(HTMLTableCellElement | null)[]>([]);
  const focusAt = useRef<number | null>(null);
  const page = async (at: number) => {
    const n = ++seq.current;
    try {
      const r = await api<Page>('/api/browse/private-chats?offset=' + at);
      if (n !== seq.current) return;
      const locked = r.locked === true;
      // a locked answer carries no rows; if a server sent some they are dropped here, not drawn
      const got = locked ? [] : (r.rows ?? []).map((c) => ({ title: String(c.title), app: String(c.app), date: String(c.date), category: String(c.category) }));
      const rows = locked ? [] : at ? [...had.current, ...got] : got;
      if (at && !locked) {
        focusAt.current = had.current.length;
        announceLater(t('{shown} of {total} chats shown.', { shown: String(rows.length), total: String(r.total ?? 0) }));
      }
      had.current = rows;
      setK({ phase: 'ready', error: '', total: r.total ?? 0, locked, cats: r.by_category ?? {}, rows });
    } catch (e) {
      if (n === seq.current) setK((o) => ({ ...o, phase: 'error', error: (e as Error).message }));
    }
  };
  useEffect(() => { void page(0); }, [refresh]);
  useEffect(() => {
    if (focusAt.current !== null) cells.current[focusAt.current]?.focus();
    focusAt.current = null;
  }, [k.rows]);
  const unlock = async () => {
    const u = await post<{ unlocked?: boolean; message?: string }>('/api/home/unlock', {});
    if (!u) return;
    if (u.unlocked) await page(0);
    else toast(u.message || t('Private items stay hidden.'), { long: true });
  };
  let body: ReactNode;
  if (k.phase === 'loading') body = <p className="pad soft">{t('Loading…')}</p>;
  else if (k.phase === 'error') body = <p className="pad">{k.error}</p>;
  else if (!k.total) body = <p className="pad soft">{t('No imported chat was made private.')}</p>;
  else if (k.locked) {
    const cats = Object.entries(k.cats);
    body = (
      <SettingsRow
        label={<>{tn(k.total, '{n} chat kept private', '{n} chats kept private')}{cats.length > 0 && <> {'('}{cats.map(([c, n], i) => <span key={c}>{i > 0 && ', '}{CATEGORY_NAMES[c] || c} <span className="num">{n}</span></span>)}{')'}</>}{'.'}</>}
        detail={t('Unlock Private to see their titles.')}
        actions={<Button onClick={unlock}>{t('Unlock Private')}</Button>} />
    );
  } else {
    body = (
      <>
        <Table cols={[{ key: 'title', label: t('Chat') }, { key: 'app', label: t('App') }, { key: 'date', label: t('Date') }, { key: 'cat', label: t('Category') }]}
          rows={k.rows.map((c) => ({ title: c.title, app: c.app, date: c.date, cat: CATEGORY_NAMES[c.category] || c.category }))}
          titleCell={(i) => ({ ref: (e) => { cells.current[i] = e; } })} />
        {k.rows.length < k.total && (
          <div className="pad"><Button aria-label={t('Show more: Chats kept private')} onClick={() => page(k.rows.length)}>{t('Show more')}</Button></div>
        )}
      </>
    );
  }
  return (
    <Panel title={t('Chats kept private')} id="b-chats" note={t('newest first')}>
      <p className="pad soft">{t('Imported AI chats that Keepfold saved as private pages because they fall in a sensitive category set to Local AI only. Only models on this computer read them.')}</p>
      {body}
    </Panel>
  );
}

// the steps for the computer this runs on; an unknown one gets all three
function osSteps(name: string): { os: string; how: string; text: string }[] {
  const ua = navigator.userAgent;
  const all = [
    { os: 'win', how: t('Windows: in PowerShell run this, then open a new terminal.'), text: `setx ${name} "your-key"` },
    { os: 'mac', how: t('macOS: add this line to ~/.zshrc, then open a new terminal.'), text: `export ${name}="your-key"` },
    { os: 'linux', how: t('Linux: add this line to ~/.profile, then log out and in.'), text: `export ${name}="your-key"` },
  ];
  const mine = /Windows/i.test(ua) ? 'win' : /Mac/i.test(ua) ? 'mac' : /Linux|X11/i.test(ua) ? 'linux' : '';
  return mine ? all.filter((x) => x.os === mine) : all;
}

type CloudForm = { on: boolean; prov: string; model: string; base: string; env: string };
const formOf = (c: Cloud): CloudForm => ({ on: c.cloud_processing === true, prov: c.provider || '', model: c.model || '', base: c.base_url || '', env: c.api_key_env || '' });

// a text field of the cloud form: it saves when it loses focus with a change in it, and the Saved mark shows beside it
function CloudText({ id, value, set, commit, ph }: { id: string; value: string; set: (v: string) => void; commit: () => Promise<boolean>; ph: string }) {
  const [on, mark] = useSaved();
  const box = useRef<HTMLSpanElement>(null);
  return (
    <>
      <Input id={id} className="st-in bro-32" type="text" value={value} placeholder={ph} spellCheck={false} autoComplete="off"
        onChange={(e) => set(e.target.value)} onBlur={async () => { if (await commit()) mark(box.current); }} />
      <span ref={box}><SavedMark on={on} /></span>
    </>
  );
}

/* The cloud model applies like the rest of the page: the switch and the provider pick at once (the switch with Undo, and a yes first when it turns
   on), a text field when it loses focus. Every post carries the whole form, built from what the server holds, so one field never writes another back old. */
function CloudModel({ c }: { c: Cloud }) {
  const [f, setF] = useState(() => formOf(c));
  const kept = useRef(f); // what the server holds now
  const line = useRef<Promise<unknown>>(Promise.resolve());
  const [provMark, markProv] = useSaved();
  const provBox = useRef<HTMLSpanElement>(null);
  const send = (edit: (k: CloudForm) => CloudForm): Promise<boolean> => {
    const run = line.current.then(async () => {
      const n = edit(kept.current);
      const r = await post('/api/browse/cloud', { cloud_processing: n.on, provider: n.prov, model: n.model.trim(), base_url: n.prov === 'custom' ? n.base.trim() : '', api_key_env: n.env.trim() });
      if (!r) return false;
      kept.current = n;
      void reload();
      return true;
    });
    line.current = run;
    return run;
  };
  const flip = async (v: boolean) => {
    const was = f.on;
    const go = async () => {
      if (!(await send((k) => ({ ...k, on: v })))) return false;
      setF((x) => ({ ...x, on: v }));
      toast(t('Saved.'), { kind: 'ok', action: [t('Undo'), () => { setF((x) => ({ ...x, on: was })); void send((k) => ({ ...k, on: was })); }] });
      return true;
    };
    if (!v || was) return go();
    confirmDialog({
      title: t('Send browsing pages to a cloud model?'), ok: t('Send to the cloud model'), cancelFirst: true,
      body: <p>{t('Pages of the categories set to Cloud AI apps can read go to the model you choose below, for short descriptions. Local AI only pages never leave this computer.')}</p>,
      run: () => { void go(); },
    });
    return false;
  };
  const pick = async (v: string) => {
    const was = f.prov;
    setF((x) => ({ ...x, prov: v }));
    if (await send((k) => ({ ...k, prov: v }))) markProv(provBox.current);
    else setF((x) => ({ ...x, prov: was }));
  };
  const field = (k: 'model' | 'base' | 'env', id: string, ph: string) => (
    <CloudText id={id} value={f[k]} ph={ph} set={(v) => setF((x) => ({ ...x, [k]: v }))}
      commit={async () => (f[k].trim() === kept.current[k].trim() ? false : send((cur) => ({ ...cur, [k]: f[k] })))} />
  );
  const name = c.api_key_env || 'NAME';
  return (
    <>
      <Panel title={t('Cloud model')} id="b-cloud" note={c.cloud_processing ? t('on') : t('off')}>
        <SettingsRow id="c-on" label={t('Let a cloud model sort and summarise')}
          detail={t('Sends short requests about your browsing pages to a cloud model that writes their descriptions.')}
          check={{ switch: true, checked: f.on, onChange: flip }} />
        <Details id="c-how">
          <p>{t('Off (the default). On: when Keepfold processes browsing, pages of categories set to Cloud AI apps can read (with that switch on) go to this cloud model for short descriptions. Local AI only pages never leave this computer and never fall back to the cloud. A request that looks like it holds a key or token is not sent, and each run sends at most 500 requests.')}</p>
        </Details>
        <SettingsRow label={t('Provider')}
          actions={<><Pick id="c-provider" name={t('Provider')} value={f.prov} onChange={pick} groups={[{ items: [{ value: '', label: t('Choose a provider') }, ...[...c.presets, 'custom'].map((p) => ({ value: p, label: PROVIDERS[p] || p }))] }] } /><span ref={provBox}><SavedMark on={provMark} /></span></>} />
        {f.prov === 'custom' && <SettingsRow label={<label htmlFor="c-base">{t('Base URL (https only)')}</label>} actions={field('base', 'c-base', t('e.g. {example}', { example: 'api.example.com/v1' }))} />}
        <SettingsRow label={<label htmlFor="c-model">{t('Model')}</label>} actions={field('model', 'c-model', t('e.g. {example}', { example: 'gpt-4o-mini' }))} />
        <SettingsRow label={<label htmlFor="c-env">{t('Name of the environment variable that holds your API key')}</label>}
          detail={t('Keepfold never asks for the key itself and never stores it. Set the variable yourself as below, then click Quit (top right). {reopen}', { reopen: reopen() })}
          actions={field('env', 'c-env', t('e.g. {example}', { example: 'OPENAI_API_KEY' }))} />
        <SettingsRow id="c-key" state={<State s={c.key_set ? 'ok' : 'off'} word={c.key_set ? t('Set') : t('Not set')} />}
          label={c.api_key_env ? (c.key_set ? t('{name} is set for this app.', { name: c.api_key_env }) : t('{name} is not set for this app.', { name: c.api_key_env })) : t('No variable named yet.')} />
        {osSteps(name).map((x) => (
          <div key={x.os} className="bro-step">
            <p className="bro-help">{x.how}</p>
            <Pre text={x.text} />
          </div>
        ))}
      </Panel>
      <Panel title={t('Recent cloud runs')} id="b-runs" note={t('counts only')}>
        {c.runs.length ? (
          <Table labelled cols={[{ key: 'ts', label: t('When') }, { key: 'provider', label: t('Provider') }, { key: 'model', label: t('Model') }, { key: 'items', label: t('Requests'), num: true }, { key: 'chars', label: t('Characters'), num: true }, { key: 'skipped', label: t('Skipped for a secret'), num: true }]}
            rows={c.runs.map((r) => ({ ts: (r.ts || '').replace('T', ' ').replace('Z', ' UTC'), provider: r.provider ?? '', model: r.model ?? '', items: r.items ?? 0, chars: r.chars ?? 0, skipped: r.skipped ?? 0 }))} />
        ) : <p className="pad soft">{t('No cloud runs yet.')}</p>}
      </Panel>
    </>
  );
}

// browse.auto_import_hours: it saves on change; empty is not 0 (it never turns import off by accident)
function AutoHours({ hours }: { hours: number }) {
  const ref = useRef<HTMLInputElement>(null);
  const [err, setErr] = useState('');
  const [on, mark] = useSaved();
  useEffect(() => {
    const el = ref.current;
    if (!el) return undefined;
    const change = async () => {
      const v = el.value.trim() === '' ? NaN : Number(el.value);
      if (!(v >= 0 && v <= 168)) {
        const m = t('Enter hours from 0 to 168; 0 turns it off.');
        setErr(m);
        toast(m);
        return;
      }
      setErr('');
      const r = await post('/api/browse/auto', { hours: v });
      if (!r) return;
      if (v) mark(el);
      else toast.ok(t('Saved: automatic import is off.'));
    };
    el.addEventListener('change', change);
    return () => el.removeEventListener('change', change);
  });
  return (
    <SettingsRow label={<label htmlFor="b-auto">{t('Import new history automatically')}</label>}
      detail={<>{t('Browsers keep about 90 days of history; days not imported by then are gone.')}{err && <span className="bro-err" id="b-auto-err"><Alert />{err}</span>}</>}
      actions={(
        <span className="bro-inline">
          <span>{t('every')}</span>
          <Input ref={ref} id="b-auto" className="st-in bro-6" type="number" min={0} max={168} step={1} defaultValue={String(hours)}
            aria-invalid={err ? true : undefined} aria-describedby={err ? 'b-auto-err' : undefined} />
          <span>{t('hours while Keepfold runs (0 = off)')}</span>
          <SavedMark on={on} />
        </span>
      )} />
  );
}

function PastHistory({ d }: { d: Data }) {
  const s = d.settings ?? {}, hist = d.history, login = d.login;
  const at = hist?.imported ? new Date(hist.imported) : null, ok = at !== null && !isNaN(at.getTime());
  const has = !!hist && hist.available && hist.sources.length > 0;
  return (
    <Panel title={t('Past history')} id="b-history" note={hist?.imported ? t('last import {date}', { date: hist.imported }) : t('never imported')}>
      {has && (
        <>
          <SettingsRow label={t('Last import')} value={ok ? daysAgo(hist!.imported!, true) : t('never')} time={ok ? at!.toLocaleString() : undefined}
            actions={<Button onClick={() => importTicked(hist!, 'browse')}>{t('Import new history now')}</Button>} />
          <AutoHours key={s.auto_import_hours ?? 6} hours={s.auto_import_hours ?? 6} />
          {s.auto_import_hours && login?.supported && !login.exists
            ? <SettingsRow label={LOGIN_HINT} actions={<Button variant="quiet" onClick={() => job('/api/browse/login', { on: true })}>{t('Start at login')}</Button>} /> : null}
        </>
      )}
      <HistoryRows hist={hist} from="browse" lead={false} />
    </Panel>
  );
}

/* ---- Import status: the lifecycle chip and its one sentence for the import that runs, or the last one this visit; else the last import's
   date; else the first-use invitation. The fix is one tap: Try again, or the search model. ---- */
function ImportStatus({ d }: { d: Data }) {
  const v = useStore(jobs).view;
  const last = useStore(lastImport).j;
  const j = v && v.j.running && IMPORTS.includes(v.j.name) ? v.j : last;
  const hist = d.history, has = !!hist && hist.available && hist.sources.length > 0;
  const again = () => (j?.name === 'Processing browsing' ? job('/api/browse/process', {}) : hist ? importTicked(hist, 'browse') : undefined);
  let row: ReactNode;
  if (j) {
    const l = lifeOf(j);
    const word = l.kind === 'queued' ? 'off' : l.kind === 'forming' || l.kind === 'delayed' ? 'warn' : l.kind === 'failed' ? 'bad' : 'ok';
    row = (
      <SettingsRow id="b-life" state={<State s={word} word={l.word} />} label={l.title} detail={l.sentence}
        actions={l.fix === 'embed' ? <Button variant="primary" onClick={() => job('/api/setup/embed', {})}>{t('Download the search model')}</Button>
          : l.fix === 'retry' ? <Button variant="primary" onClick={again}>{t('Try again')}</Button> : undefined} />
    );
  } else if (d.history?.imported) {
    row = <SettingsRow id="b-life" state={<State s="ok" word={t('Done')} />} label={t('Last import')} value={<span className="num">{d.history.imported}</span>} detail={t('New visits come in on their own while Keepfold runs.')} />;
  } else {
    row = (
      <SettingsRow id="b-life" state={<State s="off" word={t('Not yet')} />} label={t('Nothing imported yet')}
        detail={has ? t('Import my past history and its progress shows here, from queued to searchable.') : t('Once a browser is found on this computer, import its history and its progress shows here.')}
        actions={has ? <Button variant="primary" onClick={() => importTicked(hist!, 'browse')}>{t('Import my past history')}</Button> : undefined} />
    );
  }
  return <Panel title={t('Import status')} id="b-status">{row}</Panel>;
}

function Browse({ d }: { d: Data }) {
  if (d.available === false) return <Panel title={t('Browsing')}><p className="pad soft">{t('Not available in this version yet.')}</p></Panel>;
  const s = d.settings ?? {};
  const login = d.login ?? {};
  const on = login.exists === true;
  return (
    <>
      <ImportStatus d={d} />
      {s.available !== false && <Privacy s={s} />}
      <Kept refresh={d} />
      {d.cloud && <CloudModel c={d.cloud} />}
      <PastHistory d={d} />
      <Panel title={t('Receiver')} id="b-receiver">
        {login.supported && (
          <SettingsRow id="b-login" state={<State s={on ? 'ok' : 'off'} word={on ? t('On') : t('Off')} />} label={t('Start at login')}
            detail={t('The receiver imports new browser history in the background, with no window. This adds or removes its login entry (a Run entry on Windows, a LaunchAgent on macOS, a user service on Linux), only when you click. It runs:')}
            actions={<Button onClick={() => job('/api/browse/login', { on: !on })}>{on ? t('Remove') : t('Add')}</Button>} />
        )}
        {login.command && <Pre text={login.command} />}
      </Panel>
      <Panel title={t('Actions')} id="b-actions" note={t('processed {when}', { when: d.last_processed || t('never') })}>
        <SettingsRow label={t('Process now')} detail={t('Turns new browser history into your private day pages.')}
          actions={<Button onClick={() => job('/api/browse/process', {})}>{t('Process now')}</Button>} />
        <SettingsRow label={t('Self-test')} detail={t('Runs the whole import on made-up history in a temp folder; your notes folder and browsers are not touched.')}
          actions={<Button onClick={() => job('/api/browse/selftest', {})}>{t('Run self-test')}</Button>} />
        <SettingsRow label={t('Private pages')} detail={t('Your browsing pages are for you only: open them in Obsidian.')}
          actions={<Button variant="quiet" onClick={async () => {
            const r = await post<{ obsidian?: boolean }>('/api/open', { what: 'private' });
            if (r && r.obsidian === false) toast(t('Obsidian is not installed, so it opened with this computer’s own app.'), { long: true });
          }}>{t('Open private folder in Obsidian')}</Button>} />
      </Panel>
      <LastAction section="browse" />
    </>
  );
}

export const browseScreen = (d: Data) => <Browse d={d} />;
