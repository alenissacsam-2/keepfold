import type { LucideIcon } from 'lucide-react';
import type { ButtonHTMLAttributes } from 'react';
import Icon from './Icon';

type Props = ButtonHTMLAttributes<HTMLButtonElement> & { icon?: LucideIcon; selected?: boolean };

/** A choice chip: pressed (ink fill) when selected. For a fact that is only shown, use Pill. */
export default function Chip({ icon, selected, className, children, ...rest }: Props) {
  return (
    <button type="button" className={`k-chip${className ? ' ' + className : ''}`} aria-pressed={selected ?? undefined} data-sound="tap" {...rest}>
      {icon && <Icon icon={icon} size={15} />}
      {children}
    </button>
  );
}
