/* Pieces Setup and the welcome guide share (S-4): the words both screens say, Connect's plan then confirm, the file list
   in that confirm, the Claude Desktop steps, a link that goes to another section, a picker. Words are today's (app.js). */
import { Select } from '@base-ui/react/select';
import { Check, ChevronDown } from 'lucide-react';
import type { ReactNode } from 'react';
import CopyButton from '../CopyButton';
import ExtLink from '../ExtLink';
import Torn from '../Torn';
import { post } from '../actions';
import { confirmDialog, toast } from '../feedback';
import { t } from '../i18n';
import { show } from '../route';

export const gb = (b?: number | null) => (b ? `${(b / 1e9).toFixed(1)} GB` : '');
// a runner's state, the same words here and on the Local model page (wizard.runner_state)
export const RSTATE: Record<string, string> = { running: t('running'), stopped: t('installed, not running'), not_installed: t('not installed') };
export const RUNNER: Record<string, string> = { ollama: 'Ollama', lmstudio: 'LM Studio' };
export const LARGER = t('Larger: slower to download and needs a strong laptop (16 GB RAM with 8 GB free, or 8 GB of graphics memory)');
export const AUDIENCE: Record<string, string> = { skip: t("Don't save"), local: t('Local AI only'), cloud: t('Cloud AI apps can read') };
export const SKILL_HOW = t('Skills cannot be installed by file. In Claude Desktop, open Settings → Capabilities. First turn on Code execution and file creation on that page, then upload this zip under Skills; /keepfold then works in Chat.');
export const RESTART_DESKTOP = t('Claude Desktop loads Keepfold only when it starts, and closing its window does not stop it: right-click the Claude icon near the clock (the tray; on a Mac, the menu bar), choose Quit, then open Claude again.');
export const COPY_FAIL = t('Copy failed; the text is in docs/CONNECT.md, and `keepfold setup` prints it.');
export const cap = (s: string) => s.charAt(0).toUpperCase() + s.slice(1);

/** A link to another section: a real anchor (opens in a new tab with a modifier), moving focus to that section's h1 on a plain click. */
export function NavLink({ to, children, variant = 'secondary', name, after }: { to: string; children: ReactNode; variant?: 'primary' | 'secondary' | 'quiet'; name?: string; after?: () => void }) {
  return (
    <a className={`btn btn-${variant}`} href={`#${to}`} aria-label={name} onClick={(e) => {
      if (e.metaKey || e.ctrlKey || e.shiftKey || e.button !== 0) return;
      e.preventDefault();
      after?.();
      show(to, true);
    }}>{children}</a>
  );
}

/** A glyph for "done": the filled shape of S-1's states, drawn at 14 px. */
export const Filled = ({ size = 14 }: { size?: number }) => (
  <svg className="glyph" width={size} height={size} viewBox="0 0 12 12" aria-hidden="true" focusable="false">
    <circle cx="6" cy="6" r="4.5" fill="none" stroke="currentColor" strokeWidth="1.5" />
    <circle cx="6" cy="6" r="2.8" fill="currentColor" />
  </svg>
);

/* ---- Connect's plan, then the confirm that lists the exact files, then the caller's job ---- */
const OPS: Record<string, string> = { add: t('Add'), update: t('Update'), remove: t('Remove'), ran: t('Ran'), error: t('Error'), none: '' };
export type Change = { change: string; label?: string; file?: string; detail?: string };
export function ChangeList({ rows }: { rows: Change[] }) {
  return (
    <ul className="chg-list" tabIndex={0} aria-label={t('Files that change')}>
      {rows.map((r, i) => (
        <li key={i} className="chg">
          <span className="chg-op">{r.change === 'error' && <Torn />}{OPS[r.change] ?? r.change}</span>
          {r.label && <strong>{r.label}</strong>}
          {r.file && <code className="chg-f">{r.file}</code>}
          {r.detail && <span className="soft">{r.detail}</span>}
        </li>
      ))}
    </ul>
  );
}
export function confirmChanges(rows: Change[], ok: () => unknown) {
  confirmDialog({
    title: t('Apply these changes?'), ok: t('Apply'), run: ok,
    body: <><p className="soft">{t('Keepfold will change these files, backing each one up first:')}</p><ChangeList rows={rows} /></>,
  });
}
/** POST /api/connect/plan {want}; nothing to change says so, else the confirm, then `apply` (a job). */
export async function planThenApply(want: Record<string, boolean>, apply: () => unknown) {
  const p = await post<{ rows?: Change[] }>('/api/connect/plan', { want });
  if (!p) return;
  if (!p.rows?.length) { toast(t('Nothing to change.')); return; }
  confirmChanges(p.rows, apply);
}

