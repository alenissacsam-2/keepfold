// The torn-edge glyph: a failed state or an error, in ink, never red (red is not Keepfold's alarm).
export default function Torn({ size = 14 }: { size?: number }) {
  return (
    <svg className="torn" width={size} height={size} viewBox="0 0 14 14" aria-hidden="true" focusable="false">
      <path d="M2 1H9L7 4L10 6L7 9L9 12L8 13H2Z" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinejoin="round" />
    </svg>
  );
}
