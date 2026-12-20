import type { LucideIcon } from 'lucide-react';
import type { HTMLAttributes } from 'react';
import Icon from './Icon';

type Props = HTMLAttributes<HTMLElement> & { icon?: LucideIcon; as?: 'span' | 'p' };

/** A small capsule that states a fact ("Kept on this computer"). Not a control. */
export default function Pill({ icon, as: As = 'span', className, children, ...rest }: Props) {
  return (
    <As className={`k-pill${className ? ' ' + className : ''}`} {...rest}>
      {icon && <Icon icon={icon} size={15} />}
      {children}
    </As>
  );
}
