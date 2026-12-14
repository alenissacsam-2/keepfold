import { Check, Copy, Crosshair, Focus } from 'lucide-react';
import { useEffect, useRef, useState, type ReactNode } from 'react';
import Button from '../../Button';
import Tip from '../../Tip';
import { useStore } from '../../store';
import { t } from '../../i18n';
import { TITLES } from '../sections';
import { brainBus, lens, toggleLens } from '../brainBus';
import { copyText } from '../copy';
import { show } from '../route';
import { readerBus } from '../reader/bus';
import { State } from '../../Board';
import Mascot, { type MascotState } from '../../Mascot';
import { regionColor, STATE_SHAPE, STATE_WORD } from './model';
import { useCtx } from './ctx';

// An icon-only control: its full name on the button, the same words in the tooltip.
export function IconAct({ label, onClick, pressed, children }: { label: string; onClick: () => void; pressed?: boolean; children: ReactNode }) {
  return (
    <Tip label={label} side="bottom">
      <button type="button" className="dbtn" aria-label={label} aria-pressed={pressed} onClick={onClick}>
        {children}
      </button>
    </Tip>
  );
}
const ico = { size: 20, strokeWidth: 1.75, 'aria-hidden': true } as const;
// The icon crossfades to a check for 1.5 s (opacity only; the theme turns transitions off under reduced motion).
export function CopyAct({ text, label = t('Copy prompt') }: { text: string; label?: string }) {
  const [done, setDone] = useState(false);
  const timer = useRef(0);
  useEffect(() => () => clearTimeout(timer.current), []);
  return (
    <IconAct label={label} onClick={() => { void copyText(text); setDone(true); clearTimeout(timer.current); timer.current = window.setTimeout(() => setDone(false), 1500); }}>
      <span className="xfade" data-done={done || undefined}><Copy {...ico} className="xf-a" /><Check {...ico} className="xf-b" /></span>
    </IconAct>
  );
}
export const ShowAct = ({ id }: { id: string }) => <IconAct label={t('Show in brain')} onClick={() => brainBus.show(id)}><Crosshair {...ico} /></IconAct>;
export function FocusAct({ id }: { id: string }) {
  const on = useStore(lens).id === id;
  return <IconAct label={t('Focus')} pressed={on} onClick={() => toggleLens(id)}><Focus {...ico} /></IconAct>;
}

/** The actions of a page row: Copy prompt, Show in brain, Focus (the brain ones only for a page the brain has). */
export function RowActs({ prompt, brainId }: { prompt?: string | null; brainId?: string | null }) {
  const c = useCtx();
  const inBrain = !!brainId && c.byId.has(brainId);
  return (
    <>
      {prompt && <CopyAct text={prompt} />}
      {inBrain && <ShowAct id={brainId} />}
      {inBrain && c.inBrain(brainId) && <FocusAct id={brainId} />}
    </>
  );
}

/** Pointing at or focusing a row lights its page in the brain. */
export const hoverProps = (id: string | null | undefined) => id ? {
  onPointerEnter: () => brainBus.hover(id), onPointerLeave: () => brainBus.hover(null),
  onFocus: () => brainBus.hover(id), onBlur: () => brainBus.hover(null),
} : {};

/** A page title that opens the reader, else plain text. */
export function PageLink({ id, children, className = 'brow-ttl' }: { id?: string | null; children: ReactNode; className?: string }) {
  const c = useCtx();
  return c.openable(id) ? (
    <button type="button" data-user-content className={`linkbtn ${className}`} onClick={(e) => readerBus.open(id!, e.currentTarget)}>{children}</button>
  ) : <span data-user-content className={className}>{children}</span>;
}

