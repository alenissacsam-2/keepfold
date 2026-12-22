import { useEffect, useRef, useState, type ReactNode } from 'react';

/** One static bar of a skeleton: a tinted block the size of the words or control it stands for. Decoration (the skeleton is aria-hidden). */
export const Bone = ({ w = '100%', h = 14, r }: { w?: string | number; h?: number | string; r?: number | string }) => <span className="k-bone" style={{ width: w, height: h, borderRadius: r }} />;

const DELAY = 300; // show nothing for this long: a local load is usually faster, and the shell is enough
const MIN = 300; // once shown, keep the skeleton at least this long
type Stage = 'wait' | 'skel' | 'fade' | 'live';

/** Loading in three beats: nothing for 300 ms, then `skeleton` for at least 300 ms, then the content fades in over the fading skeleton (180 ms, opacity only).
 *  If `ready` comes first, the content shows at once with no fade. Reduced motion keeps the fade (opacity is not movement). */
export default function Handoff({ ready, skeleton, children }: { ready: boolean; skeleton: ReactNode; children: ReactNode }) {
  const [stage, setStage] = useState<Stage>(ready ? 'live' : 'wait');
  const since = useRef(0);
  useEffect(() => {
    let id = 0;
    if (stage === 'wait') {
      if (ready) setStage('live');
      else id = window.setTimeout(() => { since.current = performance.now(); setStage('skel'); }, DELAY);
    } else if (stage === 'skel' && ready) id = window.setTimeout(() => setStage('fade'), Math.max(0, MIN - (performance.now() - since.current)));
    else if (stage === 'fade') id = window.setTimeout(() => setStage('live'), 180);
    return () => clearTimeout(id);
  }, [stage, ready]);
  const old = stage === 'fade' ? 'k-hand-old' : undefined;
  if (stage === 'live') return <>{children}</>;
  if (stage === 'wait') return null;
  return (
    <div className="k-hand" data-stage={stage}>
      {stage === 'fade' ? <div className="k-hand-new">{children}</div> : null}
      <div className={old} aria-hidden="true">{skeleton}</div>
    </div>
  );
}
