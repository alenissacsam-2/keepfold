import { Cpu, Lock, Plus, Trash2 } from 'lucide-react';
import { Fragment, useEffect, useLayoutEffect, useRef, useState, type DragEvent, type KeyboardEvent, type ReactNode } from 'react';
import { daysAgo } from '../ago';
import { Bot, Failed, Missing, User } from '../chat/Message';
import { Composer } from '../chat/Composer';
import { modelPill, sourcesPill } from '../chat/honest';
import { Btn, HoldBtn, Icon, Pill, Select, Tile } from '../kit';
import Tip from '../Tip';
import { ChatSettings } from '../chat/Settings';
import {
  anchorSent, attachFile, cs, deleteChat, followEnd, onScroll, openChat, removeChat, send, stop, syncData, type ChatData, type ChatItem, type Msg, type Src,
} from '../chat/state';
import '../chat/chat.css';
import { useHtmlFlag } from '../hooks';
import { registerAction } from '../palette';
import { show } from '../route';
import type { Screen } from '../screens';
import { app } from '../state';
import { useStore } from '../store';
import { t } from '../i18n';

// Chat (INVENTORY R3): the chat list, one reading sheet, the composer, Chat settings. The state and
// the stream live in chat/state.tsx (an answer goes on while another section shows); this draws it.
const EXAMPLES = [t('What did I decide about the payments retry?'), t('Which papers did I read on contrastive learning?'), t('What did I read about binary search?'), t('Which sites did I visit yesterday?')];
// answered from Keepfold's own data, with no search model and no local model (chat.site_list, chat_study)
const DATA_EXAMPLES = [t('Which sites did I visit yesterday?'), t('What should I study today?'), t('What is due for review?'), t('Where am I weak?')];

// the palette's Chat actions (Supermemory parity 5): a fresh chat from anywhere
registerAction({ id: 'new-chat', verb: 'Chat', title: t('New chat'), keywords: 'ask question talk', run: () => { show('chat'); openChat(null); cs.set({ focus: true }); } });

const KIND_WORD: Record<string, string> = { note: t('Note'), chat: t('Saved chat'), browse: t('Browsing'), file: t('File') };
const hasFiles = (e: DragEvent) => [...(e.dataTransfer?.types ?? [])].includes('Files');

/** A picked example fills the box; the composer shows it once (a 300 ms ring) so the person knows to press Enter. */
function pulseComposer() {
  const dock = document.querySelector('.chat-dock');
  if (!dock) return;
  dock.removeAttribute('data-picked');
  void (dock as HTMLElement).offsetWidth; // restart the animation on a second pick
  dock.setAttribute('data-picked', '');
  dock.addEventListener('animationend', () => dock.removeAttribute('data-picked'), { once: true });
}

// the empty log: what to ask, from the examples that fit what the vault already holds
function EmptyChat({ missing }: { missing: string[] }) {
  return (
    <div className="chat-empty">
      <p>{t("Ask about anything you've saved or browsed.")}</p>
      {missing.length > 0 && <p>{t('Until then, Chat can still answer questions like these from what Keepfold already has:')}</p>}
      <Tile className="chat-starters">
        <div className="examples">
          {(missing.length ? DATA_EXAMPLES : EXAMPLES).map((x) => (
            <Btn key={x} onClick={() => { cs.set({ draft: x, focus: true }); pulseComposer(); }}>{x}</Btn>
          ))}
        </div>
      </Tile>
    </div>
  );
}

// the pages the last answer used
function UsedPages({ used }: { used: Src[] }) {
  return (
    <Tile as="section" className="chat-pages" id="chat-pages" tabIndex={-1} aria-label={t('Pages this answer used')}>
      <p className="label">{t('Pages this answer used')}</p>
      {used.map((u, i) => (
        <div key={i} className="cpage-row">
          <div className="h"><span className="num">{u.n ?? i + 1}</span>{u.title || u.path}</div>
          <div className="k">{[KIND_WORD[u.kind] || u.kind, u.day].filter(Boolean).join(', ')}</div>
        </div>
      ))}
    </Tile>
  );
}

