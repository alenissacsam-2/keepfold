import { t } from './i18n';
import { Card } from './screens/card';
import Button from './Button';
import { job } from './actions';
import CopyButton from './CopyButton';
import ExtLink from './ExtLink';
import SettingsRow from './SettingsRow';
import { jobFailed, jobWord, onJobEnd, type Job } from './job';
import { createStore, useStore } from './store';

/* "Last action: <job>": what the last job that belongs to a section said, drawn at the foot of that
   section (app.js outputs and outputBoard). A job that has its own result screen (the update check, the
   uninstall) is handled where it lives, so it is not kept here. resultNodes grows with the sections: this
   one draws a failure, a cancel, Git's admin offer, the search model need and the job's lines. */
type Out = { title: string; error: boolean; j: Job };
const outputs = createStore({ by: {} as Record<string, Out> });
const OWN = ['update', 'uninstall'];
onJobEnd.push((j) => {
  if (!j.section || OWN.includes(j.section)) return;
  outputs.set({ by: { ...outputs.get().by, [j.section]: { title: j.name, error: jobFailed(j), j } } });
});

export function LastAction({ section }: { section: string }) {
  const o = useStore(outputs).by[section];
  if (!o) return null;
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  const r = (o.j.result || {}) as any;
  return (
    <Card title={t('Last action: {title}', { title: o.title })} note={o.error ? t('failed') : jobWord(o.j).startsWith('stopped') ? t('stopped') : t('finished')}>
      {o.j.error && <SettingsRow label={t('Failed')} detail={o.j.error.split('\n').map((t, i) => <span key={i} className="block">{t}</span>)} />}
      {r.text && !o.j.error && !Array.isArray(r.lines) && <p className="pad">{r.text}</p>}
      {r.command && (
        <div className="cmd inset"><code>{r.command}</code><CopyButton text={() => r.command} fail="Copy failed; select the command and copy it." /></div>
      )}
      {r.cancelled && <SettingsRow label={t('Cancelled')} detail={t('Stopped before it finished; run it again any time.')} />}
      {r.admin && (
        <SettingsRow
          label={t('Install Git for everyone on this computer')}
          detail={r.admin}
          actions={<>
            <Button variant="primary" onClick={() => job('/api/setup/git', { scope: 'machine', from: o.j.section })}>{t('Install Git for all users (Windows will ask for admin permission)')}</Button>
            <ExtLink href={r.license}>{t('License')}</ExtLink>
          </>}
        />
      )}
      {r.need === 'embed' && (
        <SettingsRow label={t('Search model needed')} detail={r.lines?.[0]} actions={<Button variant="primary" onClick={() => job('/api/setup/embed', {})}>{t('Download the search model')}</Button>} />
      )}
      {r.need !== 'embed' && Array.isArray(r.lines) && r.lines.length > 0 && <pre className="out inset">{r.lines.join('\n')}</pre>}
    </Card>
  );
}
