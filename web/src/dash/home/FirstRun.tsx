import { Board } from '../../Board';
import { t } from '../../i18n';
import { useCtx } from './ctx';
import { DashRow } from './ui';

// Nothing planned and nothing ever checked: three first steps instead of "Done for today". The Study page still uses this one
// (Home has Start.tsx); it goes when Study is rebuilt.
export function FirstRun({ id = 'first-run' }: { id?: string }) {
  const studies = useCtx().studies;
  const steps: [string, string, string | null][] = studies ? [
    [t('Add a test date'), t('Tell any Claude chat about a test and its date, or add one in assessments/.'), null],
    [t('Run /keepfold in Claude'), t('Your home card, what is due and what is waiting for you.'), '/keepfold'],
    [t('Import your notes or chats'), t('In the Keepfold app: Setup → Add your history. Or in a terminal: keepfold import <file>.'), null]] : [
    [t('Add your chats'), t('In the Keepfold app: Setup → Add your history. Your AI chats, notes and calendar become pages you can ask about.'), null],
    [t('Connect an AI app'), t('In the Keepfold app: Connect AI apps. Claude, ChatGPT, Codex or Cursor then know your preferences.'), null],
    [t('Ask Chat'), t("In the Keepfold app: Chat. Ask about anything you've saved."), null]];
  return (
    <Board id={id} title={t('Start here')}>
      {steps.map(([title, sub, prompt], i) => <DashRow key={i} title={title} sub={sub} prompt={prompt} left={<span className="code">{i + 1}</span>} />)}
    </Board>
  );
}
