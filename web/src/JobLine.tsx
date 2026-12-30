import { t } from './i18n';
import { jobLabel } from './jobnames';
import { jobWordText } from './job';
import { useEffect, useRef, useState, type CSSProperties } from 'react';
import { CircleX, X } from 'lucide-react';
import { Btn, Icon } from './kit';
import { DUR } from './motion';
import { app } from './state';
import { cancelJob, jobs, stepText } from './job';
import { useStore } from './store';

// The job line (R18): sticky at the bottom of main, a live region that is always there and only
// visible while a job runs or just ended. Indeterminate: a sweeping 2 px bar (a static 30 % bar
// under reduced motion); stepped: the bar is scaleX(--f).
export default function JobLine() {
  const live = useStore(jobs).view;
  const gone = useStore(app).gone;
  const ref = useRef<HTMLDivElement>(null);
  // the line leaves by sliding down (--dur-toast-out) before it goes idle: `shown` keeps its last view on screen until then. It is set while rendering, so no
  // frame sits between the job ending and the exit with the line idle (a collapsed line that then pops back in and slides in again)
  const [shown, setShown] = useState(live);
  if (live && live !== shown) setShown(live);
  useEffect(() => {
    if (live || !shown) return;
    const id = setTimeout(() => setShown(null), DUR.toastOut);
    return () => clearTimeout(id);
  }, [live, shown]);
  const v = live ?? shown;
  // toasts sit above the line: tell the page its height (0 at once when it starts to leave, so they move down with it)
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const set = () => document.documentElement.style.setProperty('--job-h', live ? `${el.offsetHeight}px` : '0px');
    set();
    const ro = new ResizeObserver(set);
    ro.observe(el);
    return () => ro.disconnect();
  }, [live]);
  const j = v?.j;
  const p = j?.running ? j.progress : null;
  return (
    <div
      ref={ref}
      id="jobline"
      className="jobline"
      data-state={v ? v.kind : 'idle'}
      data-determinate={p ? '' : undefined}
      data-leaving={!live && v ? '' : undefined}
      role="status"
      aria-live="polite"
      inert={!!gone}
      style={p ? ({ '--f': String(p.overall / 100) } as CSSProperties) : undefined}
    >
      <span id="job-name" className="job-name">
        {v?.kind === 'bad' && <Icon icon={CircleX} size={14} className="job-fail" />}
        {j ? (j.running ? jobLabel(j.name) : t('{name}: {word}', { name: jobLabel(j.name), word: jobWordText(v.word) })) : t('Nothing running.')}
      </span>
      <span id="job-line" className="job-text" title={p ? stepText(p) : j?.running ? j.line : undefined}>{p ? stepText(p) : j?.running ? j.line : ''}</span>
      <span id="job-time" className="job-time">{j ? t('{n} s', { n: Math.round(j.seconds) }) : ''}</span>
      <Btn sm id="job-cancel" hidden={!(j?.running && j.cancellable)} onClick={cancelJob}><Icon icon={X} size={14} className="job-cancel-x" /><span className="job-cancel-label">{t('Cancel')}</span></Btn>
      {v?.kind === 'running' && <span className="job-bar" aria-hidden="true" />}
    </div>
  );
}
