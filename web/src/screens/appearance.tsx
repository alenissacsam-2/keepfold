import { useEffect, useRef, useState, useSyncExternalStore, type KeyboardEvent, type ReactNode } from 'react';
import { Chip, Seg, Row as SettingsRow } from '../kit';
import { Button, Panel, Pick, Alert } from '../settings/ui';
import { post } from '../actions';
import { api } from '../api';
import { CITIES } from '../cities';
import { GROUNDS, LABEL_MODES, LOOK_DEFAULT, SHAPES, TONES, brainLook, setBrainLook, type BrainLook } from '../dash/brain/look';
import { setFidget, useFidget } from '../eyes';
import { SavedMark, toast, useSaved } from '../feedback';
import { lang, t, tc } from '../i18n';
import { ACCENTS, CORNERS, DENSITIES, GLASSES, MOTIONS, PREFS_DEFAULT, SIZES, SKY_PINS, prefs, setPrefs, usePrefs, type Prefs } from '../prefs';
import {
  SOUND_MODES, SOUND_NAMES, VOLUMES, getSoundMode, getSoundVolume, play, setSoundMode, setSoundPlays, setSoundVolume, soundPlays, watchSoundMode,
  type SoundMode, type SoundName,
} from '../sound';
import { useStore } from '../store';
import { useTheme, type ThemeMode } from '../theme';

/* Appearance and sound: the settings that only change how Keepfold looks, reads and sounds on this computer, in four panels: the look of the app
   (theme, accent, text size, density, corners, glass, motion), the Brain's look, sound, and language with the capture key. A choice applies at
   once and a toast offers Undo, the way the privacy settings do (one write path each: prefs.ts, dash/brain/look.ts, sound.ts); no panel has a primary button. */
const useSoundMode = () => useSyncExternalStore(watchSoundMode, getSoundMode);
const THEMES: ThemeMode[] = ['system', 'light', 'dark'];
const themeName = (m: ThemeMode) => (m === 'light' ? t('Light') : m === 'dark' ? t('Dark') : t('System'));
const soundName = (m: SoundMode) => (m === 'off' ? t('Off') : m === 'tactile' ? t('Tactile') : t('Subtle'));
const useVolume = () => useSyncExternalStore(watchSoundMode, getSoundVolume);
const playsKey = () => SOUND_NAMES.map((n) => (soundPlays(n) ? '1' : '0')).join('');
const usePlays = () => useSyncExternalStore(watchSoundMode, playsKey);

/** A change that is already on screen, with Undo in the toast: `undo` puts back what it replaced. */
const saved = (undo: () => void) => toast(t('Saved.'), { kind: 'ok', action: [t('Undo'), undo] });
/** Change some look choices and offer Undo, which puts those same choices back. */
function change(part: Partial<Prefs>) {
  const was = prefs.get();
  setPrefs(part);
  saved(() => setPrefs(Object.fromEntries(Object.keys(part).map((k) => [k, was[k as keyof Prefs]])) as Partial<Prefs>));
}
function changeBrain(part: Partial<BrainLook>) {
  const was = brainLook.get();
  setBrainLook(part);
  saved(() => setBrainLook(Object.fromEntries(Object.keys(part).map((k) => [k, was[k as keyof BrainLook]])) as Partial<BrainLook>));
}

function Theme() {
  const { mode, set } = useTheme();
  return (
    <SettingsRow id="row-theme" label={t('Theme')} detail={t('Light, dark, or the same as this computer.')}
      actions={<Seg label={t('Theme')} value={mode} items={THEMES.map((m) => ({ id: m, label: themeName(m) }))} onChange={(m) => set(m as ThemeMode)} />} />
  );
}

/* The interface language (G19): "Same as this computer" clears the choice; a pick is stored and the page reloads in it.
   Each option is read in its own language (lang), so a screen reader says the name right. The row is there before the answer, so
   the page does not move when it comes. */
