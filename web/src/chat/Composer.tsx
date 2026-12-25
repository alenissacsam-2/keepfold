import { ArrowDown, ArrowUp, Hash, Paperclip, Square } from 'lucide-react';
import { useRef } from 'react';
import { post } from '../actions';
import { arriveAfterSwap } from '../motion';
import { Btn, Icon } from '../kit';
import { t, tn } from '../i18n';
import { useStore } from '../store';
import { KeyHint } from '../shell/Dock';
import {
  attachFile, cs, fileAction, jumpToEnd, pk, pkClose, pkInput, pkKey, pkPick, pkStart, send, sendOrStop, type FileLine,
} from './state';

/* The composer (INVENTORY R3): page and file lines as chips above the box, the box (Enter sends,
   Shift+Enter breaks the line, "#" lists pages), Attach, Send that becomes Stop, and the hint. */
const SOUND = { send: 'keep', stop: 'skip' }; // Stop is a refusal of the answer, not a keep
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
          <Btn variant="ghost" sm onClick={() => post('/api/open', { what: 'page', path: f.saved!.path })}>
            {t('Open the page in Obsidian')}
          </Btn>
        </>
      ) : <Btn variant="ghost" sm onClick={() => fileAction('/api/chat/file/save', f.id)}>{t('Save to your brain')}</Btn>}
      <Btn variant="ghost" sm aria-label={t('Remove {name}', { name: f.name })} onClick={() => fileAction('/api/chat/file/remove', f.id)}>{t('Remove')}</Btn>
    </p>
  );
}

// what is attached to the next message: files, referenced notes, a file being read, a file error
function AttachedChips({ s }: { s: ReturnType<typeof cs.get> }) {
  return (
    <div id="chat-files" className="chips">
      {s.files.map((f) => <FileChip key={f.id} f={f} />)}
      {s.pages.map((pg) => (
        <p key={pg.id} className="chip-line">
          <span>{pg.title}</span>{' '}
          <Btn variant="ghost" sm aria-label={t('Remove {name}', { name: pg.title })} onClick={() => cs.set({ pages: cs.get().pages.filter((x) => x !== pg) })}>{t('Remove')}</Btn>
        </p>
      ))}
      {s.reading && <p className="help">{t('Reading {name}…', { name: s.reading })}</p>}
      {s.fileErr && <p className="help" role="alert">{s.fileErr}</p>}
    </div>
  );
}

// the "#" list of notes to reference; the box keeps focus while one is picked
function PickList({ p, ta, open }: { p: ReturnType<typeof pk.get>; ta: React.RefObject<HTMLTextAreaElement | null>; open: boolean }) {
  return (
      <ul id="chat-pk" className="k-pop pk-list" role="listbox" aria-label={t('Pages to attach')} hidden={!open}>
        {p.rows.map((r, i) => (
          <li
            key={r.id}
            id={`chat-pk-${i}`}
            role="option"
            className="k-pop-item pk-row"
            aria-selected={i === p.at}
            data-highlighted={i === p.at ? '' : undefined}
            onMouseDown={(e) => e.preventDefault()} // the box keeps focus
            onClick={() => ta.current && pkPick(ta.current, i)}
          >
            <span className="pk-t">{r.title}</span>
            <span className="k-pop-extra pk-k">{r.kind}</span>
          </li>
        ))}
      </ul>
  );
}

export function Composer() {
  const s = useStore(cs), p = useStore(pk);
  const ta = useRef<HTMLTextAreaElement>(null);
  const pick = useRef<HTMLInputElement>(null);
  const open = p.rows.length > 0;
  const busy = !!s.busy;
  return (
    <div ref={arriveAfterSwap} className="composer ks-dock k-glass chat-dock" data-dock="">
      {s.pill && (
        <Btn variant="primary" sm className="new-text" onClick={jumpToEnd}>
          <Icon icon={ArrowDown} size={16} />
          {t('Jump to latest')}
        </Btn>
      )}
      <AttachedChips s={s} />
      <div className="crow">
        <button type="button" className="ks-plus" aria-label={t('Attach a file')} onClick={() => pick.current?.click()}>
          <Icon icon={Paperclip} size={20} />
        </button>
        <button type="button" id="chat-ref" className="ks-plus" aria-label={t('Reference a note')} aria-controls="chat-pk" onClick={() => ta.current && pkStart(ta.current)}>
          <Icon icon={Hash} size={20} />
        </button>
        <textarea
          ref={ta}
          id="chat-input"
          rows={Math.min(6, Math.max(1, s.draft.split('\n').length))}
          value={s.draft}
          placeholder={t('Ask your notes')}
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
        <KeyHint shift />
        <button type="button" id="chat-send" className="ks-send" aria-label={busy ? t('Stop the answer') : t('Send')} data-sound={busy ? SOUND.stop : SOUND.send} onClick={sendOrStop}>
          {busy ? <Icon icon={Square} size={16} className="chat-stop" /> : <Icon icon={ArrowUp} size={20} />}
        </button>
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
        <PickList p={p} ta={ta} open={open} />
      </div>
    </div>
  );
}
