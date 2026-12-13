import { daysAgo as ago } from './ago';

// app.js daysAgo(ts, hours=true): under a day in hours, then days (today, yesterday, N days ago).
// Shared by Status's rows and the egress dialog's "Last run"; the one daysAgo is in ago.ts.
export const daysAgo = (ts: string): string => ago(ts, true);