type Lang = { code: string; name: string; english: string; status?: string | null };
type Langs = { language: string; chosen: boolean; languages: Lang[] };
const AUTO = '';
function Language() {
  const [d, setD] = useState<Langs | null>(null);
  useEffect(() => {
    let live = true;
    api<Langs>('/api/app/language').then((x) => live && setD(x), () => {});
    return () => { live = false; };
  }, []);
  const auto = (navigator.platform || '').startsWith('Win') ? t('Same as Windows') : t('Same as this computer');
  const label = (l: Lang) => [l.name, l.english !== l.name ? l.english : '', l.status === 'machine draft' ? t('machine draft') : ''].filter(Boolean).join(', ');
  const opts = d ? [{ value: AUTO, label: auto, code: undefined as string | undefined }, ...d.languages.map((l) => ({ value: l.code, label: label(l), code: l.code }))] : [];
  return (
    <SettingsRow id="language-field" label={t('Language')}
      detail={lang() === 'hi' || lang() === 'ml' ? t('Hindi and Malayalam were translated by an AI model and have not been checked by a native speaker yet. To send a better word, use Report a problem.') : undefined}
      actions={d ? (
        <Pick id="language" name={t('Language')} value={d.chosen ? d.language : AUTO} groups={[{ items: opts.map((o) => ({ value: o.value, label: o.label, lang: o.code })) }]}
          onChange={async (v) => { if (await post('/api/app/language', { language: v === AUTO ? null : v })) location.reload(); }} />
      ) : undefined} />
  );
}

const PCT: Record<string, string> = { '90': '90%', '100': '100%', '115': '115%', '130': '130%' };
const ACCENT_NAME: Record<string, () => string> = { ember: () => t('Ember'), tide: () => t('Tide'), moss: () => t('Moss'), plum: () => t('Plum'), graphite: () => t('Graphite') };
// the accent's light, as the swatch shows it (prefs.css has the same values: the fill and the words are darker)
const ACCENT_SW: Record<string, string> = { ember: '#ff5b36', tide: '#4596ff', moss: '#47b16b', plum: '#dc63c6', graphite: '#9795ac' };

/** The accent: a swatch each, one radio group (arrows move and choose; the chosen one is the only tab stop). */
function Swatches({ value }: { value: string }) {
  const box = useRef<HTMLDivElement>(null);
  const move = (e: KeyboardEvent, i: number) => {
    const step = e.key === 'ArrowRight' || e.key === 'ArrowDown' ? 1 : e.key === 'ArrowLeft' || e.key === 'ArrowUp' ? -1 : 0;
    if (!step) return;
    e.preventDefault();
    const to = ACCENTS[(i + step + ACCENTS.length) % ACCENTS.length];
    change({ accent: to });
    box.current?.querySelector<HTMLElement>(`[data-id="${to}"]`)?.focus();
  };
  return (
    <div ref={box} className="ap-swatches" role="radiogroup" aria-label={t('Accent')}>
      {ACCENTS.map((a, i) => (
        <button key={a} type="button" role="radio" className="ap-sw" aria-checked={a === value} aria-label={ACCENT_NAME[a]()} data-id={a} tabIndex={a === value ? 0 : -1}
          style={{ ['--sw' as string]: ACCENT_SW[a] }} onClick={() => change({ accent: a })} onKeyDown={(e) => move(e, i)} />
      ))}
    </div>
  );
}

/** One choice of a look setting, as a Seg that applies at once. */
function Choice<K extends keyof Prefs>({ k, label, names }: { k: K; label: string; names: Record<string, string> }) {
  const p = usePrefs();
  return <Seg label={label} value={p[k]} items={Object.keys(names).map((id) => ({ id, label: names[id] }))} onChange={(v) => change({ [k]: v } as Partial<Prefs>)} />;
}

const SKY_NAME: Record<string, () => string> = { clock: () => t('Follow the clock'), dawn: () => t('Dawn'), day: () => t('Day'), dusk: () => t('Dusk'), night: () => t('Night') };
/** Which sky the app wears (follow the sun, or hold one) and the city its sun is measured from: both are stored here and read by solar.ts, with no network and no location. */
function Sky() {
  const p = usePrefs();
  const city = (india: boolean) => CITIES.filter((c) => !!c.india === india).map((c) => ({ value: c.id, label: c.name }));
  return (
    <>
      <SettingsRow id="row-sky" label={t('Sky')} detail={t('Follow the clock, or keep one sky all day. A theme you chose (Light or Dark) still comes first.')}
        actions={<Seg label={t('Sky')} value={p.skyPin} items={SKY_PINS.map((id) => ({ id, label: SKY_NAME[id]() }))} onChange={(v) => change({ skyPin: v as Prefs['skyPin'] })} />} />
      <SettingsRow id="row-city" label={t('City for the sun')} detail={t('The sun rises and sets by this city. It is a list kept in the app: nothing is looked up and your location is never asked.')}
        actions={<Pick id="city" name={t('City for the sun')} value={p.city} groups={[
          { items: [{ value: '', label: t('Same as this computer’s time zone') }] },
          { label: t('India'), items: city(true) },
          { label: t('Elsewhere'), items: city(false) },
        ]} onChange={(v) => change({ city: v })} />} />
    </>
  );
}