// once a chat has an answer the missing board folds to one line
function MissingNote() {
  return (
    <p className="chat-note soft small">
      {t('Answers come from your lists until setup is done.')}{' '}
      <Btn variant="quiet-link" onClick={() => show('setup', true)}>{t('Set up')}</Btn>
    </p>
  );
}

// the side list of past chats; the card shows from the start, with a line inside when there are none
function PastChats({ chats, id }: { chats: ChatItem[]; id: string | null }) {
  return (
    <Tile as="section" className="chat-past" aria-label={t('Past chats')}>
      <p className="label">{t('Past chats')}</p>
      {!chats.length && <p className="soft small chat-past-none">{t('No chats yet. Ask something to start one.')}</p>}
      <ul className="chat-list" aria-label={t('Past chats')} hidden={!chats.length}>
        {chats.map((c) => (
          <li key={c.id} className={'chat-item' + (c.id === id ? ' on' : '')}>
            <button type="button" className="chat-open" aria-current={c.id === id ? 'true' : undefined} onClick={() => openChat(c.id)}>
              <span className="t">{c.title}</span>
              <span className="d">{daysAgo(c.updated)}</span>
            </button>
            <Tip label={t('Hold to delete')} side="bottom">
              <HoldBtn variant="ghost" className="chat-del" aria-label={t('Delete chat: {title}', { title: c.title })} onHold={() => void removeChat(c)} onOpen={() => deleteChat(c)}>
                <Trash2 size={16} strokeWidth={1.75} aria-hidden="true" />
              </HoldBtn>
            </Tip>
          </li>
        ))}
      </ul>
    </Tile>
  );
}

/** The page when no notes folder is set up yet. */
function noVault() {
  return (
    <Tile className="chat-missing">
      <div className="chat-miss">
        <div><strong>{t('No notes folder yet')}</strong><p className="soft">{t('Set one up first.')}</p></div>
        <Btn variant="primary" onClick={() => show('setup', true)}>{t('Open Setup')}</Btn>
      </div>
    </Tile>
  );
}

/** The bar over the chat: the model and sources pills, the chat picker, New chat and the settings. */
function chatBar(modelText: ReactNode, srcText: ReactNode, id: string | null, chats: ChatItem[]) {
  return (
    <div className="chat-bar">
      <Pill icon={Cpu} id="chat-model-pill">{modelText}</Pill>
      {srcText && <Pill id="chat-src-pill">{srcText}</Pill>}
      <span className="chat-gap" />
      <Select
        id="chat-pick" className="chat-pick" name={t('Chat')} value={id ?? ''} onChange={(v) => openChat(v || null)}
        groups={[{ items: [{ value: '', label: t('New chat') }, ...chats.map((c) => ({ value: c.id, label: `${c.title}, ${daysAgo(c.updated)}` }))] }]}
      />
      <Btn className="chat-new" sm onClick={() => openChat(null)}><Icon icon={Plus} size={16} />{t('New chat')}</Btn>
      <ChatSettings />
    </div>
  );
}

/** The side column: the pages the last answer used, the "nothing left this computer" note, and past chats. */
function chatSide(used: Src[] | null, lastBot: Msg | undefined, busy: boolean, chats: ChatItem[], id: string | null) {
  return (
    <aside className="chat-side" id="chat-side">
      {used && <UsedPages used={used} />}
      {lastBot?.quiet && !busy && (
        <Tile className="chat-priv" id="chat-quiet">
          <p><Icon icon={Lock} size={18} />{t('Nothing left this computer')}</p>
          <span className="soft">{lastBot.off ? t('No model ran; your notes stay here.') : t('The model runs here; your notes stay here.')}</span>
        </Tile>
      )}
      <PastChats chats={chats} id={id} />
    </aside>
  );
}

