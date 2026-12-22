import { Radio } from '@base-ui/react/radio';
import { Check } from 'lucide-react';
import { useId, type ComponentProps, type ReactNode } from 'react';
import Icon from './Icon';

type Props = Omit<ComponentProps<typeof Radio.Root>, 'children' | 'value'> & { value: string; heading?: ReactNode; detail?: ReactNode; children?: ReactNode };

/** A big single choice with a description: one radio of a `RadioGroup`. Chosen = a 2 px ink ring, a filled check badge in the corner and a 4 % tint (never the border alone).
 *  Give it a `heading` (and a `detail`) or lay out the children yourself and pass aria-labelledby. */
export default function ChoiceCard({ heading, detail, children, className, ...rest }: Props) {
  const uid = useId();
  const cls = `k-choice${className ? ' ' + className : ''}`;
  return (
    <Radio.Root className={cls} data-sound="tap" aria-labelledby={heading ? `${uid}-n` : undefined} aria-describedby={detail ? `${uid}-d` : undefined} {...rest}>
      {heading && <span className="k-choice-name" id={`${uid}-n`}>{heading}</span>}
      {detail && <span className="k-choice-detail" id={`${uid}-d`}>{detail}</span>}
      {children}
      <span className="k-choice-badge" aria-hidden="true"><Icon icon={Check} size={12} /></span>
    </Radio.Root>
  );
}
