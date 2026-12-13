// What the last input was: a key or a pointer. A pointer gets the short motions (a sliding indicator, the palette's scale); a key gets
// none (RULES-13DEC: nothing animates on keyboard actions). CSS reads html[data-input="key"|"pointer"].
const html = document.documentElement;
html.dataset.input = 'pointer';
addEventListener('keydown', (e) => { if (e.key !== 'Shift' && e.key !== 'Control' && e.key !== 'Alt' && e.key !== 'Meta') html.dataset.input = 'key'; }, true);
for (const t of ['pointerdown', 'touchstart']) addEventListener(t, () => { html.dataset.input = 'pointer'; }, true);