/** /api/setup as the screens read it. A partial or empty answer (an older app, a stub) gets the empty shape here, once, where the data enters; the screens then read arrays and objects without a guard. */
// eslint-disable-next-line @typescript-eslint/no-explicit-any
export function shape(d: any): any {
  const x = d && typeof d === 'object' ? d : {};
  return {
    ...x,
    vault: { done: false, ...(x.vault ?? {}) }, connect: x.connect ?? [], embed: { done: false, presets: [], ...(x.embed ?? {}) },
    model: { options: [], installed: [], ...(x.model ?? {}) }, runner: { ollama: {}, lmstudio: {}, ...(x.runner ?? {}) },
    history: x.history ?? { available: false, sources: [] }, imports: x.imports ?? {}, guides: { chatgpt: {}, claude: {}, gemini: {}, ...(x.guides ?? {}) }, test: x.test ?? {},
    first_prompts: x.first_prompts ?? [], intent: { picks: [], follow: [], ...(x.intent ?? {}) }, order: x.order ?? ['vault', 'connect', 'embed', 'history', 'llm'],
  };
}

/** WAVE-B 19: once Claude Desktop is connected, the two steps Keepfold cannot do for it, and the tip.
    Used by the welcome guide's Connect step and Setup's Connect and Try it steps (/api/setup's `claude`). */
// eslint-disable-next-line @typescript-eslint/no-explicit-any
export function ClaudeSteps({ d }: { d: any }) {
  const c = d.claude;
  if (!c || !d.connect.some((t: { id: string; connected: boolean }) => t.id === 'claude-desktop' && t.connected)) return null;
  return (
    <div className="pad csteps">
      <ol className="how">
        <li>
          <strong>{t('Claude Desktop instructions')}</strong>
          <span className="block soft">{c.paste}</span>
          <CopyButton text={() => c.instructions} label={t('Copy instructions')} fail={COPY_FAIL} />
        </li>
        <li>
          <strong>{t('Claude Desktop skill')}</strong>
          <span className="block soft">{SKILL_HOW}</span>
          <ExtLink href={c.skill_url} name={t('Download keepfold-skill.zip, opens a website')}>{t('Download keepfold-skill.zip')}</ExtLink>
        </li>
      </ol>
      <p className="help">{t('When Claude asks before a Keepfold tool call, choose Always allow, or saving stops at every prompt.')}</p>
    </div>
  );
}

/* ---- one Select (Base UI): the id goes on the trigger, which says `name` ---- */
export type Opt = { value: string; label: string };
export function Pick({ id, name, value, onChange, options }: { id: string; name: string; value: string; onChange: (v: string) => void; options: Opt[] }) {
  return (
    <Select.Root value={value} items={options} onValueChange={(v) => onChange(v as string)}>
      <Select.Trigger id={id} className="select" aria-label={name}>
        <Select.Value />
        <Select.Icon><ChevronDown size={16} strokeWidth={1.75} aria-hidden="true" /></Select.Icon>
      </Select.Trigger>
      <Select.Portal>
        <Select.Positioner className="select-pos" sideOffset={4} alignItemWithTrigger={false}>
          <Select.Popup className="select-popup">
            <Select.List>
              {options.map((o) => (
                <Select.Item key={o.value} value={o.value} className="select-item" data-opt={o.value}>
                  <Select.ItemIndicator className="select-check"><Check size={14} strokeWidth={2} aria-hidden="true" /></Select.ItemIndicator>
                  <Select.ItemText>{o.label}</Select.ItemText>
                </Select.Item>
              ))}
            </Select.List>
          </Select.Popup>
        </Select.Positioner>
      </Select.Portal>
    </Select.Root>
  );
}

/** A labelled field with its help line: the label is visible, the control is the child. */
export function Field({ id, label, help, children }: { id: string; label: string; help?: ReactNode; children: ReactNode }) {
  return (
    <div className="fld">
      <label htmlFor={id}>{label}</label>
      <div className="fld-row">{children}</div>
      {help && <p className="help">{help}</p>}
    </div>
  );
}
export const TextInput = (p: React.InputHTMLAttributes<HTMLInputElement>) => <input type="text" spellCheck={false} autoComplete="off" {...p} className={'field-in wide ' + (p.className ?? '')} />;
