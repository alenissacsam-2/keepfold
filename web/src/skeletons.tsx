/* Skeletons shaped like the final layout (parity #10): a section's loading body is the cards it will become, each with its heading line,
   its hairline rows and its notch, the bars the width of the words that come. One slow sweep (1.6 s), still under reduced motion.
   Section.tsx draws SKELETONS[id] while the first answer is on its way, else its two plain placeholder sheets. R3c's four are here. */
import { t } from './i18n';
import type { ReactNode } from 'react';
import IndexCard from './IndexCard';
import StepBar from './StepBar';
import type { SectionId } from './sections';
import './screens/rcard.css';

const Bar = ({ w, h }: { w: string; h?: number }) => <span className="sk-bar" style={{ width: w, ...(h ? { height: h } : null) }} />;

function Card({ rows, last = '5rem' }: { rows: number; last?: string }) {
  return (
    <IndexCard className="board rc sk-card" aria-hidden="true" head={<div className="board-band"><Bar w="9rem" h={18} /></div>}>
      {Array.from({ length: rows }, (_, i) => (
        <div className="sk-row" key={i}>
          <div className="sk-l"><Bar w={i % 2 ? '44%' : '60%'} /><Bar w={i % 2 ? '70%' : '34%'} h={11} /></div>
          <Bar w={last} h={32} />
        </div>
      ))}
    </IndexCard>
  );
}

const Lead = () => <div className="sk-lead" aria-hidden="true"><Bar w="100%" /><Bar w="62%" /></div>;

export const SKELETONS: Partial<Record<SectionId, ReactNode>> = {
  setup: (
    <>
      <Lead />
      <div className="setup-top" aria-hidden="true"><StepBar done={0} total={6} label="" name={t('Setup progress')} text={false} /></div>
      <Card rows={2} />
      <Card rows={1} />
      <Card rows={1} />
    </>
  ),
  connect: <><Card rows={4} last="3rem" /><Card rows={3} /><Card rows={2} /></>,
  llm: <><Card rows={4} last="4rem" /><Card rows={3} /><Card rows={2} /></>,
  browse: <><Card rows={1} /><Card rows={5} last="9rem" /><Card rows={3} /></>,
  // R3a: Needs you is a lead line, then its cards; Today's wrap-up is its boards
  review: <><Lead /><Card rows={2} last="7rem" /><Card rows={2} last="7rem" /></>,
  tonight: <><Card rows={2} last="3rem" /><Card rows={3} last="3rem" /><Card rows={2} /></>,
};
