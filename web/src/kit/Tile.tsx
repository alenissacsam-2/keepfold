import type { HTMLAttributes } from 'react';

type Props = HTMLAttributes<HTMLElement> & {
  /** "card" is the matte card; "brain" is the stone tile that holds the brain picture (charcoal at night) */
  tone?: 'card' | 'brain';
  as?: 'div' | 'section' | 'article' | 'li';
};

/** A matte tile: the one surface content sits on. Never glass. */
export default function Tile({ tone = 'card', as: As = 'div', className, ...rest }: Props) {
  return <As className={`k-tile${className ? ' ' + className : ''}`} data-tone={tone} {...rest} />;
}
