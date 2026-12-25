// The export offer on Home: how a finished import job reads. Pure, so a unit test runs it in Node.

export type JobView = { running?: boolean; error?: string | null; result?: { ok?: boolean; error?: string; cancelled?: boolean; need?: string } | null };

/** What an import job's last look says. No job at all (it ended and was forgotten) counts as done; a cancelled or stopped one is not an import. */
export function importOutcome(job: JobView | null): 'done' | 'failed' {
  if (!job) return 'done';
  const r = job.result ?? {};
  return job.error || r.error || r.cancelled || r.need || r.ok === false ? 'failed' : 'done';
}
