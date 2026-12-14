/* DrawerFront: one section as the front of a card-catalogue drawer: a greige plate, a label holder (a small framed paper
   rectangle with the section's name in condensed Mona Sans and, when there is one, its count as a plain number) and the
   pull (a 36 x 6 bar). Pressed or current, it slides out 6 px (drawer.css). The rail uses it, and so do the Home cabinet
   (R3a) and the dashboard (R4).

   Props:
     as       the element: a (default; link), button or div. Every other prop (href, onClick, aria-*, ref, data-*) goes to it.
     label    the section's name (text)
     srText   words after the label for assistive tech only ("2 waiting"); the count is read after them
     count    a plain number or short text beside the label
     current  the drawer that is pulled out: aria-current="page", on the field with a paper label
     size     "rail" (45 px, in the ink rail) or "cabinet" (66 px, on the greige field; the default) */
import type { ComponentPropsWithRef, ElementType } from 'react';
import './drawer.css';

type Props = Omit<ComponentPropsWithRef<'a'>, 'children'> & {
  as?: ElementType; label: string; srText?: string; count?: number | string; current?: boolean; size?: 'rail' | 'cabinet';
};

export default function DrawerFront({ as: Tag = 'a', label, srText, count, current, size = 'cabinet', className, ...rest }: Props) {
  return (
    <Tag className={`drawer${className ? ' ' + className : ''}`} data-size={size} aria-current={current ? 'page' : undefined} {...rest}>
      <span className="holder">
        <span className="holder-label">{label}</span>
        {srText && <span className="visually-hidden">{srText}</span>}
        {count != null && <span className="holder-n num">{count}</span>}
      </span>
      <span className="pull" aria-hidden="true" />
    </Tag>
  );
}
