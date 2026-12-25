import type { HTMLAttributes } from 'react';

type Props = HTMLAttributes<HTMLElement> & {
  /** "card" is the matte card; "brain" is the stone tile that holds the brain picture (charcoal at night) */
  tone?: 'card' | 'brain';
  as?: 'div' | 'section' | 'article' | 'li';
  /** Something this tile holds is being saved: a light runs round its edge until it is kept (kit.css). */
  saving?: boolean;
};

/** A matte tile: the one surface content sits on. Never glass. */
export default function Tile({ tone = 'card', as: As = 'div', saving, className, ...rest }: Props) {
  return <As className={`k-tile${className ? ' ' + className : ''}`} data-tone={tone} data-saving={saving || undefined} {...rest} />;
}
