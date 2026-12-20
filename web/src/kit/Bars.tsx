/** A small bar chart, one lit bar. `values` are 0 to 100 (bar height in %); `lit` is the index of the bar that glows. */
export default function Bars({ values, lit, labels, label }: { values: number[]; lit?: number; labels?: string[]; label?: string }) {
  return (
    <div className="k-bars" role={label ? 'img' : undefined} aria-label={label} aria-hidden={label ? undefined : true}>
      <div className="k-bars-row">
        {values.map((v, i) => <b key={i} data-lit={i === lit || undefined} style={{ height: `${Math.max(6, Math.min(100, v))}%` }} />)}
      </div>
      {labels && <div className="k-bars-days" translate="no">{labels.map((l, i) => <span key={i} data-lit={i === lit || undefined}>{l}</span>)}</div>}
    </div>
  );
}
