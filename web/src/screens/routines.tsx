import { Row as SettingsRow, State } from '../kit';
import { Button, Empty, Panel } from '../settings/ui';
import { post } from '../actions';
import { toast } from '../feedback';
import { fmt, t, tn } from '../i18n';
import { putSection } from '../lifecycle';
import { moment } from './moment';

/* Settings > Routines: each timed rule of the app (keepfold.routines), with a switch, when it runs, its last and next run, and Test, which runs it
   once now. Only the owner sets a rule: the app has no tool an AI app could call for it. */
type Rule = { id: string; trigger: string; action: string; on: boolean; error?: string | null; ran?: string | null; ok: boolean; next?: string | null };
type Data = { routines: Rule[] };

// the rules the app starts with and the ones other parts add, by id, then by action; a rule the owner made shows its id
const BY_ID: Record<string, string> = { 'weekly-review': t('Weekly review'), night: t('Night passes'), backup: t('Backup'), heartbeat: t('Daily check'), sync: t('Sync with your devices') };
const BY_ACTION: Record<string, string> = { notify: t('Reminder'), remind: t('Reminders'), week: t('Weekly review'), night: t('Night passes'), import: t('Watched folders'), backup: t('Backup'), check: t('Daily check'), sync: t('Sync with your devices') };
const name = (r: Rule) => BY_ID[r.id] ?? BY_ACTION[r.action] ?? r.id;

const clock = (hm: string) => fmt.date(new Date(`2000-01-01T${hm}`), { hour: 'numeric', minute: '2-digit' });
const weekday = (d: string) => fmt.date(new Date(2024, 0, 1 + ['mon', 'tue', 'wed', 'thu', 'fri', 'sat', 'sun'].indexOf(d.toLowerCase())), { weekday: 'long' });

/** A trigger in words. The grammar is keepfold.routines' (daily, weekly, every, quiet, before); anything else shows as written. */
export function when(trigger: string): string {
  let m: RegExpExecArray | null;
  if ((m = /^daily (\d\d:\d\d)$/i.exec(trigger))) return t('Every day at {time}', { time: clock(m[1]) });
  if ((m = /^weekly (\w+) (\d\d:\d\d)$/i.exec(trigger))) return t('Every {day} at {time}', { day: weekday(m[1]), time: clock(m[2]) });
  if ((m = /^every (\d+)([hm])$/i.exec(trigger))) {
    const n = Number(m[1]);
    return m[2].toLowerCase() === 'h' ? (n === 1 ? t('Every hour') : tn(n, 'Every {n} hour', 'Every {n} hours')) : tn(n, 'Every {n} minute', 'Every {n} minutes');
  }
  if ((m = /^quiet (\d+)m$/i.exec(trigger))) return tn(Number(m[1]), 'After {n} minute without an AI app', 'After {n} minutes without an AI app');
  if ((m = /^before (\S+) (\d+)d$/i.exec(trigger))) return tn(Number(m[2]), '{n} day before “{what}”', '{n} days before “{what}”', { what: m[1] });
  return trigger;
}

const last = (r: Rule) => (!r.ran ? t('Not run yet') : r.ok ? t('Last run {time}', { time: moment(r.ran) }) : t('Last run {time}, it failed', { time: moment(r.ran) }));

function Routine({ r }: { r: Rule }) {
  const label = name(r);
  const set = async (on: boolean) => {
    const d = await post<Data>('/api/routines/set', { id: r.id, on });
    if (!d) return false; // the switch goes back; post() has said why
    putSection('routines', d);
    return undefined;
  };
  const test = async () => {
    const d = await post<{ ok: boolean }>('/api/routines/test', { id: r.id });
    if (d?.ok) toast.ok(t('Ran “{name}”.', { name: label }));
    else if (d) toast.error(t('“{name}” did not finish. Status shows why.', { name: label }));
  };
  return (
    <SettingsRow id={`rt-${r.id}`} label={label}
      check={r.error ? undefined : { checked: r.on, onChange: set, switch: true }}
      state={r.error ? <State s="warn" word={t('Ignored')} /> : undefined}
      detail={r.error ? `${when(r.trigger)}. ${r.error}` : `${when(r.trigger)}. ${last(r)}.`}
      value={r.on && r.next ? t('Next {time}', { time: moment(r.next) }) : r.error ? undefined : t('Off')}
      actions={r.error ? undefined : <Button onClick={test} aria-label={t('Test: {name}', { name: label })}>{t('Test')}</Button>} />
  );
}

function Routines({ d }: { d: Data }) {
  const on = d.routines.filter((r) => r.on && !r.error).length;
  return (
    <Panel title={t('Timed jobs')} id="rt-list" note={t('{n} on', { n: on })}>
      {d.routines.length === 0
        ? <Empty kind="none">{t('No routines yet. Run keepfold routines set in a terminal to add one.')}</Empty>
        : d.routines.map((r) => <Routine key={r.id} r={r} />)}
      <p className="help pad">{t('Test runs the job once now. It does not change its schedule.')}</p>
    </Panel>
  );
}

export const routinesScreen = (d: Data) => <Routines d={d} />;
