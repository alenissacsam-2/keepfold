/* Silo Diff (P1-02): paste what ChatGPT, Claude and Gemini each remember about you, see what only one app knows, what
   several know and where they disagree. Nothing is saved here: a click sends lines to Review, where a second click
   decides (keepfold.review.silo). Every line is the person's own pasted text, set as text. */
import { useState } from 'react';
import { Button } from '../settings/ui';
import { Textarea } from '../kit';
import { post } from '../actions';
import { toast } from '../feedback';
import { t, tn } from '../i18n';
import { Field } from './common';

const APPS: [string, string][] = [['chatgpt', 'ChatGPT'], ['claude', 'Claude'], ['gemini', 'Gemini']];
const NAME = Object.fromEntries(APPS);
type Side = { tool: string; text: string };
type Diff = { shared: { text: string; tools: string[] }[]; only: Record<string, string[]>; disagree: { a: Side; b: Side; why: string }[]; cut: string[] };

const list = (items: string[]) => <ul className="silo-list">{items.map((x, i) => <li key={i}>{x}</li>)}</ul>;

function Result({ d, send }: { d: Diff; send: (lines: string[]) => void }) {
  const only = Object.entries(d.only).filter(([, lines]) => lines.length);
  const all = only.flatMap(([, lines]) => lines);
  return (
    <div className="silo-out" aria-live="polite">
      {d.cut.length > 0 && <p className="help">{t('Only the first 300 lines of {apps} were compared.', { apps: d.cut.map((k) => NAME[k] || k).join(', ') })}</p>}
      {only.map(([app, lines]) => (
        <section key={app}><h4>{t('Only {app} knows', { app: NAME[app] || app })}</h4>{list(lines)}</section>
      ))}
      {d.shared.length > 0 && <section><h4>{t('More than one app knows')}</h4>{list(d.shared.map((s) => `${s.text} (${s.tools.map((k) => NAME[k] || k).join(', ')})`))}</section>}
      {d.disagree.length > 0 && (
        <section>
          <h4>{t('They disagree')}</h4>
          <ul className="silo-list">
            {d.disagree.map((p, i) => (
              <li key={i}>
                <span className="soft">{p.why === 'opposite' ? t('Opposite statements') : t('Different details')}</span>
                <span>{NAME[p.a.tool] || p.a.tool}: {p.a.text}</span>
                <span>{NAME[p.b.tool] || p.b.tool}: {p.b.text}</span>
                <Button onClick={() => send([p.a.text, p.b.text])}>{t('Send both to Review')}</Button>
              </li>
            ))}
          </ul>
        </section>
      )}
      {!only.length && !d.shared.length && !d.disagree.length && <p className="soft">{t('Nothing to compare in these lists.')}</p>}
      {all.length > 0 && <div className="inline"><Button variant="primary" onClick={() => send(all)}>{tn(all.length, 'Send {n} line to Review', 'Send {n} lines to Review', { n: all.length })}</Button></div>}
    </div>
  );
}

export default function Silo() {
  const [text, setText] = useState<Record<string, string>>({});
  const [out, setOut] = useState<Diff | null>(null);
  const filled = APPS.filter(([k]) => (text[k] || '').trim()).length;
  const compare = async () => {
    if (filled < 2) { toast(t('Paste the lists of at least two apps.')); return; }
    const d = await post<Diff>('/api/silo', { lists: text });
    if (d) setOut(d);
  };
  const send = async (lines: string[]) => {
    const d = await post<{ proposed: number }>('/api/silo/merge', { lines: lines.slice(0, 100) });
    if (d) toast.ok(tn(d.proposed, '{n} line is waiting in Review. Nothing changes until you click there.', '{n} lines are waiting in Review. Nothing changes until you click there.', { n: d.proposed }));
  };
  return (
    <section className="pad silo" aria-labelledby="silo-h">
      <h3 id="silo-h">{t('Compare what your AI apps know about you')}</h3>
      <p className="help">{t('Open each app’s memory or personalization page, copy the list, and paste it here, one memory to a line. Nothing is saved from this box.')}</p>
      <div className="silo-grid">
        {APPS.map(([k, name]) => (
          <Field key={k} id={'silo-' + k} label={t('{app} memories', { app: name })}>
            <Textarea id={'silo-' + k} rows={6} spellCheck={false} value={text[k] || ''} onChange={(e) => setText({ ...text, [k]: e.currentTarget.value })} />
          </Field>
        ))}
      </div>
      <div className="inline"><Button variant="primary" onClick={compare}>{t('Compare')}</Button></div>
      {out && <Result d={out} send={send} />}
    </section>
  );
}
