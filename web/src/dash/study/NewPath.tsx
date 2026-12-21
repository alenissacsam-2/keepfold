import { Dialog } from '@base-ui/react/dialog';
import { useRef, useState, type FormEvent } from 'react';
import { X } from 'lucide-react';
import { Btn } from '../../kit';
import { t } from '../../i18n';
import { createStore, useStore } from '../../store';
import { dapi } from '../api';
import { copyText } from '../copy';
import { LIVE } from '../mode';
import { show } from '../route';
import { pollNow } from '../store';
import { pathHref } from './PathCard';

// The form that starts a learning path, live only. POST /api/study/path writes a track through keepfold_add's own code path; the body is
// the name, the kind and an optional goal date, and the server sets everything else. In a snapshot there is no app to ask, so every
// opening button keeps copying its prompt for Claude. Each opening button hands over its kind and prompt; "Copy a prompt instead" copies that prompt.
const ERR = 'st4-np-err';
type Kind = 'placement' | 'coursework' | 'plan';
const open = createStore<{ kind: Kind | null; prompt: string }>({ kind: null, prompt: '' });

/** What every "start a path" button does: live, open the form with the kind picked; a snapshot, copy the prompt. */
export function startPath(kind: Kind, prompt: string) {
  if (LIVE) open.set({ kind, prompt });
  else void copyText(prompt);
}

const KINDS: [Kind, string][] = [['placement', t('Placement prep')], ['coursework', t('Coursework')], ['plan', t('Something to learn')]];

function Form({ first, prompt, close }: { first: Kind; prompt: string; close: () => void }) {
  const [name, setName] = useState(''), [kind, setKind] = useState<Kind>(first), [day, setDay] = useState('');
  const [err, setErr] = useState(''), [saving, setSaving] = useState(false);
  const field = useRef<HTMLInputElement>(null);

  const save = async (e: FormEvent) => {
    e.preventDefault();
    if (saving) return;
    if (!name.trim()) { setErr(t('Give the path a name.')); field.current?.focus(); return; }
    setSaving(true);
    try {
      const r = await dapi<{ id: string; path: string }>('/api/study/path', { title: name, kind, ...(day ? { deadline: day } : {}) });
      close();
      await pollNow(); // the new path is in the dashboard data before its page is asked for
      show(pathHref(r.path).slice(1));
    } catch (x) {
      setErr((x as Error).message || t('That did not save. Try again.')); // the input is kept
      setSaving(false);
    }
  };

  return (
    <form className="st4-rv-in" onSubmit={(e) => void save(e)} noValidate>
      <div className="st4-rv-top">
        <Dialog.Title render={<h2 />} className="t-label st4-rv-t">{t('Start a path')}</Dialog.Title>
        <Dialog.Close className="st4-rv-x st4-np-x" aria-label={t('Close')}><X size={20} aria-hidden="true" /></Dialog.Close>
      </div>
      <div className="st4-np-body">
        <div className="st4-np-f">
          <label htmlFor="st4-np-name">{t('Name')}</label>
          <input
            id="st4-np-name" ref={field} className="st4-np-in" type="text" value={name} maxLength={120} autoComplete="off" required aria-required="true"
            aria-invalid={err ? true : undefined} aria-describedby={err ? ERR : undefined} data-user-content
            onChange={(e) => { setName(e.target.value.replace(/[\r\n]+/g, ' ')); setErr(''); }}
          />
        </div>
        <fieldset className="st4-np-f st4-np-kinds">
          <legend>{t('Kind')}</legend>
          {KINDS.map(([k, word]) => (
            <label key={k} className="st4-np-k"><input type="radio" name="st4-np-kind" value={k} checked={kind === k} onChange={() => setKind(k)} /><span>{word}</span></label>
          ))}
        </fieldset>
        <div className="st4-np-f">
          <label htmlFor="st4-np-day">{t('Goal date')} <span className="t-soft">{t('Optional')}</span></label>
          <input id="st4-np-day" className="st4-np-in" type="date" value={day} onChange={(e) => { setDay(e.target.value); setErr(''); }} />
        </div>
        {err && <p id={ERR} className="st4-rv-err" role="alert" data-user-content>{err}</p>}
      </div>
      <div className="st4-np-btns">
        <Btn variant="primary" type="submit" disabled={saving} aria-busy={saving || undefined}>{t('Start path')}</Btn>
        <Btn variant="secondary" onClick={() => { void copyText(prompt); close(); }}>{t('Copy a prompt instead')}</Btn>
      </div>
    </form>
  );
}

/** The dialog, mounted once on the Study page; the form inside is fresh on each open. */
export function NewPathDialog() {
  const { kind, prompt } = useStore(open);
  const close = () => open.set({ kind: null });
  return (
    <Dialog.Root open={kind !== null} onOpenChange={(o) => { if (!o) close(); }}>
      <Dialog.Portal>
        <Dialog.Backdrop className="scrim st4-rv-scrim" />
        <Dialog.Popup className="st4-rv st4-np" aria-modal="true" initialFocus={() => document.getElementById('st4-np-name')}>
          {kind && <Form first={kind} prompt={prompt} close={close} />}
        </Dialog.Popup>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
