import type { LucideIcon } from 'lucide-react';

/** A lucide icon at the kit's size (18 px) and stroke (1.8). Decoration: the label beside it names the control. */
export default function Icon({ icon: I, size = 18, className }: { icon: LucideIcon; size?: number; className?: string }) {
  return <I className={className} size={size} strokeWidth={1.8} aria-hidden="true" focusable="false" />;
}
