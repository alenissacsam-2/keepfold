import { Btn, Tile } from '../../kit';
import { t } from '../../i18n';
import { useCtx } from './ctx';

// the first button is the one filled one; its row's title describes every button (its own label is short)
const variantOf = (i: number) => (i === 0 ? 'primary' : 'secondary');
const titleId = (i: number) => 'start-s' + i;

type Step = { title: string; sub: string; go: string; href?: string; onGo?: () => void };

// "Add a test": the dock is where a test is told to Keepfold, so the button points the box at an example line and puts the cursor in it (HomeDock.tsx listens).
// A phone has no dock: Chat takes the line there.
function askDock() {
  if (!document.querySelector('.ks-dock-input')) { location.assign('/manage#chat'); return; }
  document.dispatchEvent(new CustomEvent('kf:dock-hint', { detail: t('Tell Keepfold: DSA exam on 14 Dec') }));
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

// Start here: the first steps for a vault with nothing to show yet (nothing planned and nothing ever checked, or nothing imported). Each is a row with its own button,
// and the first button is the page's one filled one (Due's is hidden while nothing is due). A snapshot has no app to go to, so its rows have no button. The terminal way
// is one quiet disclosure under the rows.
export default function Start({ quiet }: { quiet?: boolean }) {
  const { studies, live } = useCtx();
  if (quiet) return <CommandLine quiet />;
  const connect: Step = { title: t('Connect an AI app'), sub: t('Claude, ChatGPT, Codex and Cursor then know your preferences.'), go: t('Connect'), href: '/manage#connect' };
  const steps: Step[] = studies ? [
    { title: t('Add your next test'), sub: t('Tell Keepfold the subject and the date.'), go: t('Add a test'), onGo: askDock },
    connect,
    { title: t('Add your history'), sub: t('Bring in the notes and chats you already have.'), go: t('Add history'), href: '/manage#setup' }] : [
    { title: t('Add your history'), sub: t('Your AI chats, notes and calendar become pages you can ask about.'), go: t('Add history'), href: '/manage#setup' },
    connect,
    { title: t('Ask about what you have saved'), sub: t('Chat answers from your notes, chats and files.'), go: t('Ask Chat'), href: '/manage#chat' }];
  return (
    <Tile as="section" className="hm-start" aria-labelledby="start-h">
      <h2 id="start-h" className="t-title">{t('Start here')}</h2>
      <ol>
        {steps.map((s, i) => (
          <li key={i}>
            <span className="hm-num t-data" aria-hidden="true">{i + 1}</span>
            <div><p id={titleId(i)} className="hm-step">{s.title}</p><p className="hm-when">{s.sub}</p></div>
            {live && (s.href
              ? <Btn sm variant={variantOf(i)} className="hm-go" href={s.href} aria-describedby={titleId(i)}>{s.go}</Btn>
              : <Btn sm variant={variantOf(i)} className="hm-go" aria-describedby={titleId(i)} onClick={s.onGo}>{s.go}</Btn>)}
          </li>
        ))}
      </ol>
      <CommandLine />
    </Tile>
  );
}
