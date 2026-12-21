/* First run, screen 1: one card per edition with what it gives you. The cards are the radios of "What will you use Keepfold for?".
   Business is not open yet, so its card is shown and cannot be picked. */
import { Radio } from '@base-ui/react/radio';
import { RadioGroup } from '@base-ui/react/radio-group';
import { t } from '../i18n';
import { EDITIONS } from '../state';

const LINES: Record<string, string[]> = {
  student: [
    t('Every AI app you connect can teach: ask it to teach you or to clarify, or just talk'),
    t('Picks your next question from what is due'),
    t('Reviews, quizzes and study plans that follow your exams'),
    t('Plus everything in My own life and work'),
  ],
  personal: [
    t('One memory that every AI app reads and adds to'),
    t('Home shows today, open loops, people and your journal'),
    t('Your AI chats, notes and calendar become pages you can ask about'),
    t('It remembers how you work and which tools you use for each task'),
    t('Everything stays on this computer'),
  ],
  business: [
    t('Shared spaces for each team'),
    t('Everything in Personal'),
  ],
};
const LEAD: Record<string, string> = Object.fromEntries(EDITIONS.map(([id,, what]) => [id, what]));

export default function EditionCards({ value, onChange }: { value: string; onChange: (id: string) => void }) {
  return (
    <>
      <RadioGroup id="wg-ed" className="wg-eds" aria-label={t('What will you use Keepfold for?')} value={value} onValueChange={(v) => onChange(v as string)}>
        {EDITIONS.map(([id, name]) => {
          const soon = id === 'business';
          return (
            <Radio.Root key={id} value={id} disabled={soon} className="wg-ed" data-sound="tap" aria-labelledby={`wg-ed-${id}-n`} aria-describedby={`wg-ed-${id}-d`}>
              <span className="wg-ed-top">
                <span className="wg-ed-name t-title" id={`wg-ed-${id}-n`}>{name}</span>
                {soon && <span className="t-label wg-ed-soon">{t('After 1.0')}</span>}
              </span>
              <span className="wg-ed-lead" id={`wg-ed-${id}-d`}>{LEAD[id]}</span>
              {LINES[id].map((l) => <span className="wg-ed-line" key={l}>{l}</span>)}
            </Radio.Root>
          );
        })}
      </RadioGroup>
      <p className="help" id="wg-ed-help">{t('You can switch any time in About you.')}</p>
    </>
  );
}
