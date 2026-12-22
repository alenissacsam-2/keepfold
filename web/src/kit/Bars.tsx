import Tip from '../Tip';

/** A small bar chart, one lit bar. `values` are 0 to 100 (bar height in %); `lit` is the index of the bar that is drawn in ink (today); `tips` are the hover values; `counts` writes each non-zero value above its bar (12 px, the chart's label already names every one for a screen reader). */
export default function Bars({ values, lit, labels, label, tips, counts }: { values: number[]; lit?: number; labels?: string[]; label?: string; tips?: string[]; counts?: number[] }) {
  return (
    <div className="k-bars" role={label ? 'img' : undefined} aria-label={label} aria-hidden={label ? undefined : true} data-counts={counts ? '' : undefined}>
      <div className="k-bars-row">
        {values.map((v, i) => {
          const bar = <b key={i} data-lit={i === lit || undefined} data-zero={v <= 0 || undefined} style={{ height: `${Math.max(6, Math.min(100, v))}%` }}>{counts && counts[i] > 0 && <i className="k-bars-n" aria-hidden="true">{counts[i]}</i>}</b>;
          return tips?.[i] ? <Tip key={i} label={tips[i]} side="top">{bar}</Tip> : bar;
        })}
      </div>
      {labels && <div className="k-bars-days" translate="no">{labels.map((l, i) => <span key={i} data-lit={i === lit || undefined}>{l}</span>)}</div>}
    </div>
  );
}
