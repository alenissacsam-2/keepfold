import { Check, Circle, CircleX, TriangleAlert, type LucideIcon } from 'lucide-react';
import Icon from './Icon';

const ICON: Record<'ok' | 'off' | 'warn' | 'bad', LucideIcon> = { ok: Check, off: Circle, warn: TriangleAlert, bad: CircleX };

/** A status: a 14 px icon and a word in soft ink, never a bordered pill (a border means "you can click this"). Failed is the one in full ink. For a learning state use State. */
export default function Status({ s, word }: { s: keyof typeof ICON; word: string }) {
  return <span className="k-status" data-s={s}><Icon icon={ICON[s]} size={14} />{word}</span>;
}
