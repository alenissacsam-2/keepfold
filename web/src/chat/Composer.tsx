import { ArrowDown, Paperclip, Square } from 'lucide-react';
import { useRef } from 'react';
import { post } from '../actions';
import Button from '../Button';
import { t, tn } from '../i18n';
import { useStore } from '../store';
import {
  attachFile, cs, fileAction, jumpToEnd, pk, pkClose, pkInput, pkKey, pkPick, send, sendOrStop, type ChatData, type FileLine,
} from './state';

/* The composer (INVENTORY R3): page and file lines as chips above the box, the box (Enter sends,
   Shift+Enter breaks the line, "#" lists pages), Attach, Send that becomes Stop, and the help line. */
function FileChip({ f }: { f: FileLine }) {
  const n = f.count.toLocaleString(); // the same grouping as before in English
  const cnt = f.unit === 'page' ? tn(f.count, '{n} page', '{n} pages', { n }) : f.unit === 'part' ? tn(f.count, '{n} part', '{n} parts', { n }) : `${n} ${f.unit}${f.count === 1 ? '' : 's'}`;
  const what = `${f.name}, ${cnt}` + (!f.cut ? ''
    : f.unit === 'page' ? ` ${t('(searched up to page {cut})', { cut: f.cut })}` : ` ${t('(the first {cut} are searched)', { cut: f.cut.toLocaleString() })}`)
    + (f.scan ? ` ${t('(read from a scan)')}` : '');
  return (
    <p className="chip-line">
      <span>{what}</span>{' '}
      {f.saved ? (
        <>
          <span>{`${t('Saved as {title}', { title: f.saved.title })} `}</span>
          <Button variant="quiet" onClick={() => post('/api/open', { what: 'page', path: f.saved!.path })}>
            {t('Open the page in Obsidian')}
          </Button>
        </>
      ) : <Button variant="quiet" onClick={() => fileAction('/api/chat/file/save', f.id)}>{t('Save to your brain')}</Button>}
      <Button variant="quiet" aria-label={t('Remove {name}', { name: f.name })} onClick={() => fileAction('/api/chat/file/remove', f.id)}>{t('Remove')}</Button>
    </p>
  );
}

export function Composer({ d }: { d: ChatData }) {
  const s = useStore(cs), p = useStore(pk);
  const ta = useRef<HTMLTextAreaElement>(null);
  const pick = useRef<HTMLInputElement>(null);
  const missing = d.missing || [];
  const open = p.rows.length > 0;
  const busy = !!s.busy;
  return (
    <div className="composer">
      {s.pill && (
        <Button variant="primary" className="new-text" onClick={jumpToEnd}>
          <ArrowDown size={16} strokeWidth={1.75} aria-hidden="true" />
          {t('New text')}
        </Button>
      )}
      <div id="chat-files" className="chips">
        {s.files.map((f) => <FileChip key={f.id} f={f} />)}
        {s.pages.map((pg) => (
          <p key={pg.id} className="chip-line">
            <span>{pg.title}</span>{' '}
            <Button variant="quiet" aria-label={t('Remove {name}', { name: pg.title })} onClick={() => cs.set({ pages: cs.get().pages.filter((x) => x !== pg) })}>{t('Remove')}</Button>
          </p>
        ))}
        {s.reading && <p className="help">{t('Reading {name}…', { name: s.reading })}</p>}
        {s.fileErr && <p className="help" role="alert">{s.fileErr}</p>}
      </div>
      <div className="crow">
        <textarea
          ref={ta}
          id="chat-input"
          rows={Math.min(6, Math.max(1, s.draft.split('\n').length))}
          value={s.draft}
          placeholder={t('Message Keepfold')}
          aria-label={t('Message')}
          spellCheck
          role="combobox"
          aria-autocomplete="list"
          aria-haspopup="listbox"
          aria-controls="chat-pk"
          aria-expanded={open}
          aria-activedescendant={open ? `chat-pk-${p.at}` : undefined}
          onChange={(e) => {
            cs.set({ draft: e.target.value });
            pkInput(e.target);
          }}
          onBlur={() => pkClose()}
          onKeyDown={(e) => {
            if (pkKey(e, e.currentTarget)) return;
            if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
              e.preventDefault();
              if (!cs.get().busy) void send();
            }
          }}
        />
        <Button className="icon-btn" aria-label={t('Attach a file')} onClick={() => pick.current?.click()}>
          <Paperclip size={18} strokeWidth={1.75} aria-hidden="true" />
        </Button>
        <Button id="chat-send" variant="primary" aria-label={busy ? t('Stop the answer') : undefined} onClick={sendOrStop}>
          {busy && <Square size={14} strokeWidth={1.75} fill="currentColor" aria-hidden="true" />}
          {busy ? t('Stop') : t('Send')}
        </Button>
        <input
          ref={pick}
          type="file"
          id="chat-file"
          accept=".pdf,.docx,.txt,.md"
          hidden
          onChange={(e) => {
            const f = e.target.files?.[0];
            e.target.value = '';
            void attachFile(f);
          }}
        />
        <ul id="chat-pk" className="pk-list" role="listbox" aria-label={t('Pages to attach')} hidden={!open}>
          {p.rows.map((r, i) => (
            <li
              key={r.id}
              id={`chat-pk-${i}`}
              role="option"
              className="pk-row"
              aria-selected={i === p.at}
              onMouseDown={(e) => e.preventDefault()} // the box keeps focus
              onClick={() => ta.current && pkPick(ta.current, i)}
            >
              <span className="pk-t">{r.title}</span>
              <span className="pk-k">{r.kind}</span>
            </li>
          ))}
        </ul>
      </div>
      <p className="help">
        {missing.length ? t('Runs on this computer. Nothing leaves it.')
          : d.loads ? t('Runs on this computer with {model}: LM Studio loads it into memory when you ask (turn it off on the Local model page). Nothing leaves it.', { model: d.loads })
            : t('Runs on this computer with {model}. Nothing leaves it.', { model: d.model || t('your local model') })}
      </p>
    </div>
  );
}
