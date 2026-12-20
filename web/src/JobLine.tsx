import { t } from './i18n';
import { jobWordText } from './job';
import { useEffect, useRef, type CSSProperties } from 'react';
import { CircleX } from 'lucide-react';
import { Btn, Icon } from './kit';
import { app } from './state';
import { cancelJob, jobs, stepText } from './job';
import { useStore } from './store';

// The job line (R18): sticky at the bottom of main, a live region that is always there and only
// visible while a job runs or just ended. Indeterminate: a sweeping 2 px bar (a static 30 % bar
// under reduced motion); stepped: the bar is scaleX(--f).
export default function JobLine() {
  const v = useStore(jobs).view;
  const gone = useStore(app).gone;
  const ref = useRef<HTMLDivElement>(null);
  // toasts sit above the line: tell the page its height
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const set = () => document.documentElement.style.setProperty('--job-h', v ? `${el.offsetHeight}px` : '0px');
    set();
    const ro = new ResizeObserver(set);
    ro.observe(el);
    return () => ro.disconnect();
  }, [v]);
  const j = v?.j;
  const p = j?.running ? j.progress : null;
  return (
    <div
      ref={ref}
      id="jobline"
      className="jobline"
      data-state={v ? v.kind : 'idle'}
      data-determinate={p ? '' : undefined}
      role="status"
      aria-live="polite"
      inert={!!gone}
      style={p ? ({ '--f': String(p.overall / 100) } as CSSProperties) : undefined}
    >
      <span id="job-name" className="job-name">
        {v?.kind === 'bad' && <Icon icon={CircleX} size={14} className="job-fail" />}
        {j ? (j.running ? j.name : t('{name}: {word}', { name: j.name, word: jobWordText(v.word) })) : t('Nothing running.')}
      </span>
      <span id="job-line" className="job-text">{p ? stepText(p) : j?.running ? j.line : ''}</span>
      <span id="job-time" className="job-time">{j ? t('{n} s', { n: Math.round(j.seconds) }) : ''}</span>
      <Btn sm id="job-cancel" hidden={!(j?.running && j.cancellable)} onClick={cancelJob}>{t('Cancel')}</Btn>
      {v?.kind === 'running' && <span className="job-bar" aria-hidden="true" />}
    </div>
  );
}
