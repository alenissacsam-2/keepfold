import { useMemo } from 'react';
import { Btn, Icon, Tile } from '../../kit';
import { t } from '../../i18n';
import { readerBus } from '../reader/bus';
import { show } from '../route';
import { useCtx } from './ctx';
import { keptItems, type Kept } from './glance';
import { fmtDay } from './model';
import { isToday, kindOf, kindWord, since } from './words';

const sub = (k: Kept) => [k.source || kindWord(k.kind), since(k.ts)].filter(Boolean).join(', ');

const Open = ({ k, className }: { k: Kept; className?: string }) => (
  <button type="button" className={`hm-open${className ? ' ' + className : ''}`} data-user-content onClick={(e) => readerBus.open(k.id, e.currentTarget)}>{k.title}</button>
);

// Just kept: the newest pages. The student's Home has the newest one large and one beside it; the memory edition lists four with what each is.
export default function JustKept({ list }: { list?: boolean }) {
  const { home, byId } = useCtx();
  const items = useMemo(() => keptItems(home, byId, list ? 4 : 2), [home, byId, list]);
  const head = items[0]?.ts ? (isToday(items[0].ts) ? t('Today') : fmtDay(String(items[0].ts).slice(0, 10))) : '';
  return (
    <Tile as="section" className="hm-kept" data-list={list || undefined} aria-labelledby="kept-h">
      <div className="hm-kept-head"><h2 id="kept-h" className="t-label">{t('Just kept')}</h2>{head && <span className="t-label hm-muted">{head}</span>}</div>
      {items.length === 0 && <p className="hm-soft">{t('Nothing kept yet. What you keep shows up here.')}</p>}
      {list ? (
        <ul className="hm-kept-list">
          {items.map((k) => {
            const kd = kindOf(k.kind);
            return (
              <li key={k.id}>
                <span className="hm-kind" data-hue={kd.hue} aria-hidden="true"><Icon icon={kd.icon} size={18} /></span>
                <div><Open k={k} /><p className="hm-when">{sub(k)}</p></div>
              </li>
            );
          })}
        </ul>
      ) : items.map((k, i) => (
        <div key={k.id} className={i === 0 ? 'hm-kept-main' : 'hm-kept-more'}>
          <Open k={k} className={i === 0 ? 't-title' : undefined} />
          <p className="hm-when">{sub(k)}</p>
        </div>
      ))}
      {list && items.length > 0 && <div className="hm-foot"><Btn variant="secondary" className="hm-wide" onClick={() => show('brain')}>{t('See all you kept')}</Btn></div>}
    </Tile>
  );
}
