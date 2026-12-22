import { Bone, Tile } from '../kit';
import './settings.css';

// The first answer of a settings page is on its way: three tiles shaped like what comes, bars the width of the words (decoration only).
export default function PageSkeleton() {
  return (
    <div className="st-skel" aria-hidden="true">
      {[3, 2, 2].map((rows, i) => (
        <Tile as="section" key={i} className="st-panel">
          <div className="st-head"><Bone w="9rem" h={20} /></div>
          {Array.from({ length: rows }, (_, r) => (
            <div className="kr-row" key={r}>
              <div className="kr-head"><Bone w={r % 2 ? '40%' : '56%'} /></div>
              <div className="kr-detail"><Bone w={r % 2 ? '66%' : '32%'} h={11} /></div>
              <div className="kr-side"><Bone w="5rem" h={32} r={16} /></div>
            </div>
          ))}
        </Tile>
      ))}
    </div>
  );
}
