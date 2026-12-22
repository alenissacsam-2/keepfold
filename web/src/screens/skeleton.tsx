import { Bone, Tile } from '../kit';
import './queue.css';
import './tonight.css';

/* What a page draws while its first answer is on its way (kit Handoff shows it after 300 ms): matte tiles in the shape of the page they become,
   static bars (no shimmer). Each one keeps the real page's grid, so the content lands where the bars were and nothing jumps. */
const Lines = ({ n }: { n: number }) => <>{Array.from({ length: n }, (_, i) => <Bone key={i} w={i % 2 ? '70%' : '90%'} />)}</>;

/** Needs you: the real page's shape, a position line, the card (kind, title, two lines, three answers) and the "Up next" list beside it. */
export const QueueSkeleton = () => (
  <div className="rq" aria-hidden="true">
    <div className="rq-main">
      <p className="rq-pos"><Bone w="5rem" h={12} /><Bone w="3rem" h={12} /></p>
      <Tile className="rq-sk"><Bone w="6rem" h={12} /><Bone w="85%" h={22} /><Lines n={2} /><div className="rq-sk-acts"><Bone w="7rem" h={44} r={22} /><Bone w="7rem" h={44} r={22} /><Bone w="5rem" h={44} r={22} /></div></Tile>
    </div>
    <Tile className="rq-next rq-sk"><Bone w="5rem" h={12} />{[0, 1, 2].map((i) => <Bone key={i} h={36} />)}</Tile>
  </div>
);

export const WrapSkeleton = () => (
  <div className="wu" aria-hidden="true">
    <Tile className="rq-sk" data-wide=""><Bone w="5rem" h={20} /><Bone h={56} /><Lines n={1} /></Tile>
    {[0, 1, 2, 3].map((i) => <Tile key={i} className="rq-sk"><Bone w="7rem" h={20} /><Lines n={3} /></Tile>)}
  </div>
);

/** Chat: the bar (two facts, the buttons), a setup card with the example prompts, the past-chats column. */
export const ChatSkeleton = () => (
  <div className="chat" aria-hidden="true">
    <div className="chat-bar"><Bone w="9rem" h={20} /><Bone w="12rem" h={20} /><span className="chat-gap" /><Bone w="7rem" h={32} r={16} /><Bone w="8.5rem" h={32} r={16} /></div>
    <div className="chat-main">
      <Tile className="rq-sk"><Bone w="40%" h={22} /><Lines n={2} /><Bone w="10rem" h={40} r={20} /></Tile>
      <div className="rq-sk" style={{ marginTop: 16 }}>{[0, 1, 2].map((i) => <Bone key={i} h={56} r="calc(20px * var(--brm))" />)}</div>
    </div>
    <aside className="chat-side"><Tile className="rq-sk"><Bone w="6rem" h={16} /><Lines n={3} /></Tile></aside>
  </div>
);

/** Status: one board of rows, each a state word and a name. */
export const StatusSkeleton = () => (
  <div className="st-skel" aria-hidden="true">
    <Tile as="section" className="st-panel">
      <div className="st-head"><Bone w="9rem" h={20} /></div>
      {Array.from({ length: 6 }, (_, r) => (
        <div className="kr-row" key={r}>
          <div className="kr-head"><Bone w="84px" /><Bone w={r % 2 ? '30%' : '44%'} /></div>
          <div className="kr-side"><Bone w="5rem" h={32} r={16} /></div>
        </div>
      ))}
    </Tile>
  </div>
);
