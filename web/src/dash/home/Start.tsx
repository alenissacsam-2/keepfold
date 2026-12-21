import { Tile } from '../../kit';
import { t } from '../../i18n';
import { useCtx } from './ctx';

// Start here: three first steps for a vault with nothing to show yet (nothing planned and nothing ever checked, or nothing imported).
export default function Start() {
  const studies = useCtx().studies;
  const steps: [string, string][] = studies ? [
    [t('Add a test date'), t('Tell any Claude chat about a test and its date, or add one in assessments/.')],
    [t('Run /keepfold in Claude'), t('Your home card, what is due and what is waiting for you.')],
    [t('Connect an AI app'), t('In the Keepfold app: Connect AI apps. Claude, ChatGPT, Codex or Cursor then know your preferences.')],
    [t('Import your notes or chats'), t('In the Keepfold app: Setup → Add your history. Or in a terminal: keepfold import <file>.')]] : [
    [t('Add your chats'), t('In the Keepfold app: Setup → Add your history. Your AI chats, notes and calendar become pages you can ask about.')],
    [t('Connect an AI app'), t('In the Keepfold app: Connect AI apps. Claude, ChatGPT, Codex or Cursor then know your preferences.')],
    [t('Ask Chat'), t("In the Keepfold app: Chat. Ask about anything you've saved.")]];
  return (
    <Tile as="section" className="hm-start" aria-labelledby="start-h">
      <h2 id="start-h" className="t-title">{t('Start here')}</h2>
      <ol>{steps.map(([title, sub], i) => <li key={i}><span className="hm-num t-data" aria-hidden="true">{i + 1}</span><div><p className="hm-step">{title}</p><p className="hm-when">{sub}</p></div></li>)}</ol>
    </Tile>
  );
}
