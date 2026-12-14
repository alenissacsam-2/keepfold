import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { Board } from '../../Board';
import Button from '../../Button';
import { toast } from '../../feedback';
import { t, tn, tr } from '../../i18n';
import { dapi } from '../api';
import { useStore } from '../../store';
import { clearLens, lens } from '../brainBus';
import BrainSlot from '../brain/Slot';
import { lensCount, setView } from '../brain/host';
import { route, show } from '../route';
import { BackBoard, ChatsBoard, FeedBoard, JournalBoard, LoopsBoard, PeopleBoard } from './Boards';
import ColdCheck from './Cold';
import { GetStarted, MorningCard, PickupCard, useLetter, usePickup, useTickAnnounce } from './Departures';
import ExamsBoard from './Exams';
import NextUp from './NextUp';
import QuickChat from './QuickChat';
import { CtxProvider, useCtx, useHome } from './ctx';
import { homeGroups, homeOrder, nextUpItems, pinFrom, ticksOf, type Group } from './model';
import { DashRow } from './ui';
import Hero from './Hero';
import { NewTodayDot } from '../paper';

// Which of the departure cards are up, newest first (a card that arrives goes on top).
function useNewestFirst(on: Record<string, boolean>): string[] {
  const order = useRef<string[]>([]);
  order.current = [...order.current.filter((k) => on[k]), ...Object.keys(on).filter((k) => on[k] && !order.current.includes(k))];
  return order.current.slice().reverse();
}

// Nothing planned and nothing ever checked: three first steps instead of "Done for today"; for someone
// who does not study, steps that fit everyone (shown until something is imported).
export function FirstRun({ id = 'first-run' }: { id?: string }) {
  const studies = useCtx().studies;
  const steps: [string, string, string | null][] = studies ? [
    [t('Add a test date'), t('Tell any Claude chat about a test and its date, or add one in assessments/.'), null],
    [t('Run /keepfold in Claude'), t('Your home card, what is due and what is waiting for you.'), '/keepfold'],
    [t('Import your notes or chats'), t('In the Keepfold app: Setup → Add your history. Or in a terminal: keepfold import <file>.'), null]] : [
    [t('Add your chats'), t('In the Keepfold app: Setup → Add your history. Your AI chats, notes and calendar become pages you can ask about.'), null],
    [t('Connect an AI app'), t('In the Keepfold app: Connect AI apps. Claude, ChatGPT, Codex or Cursor then know your preferences.'), null],
    [t('Ask Chat'), t("In the Keepfold app: Chat. Ask about anything you've saved."), null]];
  return (
    <Board id={id} title={t('Start here')}>
      {steps.map(([title, sub, prompt], i) => <DashRow key={i} title={title} sub={sub} prompt={prompt} left={<span className="code">{i + 1}</span>} />)}
    </Board>
  );
}

// The Focus Lens's note: which page is lit with its links, and a way to let go.
function LensBar() {
  const { id } = useStore(lens);
  const { n } = useStore(lensCount);
  const c = useCtx();
  if (!id) return null;
  return (
    <p className="lens-bar" id="lens-bar">
      <span className="lens-note">{tr('Focus: {page}, {pages}', { page: <b>{c.byId.get(id)?.title ?? id}</b>, pages: tn(n, '{n} linked page', '{n} linked pages') })}</span>
      <Button variant="quiet" onClick={() => clearLens()}>{t('Clear')}</Button>
    </p>
  );
}

// The brain board: the slot is the one engine host's place on Home (BrainSlot); the Brain tab has the other.
function BrainBoard() {
  const { home } = useCtx();
  const lobes = (home.clusters || []).filter((c) => ((c as { count?: number }).count ?? 0) > 0).length;
  return (
    <Board id="b-brain" title={t('Your brain')} note={t('{pages} pages in {topics}', { pages: home.pages.length.toLocaleString('en'), topics: tn(lobes, '{n} topic', '{n} topics') })}
      action={<Button onClick={() => { show('brain'); setView('3d'); }}>{t('Explore')}</Button>}>
      <BrainSlot where="home" />
      <LensBar />
    </Board>
  );
}

