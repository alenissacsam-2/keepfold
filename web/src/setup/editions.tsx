/* First run, screen 1: one card per edition with what it gives you. The cards are the radios of "What will you use Keepfold for?".
   Business is not open yet, so its card is shown and cannot be picked. */
import { RadioGroup } from '@base-ui/react/radio-group';
import { ChoiceCard } from '../kit';
import { t } from '../i18n';
import { EDITIONS } from '../state';

const LINES: Record<string, string[]> = {
  student: [
    t('Every AI app you connect can teach: ask it to teach you or to clarify, or just talk'),
    t('Picks your next question from what is due'),
    t('Reviews, quizzes and study plans that follow your exams'),
    t('Plus everything in Keepfold Personal'),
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
// the card shows one short line; its whole description (the lead and the bullets) is read out with the card (a hidden span: aria-describedby still reads it)
const SHORT: Record<string, string> = { student: t('Quizzes, reviews and study plans'), personal: t('One brain every AI app plugs into.'), business: t('Set up in Settings, under Keepfold Teams.') };
const LEAD: Record<string, string> = Object.fromEntries(EDITIONS.map(([id,, what]) => [id, what]));
// one hidden span per sentence (no joined string, so no language's full stop is hard-coded); aria-describedby lists their ids
const LINES_OF = (id: string) => [LEAD[id], ...LINES[id]];
const descId = (id: string, i: number) => ['wg-ed', id, 'd', i].join('-');

export default function EditionCards({ value, onChange }: { value: string; onChange: (id: string) => void }) {
  return (
    <>
      <RadioGroup id="wg-ed" className="wg-eds" aria-label={t('What will you use Keepfold for?')} value={value} onValueChange={(v) => onChange(v as string)}>
        {EDITIONS.map(([id, name]) => {
          const soon = id === 'business';
          return (
            <ChoiceCard key={id} value={id} disabled={soon} className="wg-ed" aria-labelledby={`wg-ed-${id}-n`} aria-describedby={LINES_OF(id).map((_, i) => descId(id, i)).join(' ')}>
              <span className="wg-ed-top">
                <span className="wg-ed-name t-title" id={`wg-ed-${id}-n`}>{name}</span>
                {soon && <span className="t-label wg-ed-soon">{t('Later, in Settings')}</span>}
              </span>
              <span className="wg-ed-lead">{SHORT[id]}</span>
              {LINES_OF(id).map((s, i) => <span key={i} hidden id={descId(id, i)}>{s}</span>)}
            </ChoiceCard>
          );
        })}
      </RadioGroup>
      <p className="help" id="wg-ed-help">{t('You can switch any time in About you.')}</p>
    </>
  );
}
