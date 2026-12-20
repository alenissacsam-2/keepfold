import { Tile } from '../kit';
import './queue.css';
import './tonight.css';

/* What Needs you and the wrap-up draw while their first answer is on its way: matte tiles shaped like the page they become, one soft pulse. */
const Bar = ({ w, h = 14 }: { w: string; h?: number }) => <span className="rq-sk-bar" style={{ width: w, height: h }} />;

const Lines = ({ n }: { n: number }) => <>{Array.from({ length: n }, (_, i) => <Bar key={i} w={i % 2 ? '70%' : '90%'} />)}</>;

export const QueueSkeleton = () => (
  <div className="rq" aria-hidden="true">
    <div className="rq-main">
      <Tile className="rq-sk"><Bar w="6rem" h={12} /><Bar w="85%" h={22} /><Lines n={2} /><Bar w="12rem" h={44} /></Tile>
    </div>
    <Tile className="rq-sk"><Bar w="5rem" h={12} /><Lines n={4} /></Tile>
  </div>
);

export const WrapSkeleton = () => (
  <div className="wu" aria-hidden="true">
    <Tile className="rq-sk" data-wide=""><Bar w="5rem" h={20} /><Bar w="100%" h={56} /><Lines n={1} /></Tile>
    {[0, 1, 2, 3].map((i) => <Tile key={i} className="rq-sk"><Bar w="7rem" h={20} /><Lines n={3} /></Tile>)}
  </div>
);
