# kit: the small pieces every page shares

Import from `../kit` (`import { Tile, Btn } from '../kit'`). Every piece is a few lines over `shell/tokens.css`; add no colour of your own.
Glass is for floating chrome only (the shell's sidebar, dock, tab bar, sheets): the kit has none. Press scale .97, one lit thing per screen.

- `Tile`: a matte card. Props: `tone` ('card' | 'brain'), `as` ('div' | 'section' | 'article' | 'li'), any div attribute. "brain" is the stone tile that holds the brain picture.
- `Btn`: a 44 px pill button, or a link when it has an `href`. Props: `variant` ('primary' | 'secondary' | 'ghost'), `sm` (40 px), any button or anchor attribute. Put `data-sound` on it ("keep" on a confirm, "skip" on a dismiss). Inside a `Btn`, a `<span className="k-t">3</span>` draws a small count tag (the shortcut or number on the button).
- `Chip`: a choice chip for filters and picks of many. Props: `icon` (a lucide icon), `selected` (pressed: ink fill and a check that scales in, unless it has its own icon), any button attribute.
- `Pill`: a fact: an icon and words in soft ink, no border and no fill (a border always means "you can click this"). Props: `icon`, `as` ('span' | 'p'). A clickable pill is `k-pill k-pill-btn` on a button (the privacy pill).
- `Status`: an icon and a word for a system status (`s`: ok, off, warn, bad; `word`). Failed is the one in full ink. For a learning state use `State` (shape and word).
- `Badge`: a count in an ember capsule. Props: any span attribute (the children are the number).
- `Seg`: the one pick-one control, a track with a pill that glides to the chosen option (motion layoutId, spring `lens`; a key moves it with no glide). A radio group: arrows and Home/End choose. Props: `items` ([{ id, label }]), `value`, `onChange(id)`, `label` (the group's name), `id`.
- `Tabs` and `TabPanel`: the same look for switching a panel (tablist, tab, tabpanel). `<Tabs items value onChange label><TabPanel value="id">…</TabPanel></Tabs>`.
- `ChoiceCard`: a big single choice, one radio of a Base UI `RadioGroup`; chosen = 2 px ink ring, a check badge, a 4 % tint. Props: `value`, `heading`, `detail`, or your own children with aria-labelledby.
- `Switch`: a setting that applies at once (role switch). The thumb springs and squashes once, on a pointer only. `Row` draws one when `check.switch` is set; a batch applied later keeps the checkbox.
- `Select`: the one picker for a longer list: a pill trigger with a turning chevron and a matte list that opens from the trigger. Props: `value`, `onChange`, `groups` ([{ label?, items: [{ value, label, lang?, extra? }] }]), `id`, `name`, `className`.
- `Input` and `Textarea`: the text box: a 40 px box with a hairline ring and one opaque fill (`k-in`, zero specificity, so a page's own class such as a width or a font size wins). `Input look="line"` is the palettes' search line: no box, a hairline under it. Any input attribute passes through. A skin that differs (the composer, the quick-capture box, the Study number fields) stays its own class.
- `HoldBtn`: hold to confirm, inline, for an irreversible action: fills over 1.2 s, runs back in 200 ms when let go; a bare click (a screen reader) calls `onOpen`, which opens the confirm dialog. Props: `onHold`, `onOpen`, `variant` ('danger' | 'ghost').
- `Unfold`: a panel that opens in place: its grid row goes 0fr to 1fr while it fades in, so what is below glides down and no text squashes. Mount it when the panel should show; the child keeps its own box. A key or reduced motion snaps the height and keeps the fade.
- `Kbd`: a keycap, one key each.
- `Handoff` and `Bone`: loading in three beats: nothing for 300 ms, then the skeleton (static `Bone` bars in the shape of the page) for at least 300 ms, then the content fades in over it (180 ms). `<Handoff ready skeleton={<…/>}>{content}</Handoff>`.

Popups (menus, popovers, lists, tooltips): give a Base UI popup the class `k-pop` (items `k-pop-item`) and it opens from its trigger (origin-aware), 160 ms in and 110 ms out, with no animation when a key opened it; reduced motion keeps the fade. `.pop` and `.tip` share the motion (parts.css).
- `ProgressBtn`: a button that turns into its own progress bar: the fill grows from the left, the label says the percent ("Downloading 42%"), the end is a check and "Done" for 900 ms, then the idle label. A screen reader hears 25, 50, 75 and 100 % only. Props: `value` (0 to 100, or null when the work has no percent), `busy`, `ok` (how it ended), `busyLabel(pct)`, `doneLabel`, `variant`, `size`, `onClick`; the idle label is the children. A click while busy is ignored (never `disabled`).
- `Roll`: a number whose digits roll to the new value (the old digit leaves up 40% and fades, the new one rises, 450 ms; tabular figures). Props: `value`, `prefix`, `suffix`. When its page comes on screen (the first load and each return, `enter.ts`) every digit rolls once up from 0; after that only a real change rolls. A key or reduced motion keeps the fade only.
- `Ring`: a progress ring. Props: `value` (0 to 100), `size` (38), `hot` (the one ember ring), `label` (an accessible name; without it the ring is decoration).
- `Bars`: a small bar chart with one lit bar. Props: `values` (0 to 100), `lit` (index), `labels` (a short word under each bar), `label` (an accessible name).
- `Icon`: a lucide icon at 18 px, stroke 1.8, hidden from assistive tech. Props: `icon`, `size`, `className`.

Type roles (classes, in `shell/tokens.css`): `t-display` (big numerals, 32 px and up), `t-greeting`, `t-title`, `t-label`, `t-data` (tabular numbers), `t-soft`, `t-raw` (text on the raw sky).

Glyphs (`kit/glyphs.ts`, exported from `../kit`): the mockup's own icon drawings, made with `createLucideIcon`, so `<Icon icon={BrainGlyph} />` works like any lucide icon. `HomeGlyph`, `BrainGlyph`, `StudyGlyph`, `ChatGlyph`, `InboxGlyph`, `SunsetGlyph`, `LockGlyph`, `SearchGlyph`, `UserGlyph`, `GridGlyph`, `FoldGlyph`, `UnfoldGlyph`, `SunGlyph`, `MoonGlyph`, `PlusGlyph`, `UpGlyph`. Use these for the shell's places; use lucide's own icons for everything else.