function Look() {
  const p = usePrefs();
  const fidget = useFidget();
  const reset = () => {
    const was = prefs.get();
    setPrefs(PREFS_DEFAULT);
    saved(() => setPrefs(was));
  };
  return (
    <Panel title={t('Look')} id="appearance" action={<Button variant="quiet" onClick={reset}>{t('Reset the look')}</Button>}>
      <Theme />
      <Sky />
      <SettingsRow id="row-accent" label={t('Accent')} detail={t('The colour of buttons, links and the ember light.')} actions={<Swatches value={p.accent} />} />
      <SettingsRow id="row-size" label={t('Text size')} detail={t('Makes the whole app larger or smaller.')}
        actions={<Choice k="size" label={t('Text size')} names={Object.fromEntries(SIZES.map((n) => [n, PCT[n]]))} />} />
      <SettingsRow id="row-density" label={t('Density')} detail={t('How much room cards and rows keep.')}
        actions={<Choice k="density" label={t('Density')} names={{ comfortable: t('Comfortable'), compact: t('Compact') }} />} />
      <SettingsRow id="row-corners" label={t('Corners')} detail={t('How round cards, buttons and chips are.')}
        actions={<Choice k="corners" label={t('Corners')} names={{ round: t('Round'), soft: t('Soft'), square: t('Square') }} />} />
      <SettingsRow id="row-glass" label={t('Glass')} detail={t('Solid draws menus and the dock as plain cards. Glass follows this computer, which can ask for less transparency.')}
        actions={<Choice k="glass" label={t('Glass')} names={{ glass: t('Glass'), solid: tc('glass', 'Solid') }} />} />
      <SettingsRow id="row-motion" label={t('Motion')} detail={t('Full follows this computer. Reduced keeps fades and drops movement. Off makes every change instant.')}
        actions={<Choice k="motion" label={t('Motion')} names={{ full: t('Full'), reduced: t('Reduced'), off: t('Off') }} />} />
      <SettingsRow id="row-fidget" label={t('Let the mascot fidget')}
        detail={t('On (the default): now and then the mascot makes a small move. Off: it only blinks and looks around.')}
        check={{ switch: true, checked: fidget, onChange: (v) => setFidget(v), quiet: true }} />
    </Panel>
  );
}

// the colours of the preview: the muted data hues, or white
const SPECTRUM_SLOTS = ['#6295d4', '#6da361', '#b47ab7', '#969841', '#32a0c5', '#b58a3a', '#20a89b', '#9186d1'];
const swatch = (tone: string, k: number) => (tone === 'white' ? '#f6f2ea' : `color-mix(in srgb, ${SPECTRUM_SLOTS[k]} 35%, #f6f2ea)`);

/** The Brain's look: the shape of a memory, the colour theme (with a preview of both), the labels and the websites. */
function BrainLooks() {
  const l = useStore(brainLook);
  const shapes: Record<string, string> = { dot: t('Dots'), square: t('Squares') };
  const tones: Record<string, string> = { spectrum: t('Spectrum'), white: t('White') };
  const grounds: Record<string, string> = { night: t('Night'), vellum: t('Vellum') };
  const labels: Record<string, string> = { atlas: t('All'), clusters: t('Clusters only'), none: t('None') };
  return (
    <Panel title={t('Brain')} id="brain-look" action={<Button variant="quiet" onClick={() => changeBrain(LOOK_DEFAULT)}>{t('Reset the Brain')}</Button>}>
      <SettingsRow id="row-ground" label={t('Ground')} detail={t('Night is the dark stage. Vellum is a light, warm paper for the Map; the 3D views and the List keep their own.')}
        actions={<Seg label={t('Ground')} value={l.ground} items={GROUNDS.map((id) => ({ id, label: grounds[id] }))} onChange={(v) => changeBrain({ ground: v as BrainLook['ground'] })} />} />
      <SettingsRow id="row-shape" label={t('Node shape')} detail={t('Dots are soft round stars. Squares are crisp, with a thin dark outline.')}
        actions={<Seg label={t('Node shape')} value={l.shape} items={SHAPES.map((id) => ({ id, label: shapes[id] }))} onChange={(v) => changeBrain({ shape: v as BrainLook['shape'] })} />} />
      <SettingsRow id="row-tone" label={t('Colours')}
        detail={<>
          <span>{t('Spectrum: each group a muted hue of its own. White: everything white.')}</span>
          <span className="ap-look" data-shape={l.shape} aria-hidden="true">{SPECTRUM_SLOTS.map((_, k) => <i key={k} style={{ ['--sw' as string]: swatch(l.tone, k) }} />)}</span>
        </>}
        actions={<Seg label={t('Colours')} value={l.tone} items={TONES.map((id) => ({ id, label: tones[id] }))} onChange={(v) => changeBrain({ tone: v as BrainLook['tone'] })} />} />
      <SettingsRow id="row-labels" label={t('Labels')} detail={t('Which names the Brain writes on the stage.')}
        actions={<Seg label={t('Labels')} value={l.labels} items={LABEL_MODES.map((id) => ({ id, label: labels[id] }))} onChange={(v) => changeBrain({ labels: v as BrainLook['labels'] })} />} />
      <SettingsRow id="row-sites" label={t('Websites')} detail={t('The sites you visited, in the brain stem. Under Spectrum each takes its category colour; under White they are white.')}
        check={{ switch: true, checked: l.sites, quiet: true, onChange: (v) => changeBrain({ sites: v }) }} />
    </Panel>
  );
}

