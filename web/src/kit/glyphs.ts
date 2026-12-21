import { createLucideIcon } from 'lucide-react';

// The shell's own icon drawings, copied from the approved mockup's symbol sheet (24 px grid, round caps). They are lucide
// icons made with createLucideIcon, so <Icon icon={...}> and every prop that takes a LucideIcon accepts them.
type Node = [string, Record<string, string | number>];
const g = (name: string, nodes: Node[]) => createLucideIcon(name, nodes);
const p = (d: string): Node => ['path', { d }];

export const HomeGlyph = g('kf-home', [p('M4 10.5 12 4l8 6.5V19a1.5 1.5 0 0 1-1.5 1.5H15v-5.5H9v5.5H5.5A1.5 1.5 0 0 1 4 19z')]);
export const BrainGlyph = g('kf-brain', [
  ['circle', { cx: 6, cy: 7, r: 2 }], ['circle', { cx: 17, cy: 6, r: 1.6 }], ['circle', { cx: 15, cy: 16, r: 2.4 }], ['circle', { cx: 6.5, cy: 17, r: 1.4 }],
  p('M7.8 8 13 14.2M8 17.2l4.6-.7M16.5 7.5l-1 6'),
]);
export const StudyGlyph = g('kf-study', [['rect', { x: 4, y: 6, width: 12, height: 14, rx: 2.5 }], p('M8 3.5h9.5A2.5 2.5 0 0 1 20 6v11')]);
export const ChatGlyph = g('kf-chat', [p('M5 5h14a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2h-7l-5 3.5V17H5a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2z')]);
export const InboxGlyph = g('kf-inbox', [p('M3 13h5l1.5 3h5L16 13h5'), p('M5.5 5h13L21 13v5a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-5z')]);
export const SunsetGlyph = g('kf-sunset', [p('M3 17h18M7 17a5 5 0 0 1 10 0M12 4v4M5.2 9.2l1.6 1.6M18.8 9.2l-1.6 1.6M9 21h6')]);
export const LockGlyph = g('kf-lock', [['rect', { x: 5, y: 11, width: 14, height: 9, rx: 2.5 }], p('M8 11V8a4 4 0 0 1 8 0v3')]);
export const SearchGlyph = g('kf-search', [['circle', { cx: 11, cy: 11, r: 6.5 }], p('m16 16 4 4')]);
export const UserGlyph = g('kf-user', [['circle', { cx: 12, cy: 8.5, r: 3.6 }], p('M5 20c1.2-3.6 4-5.4 7-5.4s5.8 1.8 7 5.4')]);
export const GridGlyph = g('kf-grid', [['rect', { x: 4, y: 4, width: 6.5, height: 6.5, rx: 1.8 }], ['rect', { x: 13.5, y: 4, width: 6.5, height: 6.5, rx: 1.8 }], ['rect', { x: 4, y: 13.5, width: 6.5, height: 6.5, rx: 1.8 }], ['rect', { x: 13.5, y: 13.5, width: 6.5, height: 6.5, rx: 1.8 }]]);
export const FoldGlyph = g('kf-fold', [p('M14 6l-6 6 6 6M19 6l-6 6 6 6')]);
export const UnfoldGlyph = g('kf-unfold', [p('M10 6l6 6-6 6M5 6l6 6-6 6')]);
export const SunGlyph = g('kf-sun', [['circle', { cx: 12, cy: 12, r: 4 }], p('M12 2.5v2M12 19.5v2M2.5 12h2M19.5 12h2M5.3 5.3l1.4 1.4M17.3 17.3l1.4 1.4M5.3 18.7l1.4-1.4M17.3 6.7l1.4-1.4')]);
export const MoonGlyph = g('kf-moon', [p('M20 14.5A8 8 0 0 1 9.5 4a8 8 0 1 0 10.5 10.5z')]);
export const PlusGlyph = g('kf-plus', [p('M12 5v14M5 12h14')]);
export const UpGlyph = g('kf-up', [p('M12 19V5M6 11l6-6 6 6')]);
