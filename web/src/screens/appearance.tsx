import { useEffect, useRef, useState, useSyncExternalStore, type ReactNode } from 'react';
import { Seg, Row as SettingsRow } from '../kit';
import { Panel, Pick, Alert } from '../settings/ui';
import { post } from '../actions';
import { api } from '../api';
import { setFidget, useFidget } from '../eyes';
import { SavedMark, useSaved } from '../feedback';
import { t } from '../i18n';
import { SOUND_MODES, getSoundMode, play, setSoundMode, watchSoundMode, type SoundMode } from '../sound';
import { useTheme, type ThemeMode } from '../theme';

/* Appearance and sound: the settings that only change how Keepfold looks, reads and sounds on this computer, each one that already
   lived somewhere else (Theme on this index, Language and Quick capture on Status, Sound and the mascot's fidget on the notes folder
   page), now on one page and in one panel. Nothing here is new: the same stores and the same answers. */
const useSoundMode = () => useSyncExternalStore(watchSoundMode, getSoundMode);
const THEMES: ThemeMode[] = ['system', 'light', 'dark'];
const themeName = (m: ThemeMode) => (m === 'light' ? t('Light') : m === 'dark' ? t('Dark') : t('System'));
const soundName = (m: SoundMode) => (m === 'off' ? t('Off') : m === 'tactile' ? t('Tactile') : t('Subtle'));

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
      detail={t('Hindi and Malayalam were translated by an AI model and have not been checked by a native speaker yet. To send a better word, use Report a problem.')}
      actions={d ? (
        <Pick id="language" name={t('Language')} value={d.chosen ? d.language : AUTO} groups={[{ items: opts.map((o) => ({ value: o.value, label: o.label, lang: o.code })) }]}
          onChange={async (v) => { if (await post('/api/app/language', { language: v === AUTO ? null : v })) location.reload(); }} />
      ) : undefined} />
  );
}

// Sound and the mascot's fidget: two UI preferences kept in this browser (sound.ts, eyes.ts), not in the notes folder
function Feel() {
  const mode = useSoundMode();
  const fidget = useFidget();
  return (
    <>
      <SettingsRow id="row-sound" label={t('Sound')}
        detail={t('Short sounds when you keep, skip or switch something. They are made on this computer; nothing is downloaded. Tactile is louder and adds a click.')}
        actions={<Seg label={t('Sound')} value={mode} items={SOUND_MODES.map((m) => ({ id: m, label: soundName(m) }))} onChange={(m) => { setSoundMode(m as SoundMode); play('keep'); }} />} />
      <SettingsRow id="row-fidget" label={t('Let the mascot fidget')}
        detail={t('On (the default): now and then the mascot makes a small move. Off: it only blinks and looks around.')}
        check={{ switch: true, checked: fidget, onChange: (v) => setFidget(v), quiet: true }} />
    </>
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
  <Panel title={t('Look, language and sound')} id="appearance">
    <Theme />
    <Language />
    <Feel />
    <CaptureKey />
  </Panel>
);
