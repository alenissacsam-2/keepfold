/* DateLabel: a date or a time said in words ("3 days ago", "12 Dec") as plain quiet text: 12 to 14 px, weight 560, tabular
   numbers, --text-3 (base.css). The exact local time is its Tip, on hover and on keyboard focus (a native title is late and hover-only).
   No stamp, no rotation, no ink.

   Props:
     ts     the ISO time; "" or a bad date draws nothing
     words  what to say (default daysAgo(ts)) */
import Tip from './Tip';
import { daysAgo } from './time';

export default function DateLabel({ ts, words }: { ts: string; words?: string }) {
  const d = new Date(ts);
  if (isNaN(d.getTime())) return null;
  return <Tip label={d.toLocaleString()} side="top"><span className="date-label" tabIndex={0}>{words ?? daysAgo(ts)}</span></Tip>;
}
