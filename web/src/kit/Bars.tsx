/** A small bar chart, one lit bar. `values` are 0 to 100 (bar height in %); `lit` is the index of the bar that is drawn in ink (today); `tips` are the hover values; `counts` are the numbers written above the bars (a zero stays blank). */
export default function Bars({ values, lit, labels, label, tips, counts }: { values: number[]; lit?: number; labels?: string[]; label?: string; tips?: string[]; counts?: number[] }) {
  return (
    <div className="k-bars" role={label ? 'img' : undefined} aria-label={label} aria-hidden={label ? undefined : true}>
      {counts && <div className="k-bars-n t-data" translate="no">{counts.map((n, i) => <span key={i} data-lit={i === lit || undefined}>{n > 0 ? n : ''}</span>)}</div>}
      <div className="k-bars-row">
        {values.map((v, i) => <b key={i} data-lit={i === lit || undefined} data-zero={v <= 0 || undefined} title={tips?.[i]} style={{ height: `${Math.max(6, Math.min(100, v))}%` }} />)}
      </div>
      {labels && <div className="k-bars-days" translate="no">{labels.map((l, i) => <span key={i} data-lit={i === lit || undefined}>{l}</span>)}</div>}
    </div>
  );
}
