# kit: the small pieces every page shares

Import from `../kit` (`import { Tile, Btn } from '../kit'`). Every piece is a few lines over `shell/tokens.css`; add no colour of your own.
Glass is for floating chrome only (the shell's sidebar, dock, tab bar, sheets): the kit has none. Press scale .97, one lit thing per screen.

- `Tile`: a matte card. Props: `tone` ('card' | 'brain'), `as` ('div' | 'section' | 'article' | 'li'), any div attribute. "brain" is the stone tile that holds the brain picture.
- `Btn`: a 44 px pill button, or a link when it has an `href`. Props: `variant` ('primary' | 'secondary' | 'ghost'), `sm` (40 px), any button or anchor attribute. Put `data-sound` on it ("keep" on a confirm, "skip" on a dismiss, "tap" on a toggle). Inside a `Btn`, a `<span className="k-t">3</span>` draws a small count tag (the shortcut or number on the button).
- `Chip`: a choice chip. Props: `icon` (a lucide icon), `selected` (pressed: ink fill), any button attribute. It carries `data-sound="tap"`.
- `Pill`: a small capsule for a fact that is only shown. Props: `icon`, `as` ('span' | 'p').
- `Badge`: a count in an ember capsule. Props: any span attribute (the children are the number).
- `Seg`: a segmented pill (a radio group). Props: `items` ([{ id, label }]), `value`, `onChange(id)`, `label` (the group's name).
- `Ring`: a progress ring. Props: `value` (0 to 100), `size` (38), `hot` (the one ember ring), `label` (an accessible name; without it the ring is decoration).
- `Bars`: a small bar chart with one lit bar. Props: `values` (0 to 100), `lit` (index), `labels` (a short word under each bar), `label` (an accessible name).
- `Icon`: a lucide icon at 18 px, stroke 1.8, hidden from assistive tech. Props: `icon`, `size`, `className`.

Type roles (classes, in `shell/tokens.css`): `t-display` (big numerals, 32 px and up), `t-greeting`, `t-title`, `t-label`, `t-data` (tabular numbers), `t-soft`, `t-raw` (text on the raw sky).

Glyphs (`kit/glyphs.ts`, exported from `../kit`): the mockup's own icon drawings, made with `createLucideIcon`, so `<Icon icon={BrainGlyph} />` works like any lucide icon. `HomeGlyph`, `BrainGlyph`, `StudyGlyph`, `ChatGlyph`, `InboxGlyph`, `SunsetGlyph`, `LockGlyph`, `SearchGlyph`, `UserGlyph`, `GridGlyph`, `FoldGlyph`, `UnfoldGlyph`, `SunGlyph`, `MoonGlyph`, `PlusGlyph`, `UpGlyph`. Use these for the shell's places; use lucide's own icons for everything else.
