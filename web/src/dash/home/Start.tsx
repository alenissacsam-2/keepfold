import { Btn, Tile } from '../../kit';
import { t } from '../../i18n';
import { useCtx } from './ctx';
import { doneOf, stepsLeft, type StepId } from './firstSteps';

// the first button is the one filled one; its row's title describes every button (its own label is short)
const variantOf = (i: number) => (i === 0 ? 'primary' : 'secondary');
const titleId = (i: number) => 'start-s' + i;

type Step = { title: string; sub: string; go: string; href: string };

/** The steps still to do (firstSteps.ts): none once the owner hid the strip. Each leaves as its own work is done. */
export function useStepsLeft(): StepId[] {
  const { home, studies } = useCtx();
  return home.first_run_hidden === true ? [] : stepsLeft(studies, doneOf(home));
}

// The terminal way, one quiet disclosure: under the steps, or alone as a row once the page holds real content.
function CommandLine({ quiet }: { quiet?: boolean }) {
  return (
    <details className="hm-cli" data-quiet={quiet || undefined}>
      <summary>{t('Use the command line')}</summary>
      <p className="hm-when">{t('In Claude, type /keepfold to see what is due. In a terminal, keepfold import <file> adds your notes or chats.')}</p>
    </details>
  );
}

// Start here: the first steps for a vault with nothing to show yet (nothing planned and nothing ever checked, or nothing imported). Each is a row with its own button, and a row
// leaves when its step is done. The first button is the page's one filled one (Due's is hidden while nothing is due). A snapshot has no app to go to, so its rows have no button.
// The terminal way is one quiet disclosure under the rows.
export default function Start({ quiet, left }: { quiet?: boolean; left?: StepId[] }) {
  const { live } = useCtx();
  if (quiet || !left?.length) return <CommandLine quiet />;
  const rows: Record<StepId, Step> = {
    plan: { title: t('Add a study plan'), sub: t('Pick a starter plan, or tell Keepfold your next test.'), go: t('Pick a plan'), href: '#about' },
    connect: { title: t('Connect an AI app'), sub: t('Claude, ChatGPT, Codex and Cursor then know your preferences.'), go: t('Connect'), href: '#connect' },
    import: { title: t('Add your history'), sub: t('Your AI chats, notes and calendar become pages you can ask about.'), go: t('Add history'), href: '#setup' },
    ask: { title: t('Ask about what you have saved'), sub: t('Chat answers from your notes, chats and files.'), go: t('Ask Chat'), href: '#chat' },
  };
  const steps = left.map((id) => rows[id]);
  return (
    <Tile as="section" className="hm-start" aria-labelledby="start-h">
      <h2 id="start-h" className="t-title">{t('Start here')}</h2>
      <ol>
        {steps.map((s, i) => (
          <li key={s.href}>
            <span className="hm-num t-data" aria-hidden="true">{i + 1}</span>
            <div><p id={titleId(i)} className="hm-step">{s.title}</p><p className="hm-when">{s.sub}</p></div>
            {live && <Btn sm variant={variantOf(i)} className="hm-go" href={s.href} aria-describedby={titleId(i)}>{s.go}</Btn>}
          </li>
        ))}
      </ol>
      <CommandLine />
    </Tile>
  );
}
