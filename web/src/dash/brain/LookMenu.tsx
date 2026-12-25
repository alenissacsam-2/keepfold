import { Popover } from '@base-ui/react/popover';
import { Palette } from 'lucide-react';
import { useState, type ReactNode } from 'react';
import { Btn, Icon, Seg, Switch } from '../../kit';
import Tip from '../../Tip';
import { t } from '../../i18n';
import { useStore } from '../../store';
import { brainLook, GROUNDS, LABEL_MODES, LOOK_DEFAULT, setBrainLook, SHAPES, STEPS, TONES, type BrainLook, type Step } from './look';
import { bk, LOOKS, setLook, toggleFull, toggleLens, viewOf, type Look } from './store';

// The Brain's Look menu: a glass popover that opens from its own button (the header's "Look", or the rail's icon in the full view) with every look
// choice of the stage, applied live. The look is kept by look.ts and the quality by store.ts, the same place Settings > Appearance writes, so the two
// always agree. Nothing here is the engine's: host.ts sends the look on to it.
const GROUND = { night: () => t('Night'), vellum: () => t('Vellum') };
const SHAPE = { dot: () => t('Dots'), square: () => t('Squares') };
const TONE = { spectrum: () => t('Spectrum'), white: () => t('White') };
const LABEL = { atlas: () => t('All'), clusters: () => t('Clusters only'), none: () => t('None') };
const QUALITY: Record<Look, () => string> = { low: () => t('Low'), balanced: () => t('Balanced'), high: () => t('High') };
const GLOW: Record<Step, () => string> = { less: () => t('Soft'), normal: () => t('Normal'), more: () => t('Bright') };
const SIZE: Record<Step, () => string> = { less: () => t('Small'), normal: () => t('Normal'), more: () => t('Large') };
const SPREAD: Record<Step, () => string> = { less: () => t('Tight'), normal: () => t('Normal'), more: () => t('Wide') };

function Row({ id, label, children }: { id: string; label: string; children: (labelId: string) => ReactNode }) {
  return (
    <div className="bk-lrow" data-row={id}>
      <span className="t-label bk-lrow-l" id={`bk-l-${id}`}>{label}</span>
      {children(`bk-l-${id}`)}
    </div>
  );
}

const steps = (words: Record<Step, () => string>) => STEPS.map((id) => ({ id, label: words[id]() }));

export default function LookMenu({ side = 'bottom', rail = false }: { side?: 'bottom' | 'left'; rail?: boolean }) {
  const l = useStore(brainLook), s = useStore(bk);
  const [stage, setStage] = useState<HTMLElement | null>(null); // the popover opens inside the stage, so it wears the stage's night
  const set = (part: Partial<BrainLook>) => setBrainLook(part);
  const reset = () => { setBrainLook(LOOK_DEFAULT); setLook('balanced'); };
  const view = viewOf(s), galaxy = view === 'galaxy', map = view === 'map'; // the Map has two choices only: the colours and the ground
  const trigger = (
    <Popover.Trigger
      ref={(el: HTMLElement | null) => setStage(el?.closest<HTMLElement>('.bk') ?? null)}
      className={rail ? 'k-chip bk-more bk-rail-btn' : 'k-chip bk-look-btn'} aria-label={t('Look')}
    >
      <Icon icon={Palette} size={18} />{!rail && <span>{t('Look')}</span>}
    </Popover.Trigger>
  );
  return (
    <Popover.Root>
      {rail ? <Tip label={t('Look')} side="left">{trigger}</Tip> : trigger}
      <Popover.Portal container={stage}>
        <Popover.Positioner className="bk-more-pos" side={side} align="end" sideOffset={10} collisionPadding={12} collisionAvoidance={{ side: 'none', align: 'shift' }}>
          <Popover.Popup className="bk-more-pop bk-look-pop" aria-label={t('Look')}>
            <div className="bk-look-head">
              <h2 className="t-label bk-look-h">{t('Look')}</h2>
              <Btn variant="ghost" sm onClick={reset}>{t('Reset')}</Btn>
            </div>
            {!map && <Row id="shape" label={t('Node shape')}>{() => <Seg label={t('Node shape')} value={l.shape} items={SHAPES.map((id) => ({ id, label: SHAPE[id]() }))} onChange={(v) => set({ shape: v as BrainLook['shape'] })} />}</Row>}
            <Row id="tone" label={t('Colours')}>{() => <Seg label={t('Colours')} value={l.tone} items={TONES.map((id) => ({ id, label: TONE[id]() }))} onChange={(v) => set({ tone: v as BrainLook['tone'] })} />}</Row>
            {map && <Row id="ground" label={t('Ground')}>{() => <Seg label={t('Ground')} value={l.ground} items={GROUNDS.map((id) => ({ id, label: GROUND[id]() }))} onChange={(v) => set({ ground: v as BrainLook['ground'] })} />}</Row>}
            {!map && <Row id="labels" label={t('Labels')}>{() => <Seg label={t('Labels')} value={l.labels} items={LABEL_MODES.map((id) => ({ id, label: LABEL[id]() }))} onChange={(v) => set({ labels: v as BrainLook['labels'] })} />}</Row>}
            {!map && <Row id="quality" label={t('Look quality')}>{() => <Seg label={t('Look quality')} value={s.look} items={LOOKS.map((id) => ({ id, label: QUALITY[id]() }))} onChange={(v) => setLook(v as Look)} />}</Row>}
            {!map && <Row id="glow" label={t('Glow')}>{() => <Seg label={t('Glow')} value={l.glow} items={steps(GLOW)} onChange={(v) => set({ glow: v as Step })} />}</Row>}
            {!map && <Row id="size" label={t('Point size')}>{() => <Seg label={t('Point size')} value={l.size} items={steps(SIZE)} onChange={(v) => set({ size: v as Step })} />}</Row>}
            {!map && !galaxy && <Row id="spread" label={t('Spread topics')}>{() => <Seg label={t('Spread topics')} value={l.spread} items={steps(SPREAD)} onChange={(v) => set({ spread: v as Step })} />}</Row>}
            {!map && <Row id="spin" label={t('Auto-rotate')}>{(id) => <Switch aria-labelledby={id} checked={l.spin} onChange={(on) => set({ spin: on })} />}</Row>}
            {!map && <Row id="lens" label={t('Memory lens')}>{(id) => <Switch aria-labelledby={id} checked={s.lens} onChange={toggleLens} />}</Row>}
            {!map && <button type="button" className="k-btn bk-look-full" data-variant="secondary" data-sm="" aria-pressed={s.full} onClick={toggleFull}>{t('Full view')}</button>}
          </Popover.Popup>
        </Popover.Positioner>
      </Popover.Portal>
    </Popover.Root>
  );
}