const EVENT_NAME: Record<SoundName, () => string> = { keep: () => t('Keep'), skip: () => t('Skip'), tap: () => t('Tap'), voice: () => t('Voice'), error: () => t('Error') };

// Sound: the mode, the volume and which of the five sounds play. They are made on this computer; nothing is downloaded.
function Sounds() {
  const mode = useSoundMode();
  const volume = useVolume();
  usePlays();
  return (
    <Panel title={t('Sound')} id="sound-panel">
      <SettingsRow id="row-sound" label={t('Sound')}
        detail={t('Short sounds when you keep, skip or switch something. They are made on this computer; nothing is downloaded. Tactile is louder and adds a click.')}
        actions={<Seg label={t('Sound')} value={mode} items={SOUND_MODES.map((m) => ({ id: m, label: soundName(m) }))} onChange={(m) => { setSoundMode(m as SoundMode); play('keep'); }} />} />
      <SettingsRow id="row-volume" label={t('Volume')} detail={t('How loud the sounds are, as a share of the mode.')}
        actions={<Seg label={t('Volume')} value={String(volume)} items={VOLUMES.map((v) => ({ id: String(v), label: `${v * 100}%` }))} onChange={(v) => { setSoundVolume(Number(v)); play('keep'); }} />} />
      <SettingsRow id="row-events" label={t('Plays for')} detail={t('Pick the sounds you want to hear.')}
        actions={<div className="ap-events" role="group" aria-label={t('Plays for')}>
          {SOUND_NAMES.map((n) => <Chip key={n} selected={soundPlays(n)} onClick={() => { setSoundPlays(n, !soundPlays(n)); if (soundPlays(n)) play(n); }}>{EVENT_NAME[n]()}</Chip>)}
        </div>} />
    </Panel>
  );
}

/* app.hotkey: quick capture's key, desktop app only; `taken`: another app holds it */
type Hotkey = { desktop: boolean; key: string; choices: { key: string; label: string }[]; taken?: boolean; note?: string | null };
function CaptureKey() {
  const [hk, setHk] = useState<Hotkey | null>(null);
  const [saved, save] = useSaved();
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    let live = true;
    api<Hotkey>('/api/app/hotkey').then((d) => live && setHk(d), () => {}); // api() said why
    return () => { live = false; };
  }, []);
  const taken = (s: Hotkey) => {
    const c = s.choices.find((x) => x.key === s.key);
    return s.taken && c ? t('{key} is taken by another app. Pick another.', { key: c.label }) : '';
  };
  let ctl: ReactNode = null;
  if (hk && !hk.desktop) ctl = <span className="soft">{hk.note || t('Only in the desktop app.')}</span>;
  else if (hk) {
    ctl = (
      <div className="hk" ref={box}>
        <Pick id="hotkey" name={t('Quick capture key')} value={hk.key} groups={[{ items: hk.choices.map((c) => ({ value: c.key, label: c.label })) }]} onChange={async (k) => {
          const before = hk;
          setHk({ ...hk, key: k });
          const s = await post<Hotkey>('/api/app/hotkey', { hotkey: k });
          if (!s) return setHk(before); // the error toast said why
          setHk(s);
          save(box.current);
        }} />
        <SavedMark on={saved} />
      </div>
    );
  }
  const note = hk?.desktop ? taken(hk) : '';
  return (
    <SettingsRow id="hotkey-field" label={t('Quick capture key')} actions={ctl}
      detail={hk?.desktop ? <p id="hotkey-taken" className="taken" role="status">{note && <><Alert />{note}</>}</p> : undefined} />
  );
}

export const appearanceScreen = (): ReactNode => (
  <>
    <Look />
    <BrainLooks />
    <Sounds />
    <Panel title={t('Language and capture key')} id="language-panel">
      <Language />
      <CaptureKey />
    </Panel>
  </>
);
