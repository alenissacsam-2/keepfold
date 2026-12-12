// app.js daysAgo(ts, hours=true): under a day in hours, then days (today, yesterday, N days ago).
// Shared by Status's rows and the egress dialog's "Last run".
export function daysAgo(ts: string): string {
  const d = new Date(ts);
  if (isNaN(d.getTime())) return '';
  const hr = Math.floor((Date.now() - d.getTime()) / 36e5);
  if (hr < 24) return hr < 1 ? 'less than an hour ago' : `${hr} hour${hr === 1 ? '' : 's'} ago`;
  const n = Math.round((new Date().setHours(0, 0, 0, 0) - new Date(d).setHours(0, 0, 0, 0)) / 864e5);
  return n <= 0 ? 'today' : n === 1 ? 'yesterday' : `${n} days ago`;
}
