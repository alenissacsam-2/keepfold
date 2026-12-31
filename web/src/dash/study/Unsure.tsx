import { Btn, Tile } from '../../kit';
import { t, tn } from '../../i18n';
import { LIVE } from '../mode';
import { markUnsure, removeUnsure, useUnsure, type UnsureItem } from './unsureStore';

// Beside a path's progress, never inside it: the topics the student marked "Not sure / Skip for now" (here or in the AI app's chat) and has not passed a checked answer on since.
// The topic titles are the student's own notes: plain text, marked as user content.

/** The per-lesson control. Hidden in a snapshot (no app to write the mark); a topic already listed says so instead. */
export function UnsureControl({ id, title }: { id: string; title: string }) {
  const listed = useUnsure().some((x) => x.concept === id);
  if (!LIVE) return null;
  if (listed) return <span className="t-soft st4-unsure-on">{t('On your unsure list')}</span>;
  return <Btn variant="ghost" sm className="st4-unsure-btn" aria-label={t('Not sure / Skip for now: {title}', { title })} onClick={() => void markUnsure(id)}>{t('Not sure / Skip for now')}</Btn>;
}

function Row({ x }: { x: UnsureItem }) {
  return (
    <li className="st4-unsure-row">
      <span className="st4-ctitle" data-user-content>{x.title}</span>
      <span className="t-soft st4-unsure-why">{x.reason === 'skipped' ? t('Skipped') : t('Not sure')}</span>
      <Btn variant="ghost" sm aria-label={t('Remove {title} from the unsure list', { title: x.title })} onClick={() => void removeUnsure(x.concept)}>{t('Remove')}</Btn>
    </li>
  );
}

/** The list for one path: `concepts` are the path's concept ids. Nothing is drawn while no topic of the path is listed. */
export default function UnsureTile({ concepts }: { concepts: string[] }) {
  const mine = new Set(concepts), items = useUnsure().filter((x) => mine.has(x.concept));
  if (!LIVE || !items.length) return null;
  return (
    <Tile as="section" className="st4-tile st4-flush st4-unsure" data-k="unsure" aria-labelledby="st4-u-h">
      <div className="st4-pad">
        <h2 id="st4-u-h" className="t-label">{t('Unsure and skipped')}<span className="t-soft"> {tn(items.length, '{n} topic', '{n} topics')}</span></h2>
        <p className="t-soft">{t('Marking a topic never changes your progress. It leaves this list when you pass a checked answer on it.')}</p>
      </div>
      <ul>{items.map((x) => <Row key={x.concept} x={x} />)}</ul>
    </Tile>
  );
}
