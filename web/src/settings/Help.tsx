import { Collapsible } from '@base-ui/react/collapsible';
import { ChevronRight } from 'lucide-react';
import { useEffect, useState } from 'react';
import { api } from '../api';
import { Button } from './ui';
import { openWelcome } from '../setup/welcome';
import { t } from '../i18n';
import { registerAction } from '../palette';
import { show } from '../route';
import { createStore, useStore } from '../store';
import './settings.css';

/* The Help panel of Vault & Settings: the `keepfold` commands and the plain-words glossary, from the text Keepfold ships (the home
   answer's `help`, trusted files). It asks for them the first time it opens, never before. */
type Pair = [string, string];
type Help = { commands_md?: string | null; glossary_md?: string | null };

const clean = (s: string) => s.replace(/[`*]/g, '').trim();
/** The cells of a table row: split on the pipes that are not escaped, and an escaped pipe (`\|`) is one pipe in its cell. */
const cells = (line: string) => line.trim().replace(/^\|/, '').replace(/(?<!\\)\|$/, '').split(/(?<!\\)\|/).map((c) => c.replace(/\\\|/g, '|'));
/** `| \`cmd\` | what it does |` rows of the commands table. */
const commands = (md?: string | null): Pair[] =>
  (md ?? '').split('\n').flatMap((l) => {
    const c = cells(l), m = /^\s*`([^`]+)`\s*$/.exec(c[0] ?? '');
    return m && c.length >= 2 && /^\/?keepfold\b/.test(m[1]) ? [[m[1], clean(c[1])] as Pair] : [];
  });
/** `| term | meaning |` rows of the glossary table, without its header and rule. */
const glossary = (md?: string | null): Pair[] =>
  (md ?? '').split('\n').flatMap((l) => {
    const c = l.trim().startsWith('|') ? cells(l).map(clean) : [];
    return c.length >= 2 && c[0] && !/^[-: ]+$/.test(c[0]) && c[0].toLowerCase() !== 'term' ? [[c[0], c[1]] as Pair] : [];
  });

function List({ title, rows, code }: { title: string; rows: Pair[]; code?: boolean }) {
  if (!rows.length) return null;
  return (
    <section className="sh-help-list" aria-label={title}>
      <h3 className="t-label">{title}</h3>
      <dl>
        {rows.map(([k, v], i) => (
          <div key={i}>
            <dt data-user-content>{code ? <code>{k}</code> : k}</dt>
            <dd data-user-content>{v}</dd>
          </div>
        ))}
      </dl>
    </section>
  );
}

// Ctrl K: "Help" goes to the settings home with this panel open; "Show the welcome guide" opens the guide
const ui = createStore({ open: false });
registerAction({ id: 'go-help', verb: 'Go to', title: t('Help'), keywords: 'help commands glossary names guide', run: () => { ui.set({ open: true }); show('settings', true); } });
registerAction({ id: 'welcome-guide', verb: 'Open', title: t('Show the welcome guide'), keywords: 'help welcome guide tour', run: () => void openWelcome(1) });

export default function HelpPanel() {
  const [help, setHelp] = useState<Help | null | false>(null); // null: not asked yet; false: it did not answer
  const { open } = useStore(ui);
  useEffect(() => {
    if (open && help === null) api<{ help?: Help }>('/api/home', undefined, false, true).then((h) => setHelp(h.help ?? false), () => setHelp(false));
  }, [open, help]);
  const cmds = help ? commands(help.commands_md) : [], words = help ? glossary(help.glossary_md) : [];
  return (
    <Collapsible.Root className="k-tile st-panel" data-tone="card" id="settings-help" open={open} onOpenChange={(o) => ui.set({ open: o })}>
      <Collapsible.Trigger className="st-foldtrigger">
        <ChevronRight className="st-chev" size={16} strokeWidth={1.8} aria-hidden="true" />
        <span className="t-label">{t('Help')}</span>
        <span className="st-note">{t('Commands, and what the names mean')}</span>
      </Collapsible.Trigger>
      <Collapsible.Panel>
        <div className="sh-help">
          <p className="sh-help-guide"><Button id="help-welcome" onClick={() => openWelcome(1)}>{t('Show the welcome guide')}</Button></p>
          {help === null && <p className="soft" role="status">{t('Loading…')}</p>}
          {help === false && <p className="soft">{t('Not available in this version yet.')}</p>}
          <List title={t('Commands')} rows={cmds} code />
          <List title={t('The names, in plain words')} rows={words} />
        </div>
      </Collapsible.Panel>
    </Collapsible.Root>
  );
}
