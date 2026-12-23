import { useState } from 'react';
import { Panel, Empty, Button } from '../settings/ui';
import { Input, Row as SettingsRow } from '../kit';
import { t } from '../i18n';

/* About you, "How I work" (T8): per kind of task, the owner's tools list (a `## Tools` section of their own playbook) and what AI apps
   logged using for it. Playbook titles, task words and tool names are untrusted: they are set as text, never as markup. Every edit
   is the server's own write (`edit` posts it and puts the fresh rows in the cached About answer). */
type Seen = { name: string; uses: number; runs: number };
export type How = { id: string; title: string; task: string; page: boolean; runs: number; tools: string[]; seen: Seen[]; offer: string[] };
type Edit = (body: Record<string, string>, said: string) => Promise<boolean>;

const shown = (name: string) => name.replace(/^skill:/, ''); // a skill is the usual kind: only the others keep their prefix

function Kind({ k, edit }: { k: How; edit: Edit }) {
  const [name, setName] = useState('');
  const label = k.title || k.task;
  const add = async () => {
    if (name.trim() && await edit({ id: k.id, op: 'add', name }, t('Tool added.'))) setName('');
  };
  const lines = [
    !k.page ? t('No playbook covers this yet. Copy a starter playbook below to give it a tools list.') : !k.tools.length ? t('No tools are listed for this yet.') : '',
    k.seen.length ? t('Seen in past runs: {list}.', { list: k.seen.map((s) => t('{name} {uses} of {runs}', { name: shown(s.name), uses: s.uses, runs: s.runs })).join(', ') }) : '',
  ].filter(Boolean);
  return (
    <>
      <SettingsRow label={<b data-user-content>{label}</b>} detail={lines.length ? <>{lines.map((l) => <p key={l}>{l}</p>)}</> : undefined}
        actions={k.offer.length ? <Button variant="secondary" aria-label={t('Use these tools for {kind}', { kind: label })}
          onClick={() => edit({ id: k.id, op: 'confirm' }, t('Saved.'))}>{t('Use these tools')}</Button> : undefined} />
      {k.tools.map((tool) => (
        <SettingsRow key={tool} label={<span data-user-content>{shown(tool)}</span>}
          actions={<Button variant="quiet" aria-label={t('Remove {name} from {kind}', { name: shown(tool), kind: label })}
            onClick={() => edit({ id: k.id, op: 'remove', name: tool }, t('Tool removed.'))}>{t('Remove')}</Button>} />
      ))}
      {k.page && (
        <SettingsRow label={<Input className="st-in abt-in" type="text" value={name} maxLength={80} spellCheck={false} placeholder={t('Name a tool, like impeccable')}
          aria-label={t('Add a tool to {kind}', { kind: label })} onChange={(e) => setName(e.target.value)}
          onKeyDown={(e) => { if (e.key === 'Enter' && !e.nativeEvent.isComposing) { e.preventDefault(); void add(); } }} />}
        actions={<Button variant={name.trim() ? 'primary' : 'secondary'} aria-label={t('Add tool to {kind}', { kind: label })} onClick={add}>{t('Add tool')}</Button>} />
      )}
    </>
  );
}

export function HowIWork({ rows, edit }: { rows: How[]; edit: Edit }) {
  return (
    <Panel title={t('How I work')} id="about-how">
      {rows.length
        ? (
          <>
            <p className="abt-help">{t('Your list is what AI apps are told to reach for, in this order. Seen counts are only what they logged.')}</p>
            {rows.map((k) => <Kind key={k.id} k={k} edit={edit} />)}
          </>
        )
        : <Empty kind="first">{t('This fills in as your AI apps log the skills they use.')}</Empty>}
    </Panel>
  );
}
