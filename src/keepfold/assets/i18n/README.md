# Translator guide

This folder holds the words Keepfold shows in its app and its dashboard. One file per language: `en.json`, `hi.json`, `ml.json`. The files are plain JSON, UTF-8, with LF line endings.

## The key is the English text

Every entry is keyed by the English text exactly as the user sees it, including typographic quotes (`’`, `“ ”`). The value is your translation. English needs no entries, because the key is the English.

```json
"Today’s wrap-up": "आज का सार",
```

- Keep sentences short. Translate the meaning, not the word order.
- Values are plain text. No HTML, no Markdown, no links, no images.

## Placeholders

- `{name}` is replaced at run time. Keep every placeholder exactly as written, with the same name. The order can change.
- A literal brace is written `{{` or `}}`.
- `{n}` is the count in a plural.
- In `tr` strings, the placeholders carry key names such as Ctrl or Esc. Those never translate.

## Plurals

A plural key joins the English singular and plural forms with ` | ` (space, pipe, space):

```json
"{n} page | {n} pages": { "one": "…", "other": "…" },
```

The value is an object with one entry per plural form your language uses. The forms are listed in `@meta.plural_one` (the counts that take the `one` form). Do not use ` | ` in any other key.

## Context

Use `ctx::text` only when the same English word needs two translations, for example "Review" the section and "Review" the verb. `ctx` is a short lowercase word (`button`, `noun`, `verb`, `tab`). Do not add context by default. `::` is reserved.

## The `@meta` block

Every language file starts with `@meta`:

| Field | What it does |
|---|---|
| `code` | The file name and the value of `app.language`. Must match the file name. |
| `name` | The language's own name, shown first in the picker. |
| `english` | The English name of the language, shown after `name`. |
| `locale` | The tag used for number and date formatting, such as `hi-IN`. |
| `dir` | `ltr` or `rtl`. Sets the page direction. RTL is not supported by the CSS yet (see below). |
| `script` | The writing system, such as `indic`. The page uses it to pick typography. |
| `status` | `machine draft`, `partly reviewed` or `reviewed`. The picker shows it. |
| `coverage` | `full` or `partial`. |
| `plural_one` | The integer counts that take the `one` form. |
| `reviewed` | Keys a native speaker has checked. Empty until someone does. |

**Full and partial.** A `full` language has every key translated, and it appears in the picker. A `partial` language is hidden from the picker and from the system language detection. It shows only when a developer sets `KEEPFOLD_DEV=1`.

## Glossary

`glossary.json` lists the product words and their fixed translations, one row per word per language.

- A row with `whole: true` matches only the whole value. Other rows match the word anywhere in the value.
- Follow the glossary. If a row reads wrong in context, translate as the glossary says, and report the row through Report a problem or a GitHub issue. Do not change it yourself.
- Only the maintainer edits `glossary.json`.
- Words marked `keep: true` are never translated: product names, commands, tags, file paths, key names and units.

## Style

- **Hindi:** everyday Hindustani, not Sanskritised Hindi. Common English tech words in Devanagari when that is what people say (फ़ोल्डर, बैकअप, मॉडल). Address the user as आप. Use the nukta where it is standard (फ़, ज़).
- **Malayalam:** standard spoken register. Common English tech words in Malayalam script (ഫോൾഡർ, ബാക്കപ്പ്). Address the user as നിങ്ങൾ. Use atomic chillu forms.
- **Both:** buttons stay verb-first and short. Confirm dialogs name the action ("Delete 3 pages?"). Error messages say what happened and what to do next.
- Carry the intent of playful English copy, not the pun itself.
- Aim for no more than about 130% of the English length on buttons, tabs and rail items.

## Accessible names

When an `aria-label` repeats a visible label, it uses the same key, so the screen-reader name keeps the words a sighted user sees. Never translate the two differently.

Keyboard key names (Ctrl, Alt, Esc, Enter) and shortcut letters stay as they are. Only the words around them translate.

## Adding a language

1. Copy the `@meta` block from `hi.json`. Change `code`, `name`, `english`, `locale`, `dir` and `script`. Set `status` to `machine draft` and `coverage` to `partial` while you work.
2. Add a value for every key. Each key's file list is in `keys.json`, which tells you the screen a key appears on.
3. Set `plural_one` to the counts your language uses for the `one` form.
4. Run `uv run pytest tests/test_i18n.py` from the repository root.
5. Run `npm run strings:check` in `web/`.
6. When every check passes and every key is translated, set `coverage` to `full`.

A right-to-left language (such as Arabic or Urdu) needs a CSS audit and mirrored directional icons first. That is a code change, not only a translation.

A language with more plural forms than `one` and `other` (Russian, Arabic, Polish) needs a richer rule in the Python code. That is a code change too.

## File format

Write the file with `json.dumps(data, indent=2, ensure_ascii=False)` and a final newline. Use UTF-8 and LF line endings.