// A page title as a link (data-user-content: the title is the learner's, never translated).
// One board row: a title (opens the reader) over a muted line, a right-hand cell and the actions.
export function DashRow({ id, title, sub, left, right, prompt, brainId, className }: {
  id?: string | null; title: ReactNode; sub?: ReactNode; left?: ReactNode; right?: ReactNode; prompt?: string | null; brainId?: string | null; className?: string;
}) {
  const c = useCtx();
  const lit = !!brainId && c.byId.has(brainId);
  return (
    <div className={`hrow${className ? ' ' + className : ''}`} {...(lit ? hoverProps(brainId) : {})}>
      <div className="brow">
        <div className="brow-t">
          <div className="brow-line">
            {left}
            <PageLink id={id}>{title}</PageLink>
          </div>
          {sub && <span className="brow-sub">{sub}</span>}
        </div>
        <div className="brow-acts">
          {right}
          <RowActs prompt={prompt} brainId={brainId} />
        </div>
      </div>
    </div>
  );
}

// An empty list says what it is for and its next action in one sentence, and the mascot sets the mood: wake for first use, recall for no
// results, sleep for cleared.
export const Empty = ({ children, mood = 'wake' }: { children: ReactNode; mood?: MascotState }) => (
  <p className="hempty hempty-m"><span className="hmood" aria-hidden="true"><Mascot state={mood} size={40} /></span><span>{children}</span></p>
);

// An item's lifecycle, as glyph and word with one plain sentence, only for an item whose data carries a status (never guessed).
const LIFE: Record<string, [Parameters<typeof State>[0]['s'], string, string]> = {
  queued: ['off', t('Queued'), t('Waiting its turn.')], searchable: ['warn', t('Searchable now'), t('You can find it already; Keepfold is still linking it.')],
  forming: ['warn', t('Forming'), t('Keepfold is joining it to what you know.')], done: ['ok', t('Done'), t('Saved and linked.')],
  delayed: ['warn', t('Delayed'), t('It is taking longer than usual.')], failed: ['bad', t('Failed'), t('It did not save. Run it again.')],
};
export function LifecycleChip({ status }: { status?: string | null }) {
  const l = status ? LIFE[status] : null;
  if (!l) return null;
  return <span className="life"><State s={l[0]} word={l[1]} /><span className="life-s">{l[2]}</span></span>;
}
export const Foot = ({ children, className }: { children: ReactNode; className?: string }) => <div className={`hfoot${className ? ' ' + className : ''}`}>{children}</div>;

// The one topic swatch of the dashboard: the data colour as a dot, a ring in ink-soft when the topic is unfiled.
export const TopicDot = ({ color }: { color?: string | null }) => <span className={color ? 'rdot' : 'rdot rdot-none'} aria-hidden="true" style={color ? { background: color } : undefined} />;

// The topic: the region's data colour as a dot, then its name; the dot is never alone.
export function RegionChip({ lobe, subject }: { lobe?: string | null; subject?: { id: string; title: string } | null }) {
  const c = useCtx();
  const l = (c.home.clusters ?? []).find((x) => x.id === lobe);
  if (!l && subject) return <span className="chip-region" title={subject.title}><TopicDot />{subject.title}</span>;
  if (!l) return <span className="chip-region"><span aria-hidden="true">—</span><span className="visually-hidden">{t('No topic')}</span></span>;
  const col = regionColor(c.home, l.id);
  return (
    <span className="chip-region" title={l.title}>
      <TopicDot color={col} />
      {l.title}
    </span>
  );
}

export function StateWord({ state }: { state?: string }) {
  if (!state) return null;
  return <State s={STATE_SHAPE[state] ?? 'off'} word={STATE_WORD[state] ?? state.replace(/_/g, ' ')} />;
}

// "3 more in Study": the rest of a capped board is in the section that owns it
export function More({ n, section }: { n: number; where?: string; section: 'study' | 'ideas' | 'library' | 'timeline' }) {
  return <Foot><Button variant="quiet" onClick={() => show(section)}>{t('{n} more in {where}', { n: String(n), where: TITLES[section] })}</Button></Foot>;
}