/** The box takes the cursor after a chat opens or an example is picked; the welcome guide's question is sent once. */
function useChatFocus(s: ReturnType<typeof cs.get>, d: ChatData) {
  useEffect(() => {
    if (!s.focus) return;
    cs.set({ focus: false });
    document.getElementById('chat-input')?.focus();
  }, [s.focus]);
  useEffect(() => {
    if (!s.ask || s.busy) return;
    if (!d.vault) return cs.set({ ask: '' });
    cs.set({ ask: '', draft: s.ask });
    void send();
  }, [s.ask, s.busy, d.vault]);
}

function Chat({ d }: { d: ChatData }) {
  useHtmlFlag('docked'); // shell.css: the page leaves room for the composer, which is the dock here
  const s = useStore(cs);
  const egress = useStore(app).egress;
  const [drop, setDrop] = useState(false);
  const was = useRef(false);
  useLayoutEffect(() => syncData(d), [d]); // before the first paint: no frame with an empty list
  useEffect(() => {
    addEventListener('scroll', onScroll, { passive: true });
    return () => removeEventListener('scroll', onScroll);
  }, []);
  useChatFocus(s, d);
  // a sent message goes to the top of the view; the page does not chase the answer (state.tsx)
  useLayoutEffect(() => {
    if (s.busy && !was.current) anchorSent();
    else if (s.busy || was.current) followEnd();
    was.current = !!s.busy;
  }, [s.tail, s.msgs.length, s.busy]);

  if (!d.vault) {
    return noVault();
  }
  const missing = d.missing || [];
  const chats = s.chats;
  const all = s.tail && !s.tail.fail ? [...s.msgs, s.tail.m] : s.msgs;
  const lastBot = [...all].reverse().find((m) => m.role === 'assistant');
  const used = lastBot?.sources?.length ? lastBot.sources : null;
  const modelText = modelPill(d, egress), srcText = sourcesPill(s.settings);
  const memAt = s.remembers > 0 ? Math.min(s.remembers, all.length) - 1 : -1;
  const esc = (e: KeyboardEvent) => {
    // Esc stops a streaming answer, like Stop; a popup or the "#" list that took the key leaves it alone
    if (e.key === 'Escape' && cs.get().busy && !e.defaultPrevented && e.currentTarget.contains(e.target as Node)) {
      e.preventDefault();
      stop();
    }
  };
  const over = (e: DragEvent) => {
    e.preventDefault(); // a file dropped here is attached
    if (hasFiles(e)) setDrop(true);
  };
  return (
    <div className="chat" onKeyDown={esc}>
      {chatBar(modelText, srcText, s.id, chats)}
      <div className="chat-main">
        {missing.length > 0 && (all.length ? <MissingNote /> : <Missing keys={missing} quiet={!!s.draft.trim()} why={d.llm_error ? t('The local model is not used: {why}', { why: d.llm_error }) : null} />)}
        <div
          className="chat-sheet"
          data-drop={drop}
          onDragEnter={over}
          onDragOver={over}
          onDragLeave={(e) => !e.currentTarget.contains(e.relatedTarget as Node | null) && setDrop(false)}
          onDrop={(e) => {
            e.preventDefault();
            setDrop(false);
            void attachFile(e.dataTransfer?.files[0]);
          }}
        >
          <div id="chat-log" className="chat-log" role="log" aria-live="polite" aria-label={t('Conversation')} aria-busy={!!s.busy}>
            {all.map((m, i) => (
              <Fragment key={i}>
                {m.role === 'user' ? <User m={m} /> : <Bot m={m} live={!!s.tail && !s.tail.fail && i === all.length - 1 && !m.done} />}
                {i === memAt && <div className="chat-mem">{t('The model remembers from here')}</div>}
              </Fragment>
            ))}
            {s.tail?.fail && <Failed fail={s.tail.fail} />}
            {!all.length && !s.tail && <EmptyChat missing={missing} />}
          </div>
          {drop && <p className="drop-line">{t('Drop to attach')}</p>}
        </div>
      </div>
      {chatSide(used, lastBot, !!s.busy, chats, s.id)}
      <Composer />
    </div>
  );
}

export const chatScreen: Screen = (d) => <Chat d={d} />;
