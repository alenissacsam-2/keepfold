/** A progress ring, 0 to 100. `hot` is kept for callers and draws the same: ink on a 12% track, no ember. */
export default function Ring({ value, size = 38, hot, label }: { value: number; size?: number; hot?: boolean; label?: string }) {
  const v = Math.max(0, Math.min(100, value));
  return (
    <svg className="k-ring" data-hot={hot || undefined} width={size} height={size} viewBox="0 0 36 36" role={label ? 'img' : undefined} aria-label={label} aria-hidden={label ? undefined : true}>
      <circle cx="18" cy="18" r="14" fill="none" strokeWidth="4" className="k-ring-track" />
      <circle cx="18" cy="18" r="14" fill="none" strokeWidth="4" strokeLinecap="round" className="k-ring-arc" strokeDasharray={`${(v * 0.88).toFixed(1)} 88`} transform="rotate(-90 18 18)" />
    </svg>
  );
}