function HomeBody() {
  const c = useCtx(), h = c.home;
  const items = useMemo(() => nextUpItems(h, c.byId), [h, c.byId]);
  const [pin, setPin] = useState(() => pinFrom(h.home_layout));
  const [hidden, setHidden] = useState(!!h.first_run_hidden);
  const ticks = c.live && !hidden ? ticksOf(h) : null;
  useTickAnnounce(ticks);
  const started = !!ticks && !ticks.every(Boolean);
  const letter = useLetter(c.live);
  const [pickup, clearPickup] = usePickup(c.live);
  const [cold, setCold] = useState(false);
  // the lens belongs to Home: leaving it lets go
  const cur = useStore(route).current;
  useEffect(() => { if (cur !== 'home') clearLens(); }, [cur]);
  const closeCold = useCallback(() => {
    setCold(false);
    (document.getElementById('cold-open') ?? document.getElementById('h-home'))?.focus();
  }, []);
  const cards = useNewestFirst({ morning: !!letter, pickup: !!pickup, cold });
  const newToday = Array.isArray(h.today_ids) ? h.today_ids.length : 0;
  const firstRun = !started && (c.studies ? h.first_run : !h.imported) && !items.length;

  // the group boards, in their order, then which row each goes in (as Home always was)
  const boards: Record<Group, ReactNode> = { study: c.studies ? <ExamsBoard key="exams" /> : null, build: <LoopsBoard key="loops" />, research: <BackBoard key="back" /> };
  let g: ReactNode[] = homeGroups(h, pin, c.studies).map((k) => boards[k]).filter(Boolean);
  if (c.personal) g = c.live ? [<LoopsBoard key="loops" />, <PeopleBoard key="people" />, <JournalBoard key="journal" />] : [<LoopsBoard key="loops" />, <PeopleBoard key="people" />];
  const mid = !c.live ? null : c.personal ? <ChatsBoard key="chats" /> : g.length % 2 ? g.shift() : null;
  const cols = (n: number) => `home-row hr-${Math.min(Math.max(n, 1), 3)}`;
  const rowA = c.live ? [<FeedBoard key="feed" />, mid, <QuickChat key="chat" />].filter(Boolean) : g;
  const rowB = c.live ? g : [];

  const card: Record<string, ReactNode> = {
    morning: letter && <MorningCard key="morning" letter={letter} />,
    pickup: pickup && <PickupCard key="pickup" p={pickup} onGone={clearPickup} />,
    cold: cold && <ColdCheck key="cold" onClose={closeCold} />,
  };
  const departures = [started && <GetStarted key="start" ticks={ticks!} onHide={() => setHidden(true)} />, ...cards.map((k) => card[k])].filter(Boolean);

  return (
    <div className="home" id="home">
      <Hero name={h.owner?.name ?? ''} day={String(h.day || '')} />
      <p className="home-leave" id="home-leave">
        {t('Nothing leaves this computer unless you paste it into an AI app or one you connected asks Keepfold for it.')}
        {c.live && <> <a href="/manage#xray">{t('See what AI apps were told')}</a></>}
      </p>
      {newToday > 0 && <div className="home-new"><NewTodayDot>{tn(newToday, '{n} page saved today', '{n} pages saved today')}</NewTodayDot></div>}
      {departures.length > 0 && <div className="home-dep" id="departures">{departures}</div>}
      <div className="home-next">{firstRun ? <FirstRun /> : <NextUp items={items} coldOpen={cold} onCold={() => setCold(true)} />}</div>
      <div className="home-brain"><BrainBoard /></div>
      <div className={cols(rowA.length)} id="home-row-a">{rowA}</div>
      <div className={cols(rowB.length)} id="home-row-b" hidden={!rowB.length}>{rowB}</div>
      {c.live && !c.personal && (
        <div className="home-pin">
          <Button variant="quiet" onClick={async () => {
            try {
              const r = await dapi('/api/home/layout', { order: pin ? null : homeOrder(h, pin) });
              const next = pinFrom(r.home_layout);
              setPin(next);
              toast(next ? t('Home keeps this layout.') : t('Home orders its boards by itself again.'));
            } catch (e) { toast.error((e as Error).message); }
          }}>{pin ? t('Unpin layout') : t('Pin layout')}</Button>
        </div>
      )}
    </div>
  );
}

export default function Home() {
  const home = useHome();
  return home ? <CtxProvider home={home}><HomeBody /></CtxProvider> : null;
}
