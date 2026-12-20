# Language packs

One file per language: `<code>.json`, for example `bn.json`. A pack holds what Keepfold needs to search and understand a language besides its interface text. (Interface text lives in `../i18n/<code>.json`; see the translator guide there.) The files are UTF-8 JSON with LF line endings, written with `json.dumps(indent=2, ensure_ascii=False)`. They ship inside the app, so no pack is downloaded.

`keepfold/langpack.py` reads them: `codes()` lists the shipped packs, `load(code)` returns one pack, and a file that is missing, is not JSON, has an unknown field, lacks a required `@meta` key or has the wrong `@meta.code` raises `PackError` naming the file. A pack is read again when the file changes. A consumer reads a list field once, through `per_pack(field, part)` (`{code: strings}`) or `merged(field, part)` (all packs as one set); both cache for the life of the process.

Swahili (`sw`), Indonesian (`id`) and Vietnamese (`vi`) are written in Latin letters only (`@meta.scripts` is `["Latn"]`, and they have no `script` field: its `ranges` would claim the English letters too). Their words are also English words and names (Indonesian `apa`, `dan`, `di`, Swahili `si`, `ya`, Vietnamese `la`, `co`, `cho`, the month `Mei`), so unlike the packs below they are never merged into every query and note. A Latin pack's fields act on a text only when the text is in that language: it holds at least two distinct `markers` of the pack (`langpack.engaged`; a Vietnamese marker typed with and without tone marks, `không` and `khong`, counts once). A marker is a word that is no English word and no marker of another pack: `langpack.COLLISIONS` lists the English words and names found in a Latin pack (`apa`, `ada`, `dan`, `si`, `la`, `co` ...); they stay in its stopword and date lists, where they act only on a text already known to be in the language, and are never markers. `langpack.per_pack` and `merged` read the packs of the other languages, `per_pack(..., latin=True)` and `latin_words(codes, field, part)` the Latin ones. For Vietnamese, `stopwords.script` and `frames.script` hold the words with their tone marks and the `roman` lists the same words typed without them (`khong`, `duoc`, `nhu the nao`), leaving out those that are other words without tone marks (`den` is both "to" and "lamp"); for Indonesian, `roman` holds the chat abbreviations (`yg`, `gak`, `dgn`, `utk`, `tdk`, `sdh`, `blm`). Swahili has no `n_*_ago` template, because it puts the count after the noun ("siku 3 zilizopita"), and the templates start with `{n} `.

Urdu (`ur`) and Persian (`fa`) are written in Arabic script, which they share with each other (most letters, many words) and with Arabic, which has no pack. A pack in Arabic script is read for a text only when `langpack.engaged` says the text is in its language, by the same one detector: one of its `markers` (`langpack.ARAB_MIN`), where a marker is a word the other one and Arabic do not use, by a letter or a spelling of its own (Urdu `ہے`, `کے` and every word with one of `ٹ ڈ ڑ ں ے ھ ہ`; Persian `است`, `این`, `را`, `از`, `هست`, `چه`, `که` with U+0647, the verb prefixes `می` and `نمی`). A word both use is no marker for either (Urdu `پر`, `کی` are Persian words too and are left out of the Urdu markers); a text that holds markers of both is read in the one with more. Their Latin-letter words (Roman Urdu `kyunke`, `guzishta kal`) stay read everywhere, as before. A Persian word is read as a student types it: with its ZWNJ (U+200C) as written, without it, or with a space, and with the Arabic keyboard's kaf `ك` and yeh `ي` for `ک` and `ی` (`langpack.typed`; `textnorm.normalize_for_search` folds kaf, yeh and ZWNJ for the text it reads). Persian has no roman words (Finglish is not read) and no `next` and `last` before a weekday, because Persian puts them after it ("جمعه گذشته"). Its `dates.solar_months` (Farvardin to Esfand) are read only with a Solar Hijri year (13xx or 14xx, Persian or ASCII digits: "فروردین ۱۴۰۳" is 20 March to 19 April 2024), never as Gregorian months; the Gregorian month names (`ژانویه`...) come from CLDR.

Bhojpuri (`bho`), Maithili (`mai`) and Konkani (`kok`, Devanagari script only) are written in Devanagari, like Hindi, Marathi and Nepali, and are gated like the packs above (`langpack.DEVA_GATED`): their script words (stopwords, frames, negators, watch words, dates) act only on a text that holds one of their `markers` (`langpack.DEVA_MIN`, one), and Hindi, Marathi and Nepali texts read as they did before the packs (`tests/test_bhojpuri_pack.py` runs lines of the three through every reader and compares them with the recorded readings). A marker is a word that Hindi, Marathi and Nepali do not use and no other gated pack holds (`tests/test_deva_gate.py` checks every marker against the words of the bench Hindi, Marathi and Nepali documents and questions, the recorded lines and the Marathi and Nepali packs); a marker is matched as typed and without its nukta, which `textnorm.normalize_for_search` drops. A text that holds markers of two of these packs is read in the one with more. The other words are not markers, but may still be stopwords or date words, because they act only where a marker is: Bhojpuri `बाटे`, `बानी`, `खातिर`, `काहे`, `हम`, `का`, `कहाँ`, `होला` (Hindi and Nepali words too; `बा`, "is", is left out for a measured cost: it moved one bench question down and the Bhojpuri nDCG@10 from .809 to .783), Maithili `छल` and `आ`, Konkani `आनी` and `काल` (Hindi "to come" and "era"). `ना` and `मत` stay out of Bhojpuri (Hindi), `परसू` and `परवां` out of Maithili and Konkani: each is the day after tomorrow and the day before yesterday, and `dates.either` reads only yesterday and tomorrow. `काल्ह` (Bhojpuri) and `काल्हि` (Maithili) mean both "yesterday" and "tomorrow": `dates.either` lists them, `dates.ahead` and `dates.back` list the verbs that say which (`होई`, `जाई` and `रहल`, `गइल`, `भइल` in Bhojpuri; `हेतैक`, `जायब` and `छल`, `गेल`, `भेलहुँ` in Maithili), and a text with only one kind reads as that day, a text with both or neither as the window from yesterday to tomorrow (`dates._either`). `dates.weekdays_more` gives further spellings of the days that CLDR does not list (one space-joined group a day, Monday first). CLDR gives these packs the language name, the weekdays (Maithili writes `सोम दिन`, with `दिन`), the months (Maithili `सितंबर`, `अक्तूबर`; Konkani `जानेवारी`, `जुलय`, `ऑगस्ट`) and the digits; one spelling a month, so the other spelling a student types (`अक्टूबर`) is read only where the Hindi rules read it. Everything else is a machine draft. Romi (Latin) and Kannada-script Konkani, and Maithili in Tirhuta, are not covered.

Manipuri (`mni`) is written here in Meitei Mayek (U+ABC0-ABFF and the extension U+AAE0-AAFF), a script of its own, so no word of the pack can be a word of another language and it needs no marker gate or Hindi check. (Manipuri is also written in Bengali script; that pack would share its letters with Bengali and Assamese and needs a gate of its own, so it is not part of this one.) CLDR 49 holds `mni` only in Bengali script, so the pack is written by hand: `@meta.name` is the Manipuri Wikipedia's title for the language, `digits` is CLDR's `mtei` numbering system, the weekdays (Monday first, Wiktionary's day names; Wikivoyage's other spellings in `dates.weekdays_more`) and the Gregorian months are Wiktionary's and the Manipuri Wikipedia's, and the stopwords, frames, negator, `today`, `yesterday`, `tomorrow`, `this_week`, `last_week`, `next` and `last` come from Wiktionary's Manipuri entries and Wikivoyage's Manipuri phrasebook; `@meta.sources.hand` says so. It has no romanised words (no `roman` lists), no `watch` (Manipuri verbs take no person ending, and no "I watched" form was found to cite) and no `n_*_ago` templates (the count follows the noun). `translit.py` reads Meitei Mayek to Latin letters (`_mtei_latin`: inherent a, the lonsum letters, the nung `ꯪ` as `ang`, the apun iyek as the virama), so a Latin-typed query finds a Meitei Mayek page by sound.

Santali (`sat`) is written in Ol Chiki (U+1C5A-1C7D, `@meta.scripts` `["Olck"]`), a script no other language uses, so its words can never read a Hindi, Marathi or English text differently and the pack needs no marker gate. It is a machine draft with only the words a public source gave: CLDR 49.0.0 (the name, the weekdays Singe to Nyuhum, the months, which Santali takes from English), Wikipedia's "Santali language" tables (pronouns, demonstratives, question words, case markers), and Wiktionary's Santali entries (`ᱜᱳᱞᱚ` "yesterday", `ᱜᱟᱯᱟ` "tomorrow", the negators `ᱵᱟᱝ ᱵᱟᱹᱱᱩ ᱵᱟ`, the particles `ᱫᱚ ᱦᱚᱸ ᱠᱚ ᱠᱤᱱ ᱛᱟᱦᱮᱸᱡ`, the copula `ᱢᱮᱱᱟᱜᱼᱟ`). It has no `frames`, `watch`, `today`, `last`, `next` or `n_*_ago` words, because none of those sources has them, and no romanised words (Santali typed in Latin letters reaches an Ol Chiki page through `translit`, not through the pack). CLDR's native numbering system for Santali is Latin, so `digits` is `0123456789`; its default is Ol Chiki's own digits, which `textnorm` already folds. `translit.py` reads Ol Chiki as Latin letters (`_olck_latin`; see the next section).

English, Hindi, Malayalam and Chinese keep their rules in code, and a pack never changes them: a pack word that one of those languages already uses (a Roman Hindi `ki`, `na`, `kal`, the Hindi `काल` that means "era") is left out of the pack, and the Marathi `मे` (May) is never read as a month because Hindi types `में` that way. The packs of Bengali, Marathi, Telugu, Tamil and Nepali are read by the consumers below, and the Latin packs, Urdu and Persian by the same ones for a text `engaged` is in:

| Field | Read by |
|---|---|
| `dates` | `dates.when` (every key; `weekdays` only after a `last` word, `months` only with a year or a day count: a bare "Friday" or "March" is no date), `reldates` (`yesterday`, `tomorrow`, `day_before_yesterday`, `day_after_tomorrow`, `next`, `last`, `weekdays`) |
| `stopwords`, `frames` | `semantic.query_words` (stopwords, and each frame as a word run cut out of a question), `cascade` (stopwords: a name pair or content word never holds one), `implicit` (stopwords and one-word frames: never a subject word) |
| `negators` | `night.nli` (a line that holds one says no) |
| `markers` | `nli_model.form_of` (the form of a text that holds one, as `bn-roman`, `mr-deva`, `ta-taml`; for a Latin pack the form of a text with two, `id-latn`; not a form of `GATE`, so the model arm skips it), and the gate of the Latin packs |
| `watch` | `chat.watch_answers` (a first-person "I watched" form: the question is about the person's own watching, and the form is no topic) |

## Fields

Every field except `@meta` is optional. A field that is missing means "this pack says nothing about it".

| Field | What it is for | Made by |
|---|---|---|
| `@meta` | Who the pack is (see below) | `code`, `english`, `scripts`, `status`, `reviewed` by hand; `name` and `sources.cldr` generated |
| `script` | `ranges`: the Unicode blocks of the language's own script, as `"0980-09FF"` (hex, both ends included). For a Brahmic script, `brahmic_base` (the block's first code point, as `"0980"`) and `translit`: how it is turned into Latin letters for phonetic search (see below) | `ranges` set when the pack is created; the rest by hand |
| `fold` | Characters that must match as one when text is indexed and searched | by hand, one rule at a time |
| `loanwords` | English words as the language writes them, for matching (`"phone": ["ফোন"]`) | model draft, then checked |
| `markers` | Short words that show a text is in this language: Latin-letter words for romanised text, and, for a language whose script another language shares (Marathi and Nepali with Hindi, Urdu with Arabic; Bhojpuri, Maithili and Konkani with Hindi), distinctive words in that script. No word may be a marker of two packs | model draft |
| `stopwords` | Function words dropped from a query: `script` and `roman` lists. Never a topic word | seeded from a public list, trimmed by hand |
| `frames` | `script` and `roman` lists of phrases that wrap a question and say nothing about its topic ("tell me about ..."); a phrase of one word is also a function word | model draft |
| `dates` | `weekdays` (7 names, Monday first), `months` (12 names, January first), `solar_months` (the 12 Solar Hijri names, Farvardin first; Persian only), plus lists of words, script and roman together, for `today`, `yesterday`, `tomorrow`, `day_before_yesterday`, `day_after_tomorrow`, `last_week`, `this_week`, `last_month`, `this_month`, the words `next` and `last` before a weekday, and the templates `n_days_ago`, `n_weeks_ago`, `n_months_ago`, each of which starts with `{n} ` (the count, in digits); `weekdays_more`, further spellings of the weekdays; `either`, `ahead` and `back`, a day word that means both yesterday and tomorrow and the verbs that tell which (Bhojpuri `काल्ह`); `year`, the words a month may have between it and its year (Vietnamese `năm`: "tháng 3 năm 2025"); and `not_after`, words that make a day word after them part of another phrase (Swahili `mwaka`: "mwaka jana" is last year, not yesterday; Indonesian `minggu`, `bulan`, `tahun`) | `weekdays` and `months` generated; the rest model draft |
| `digits` | The 10 digits of the language's own numbering system, 0 to 9 in order, as one string | generated |
| `negators` | Words that turn a sentence into its opposite | model draft |
| `watch` | First-person "I watched" forms (`dekhechi`, `দেখেছি`), for the question "what did I watch" | model draft |
| `models` | For each search preset, the evidence that it works for the language and the benchmark score, once measured | copied from papers with their source; scores filled only by `scripts/bench_search.py` |

`fold`, `script` and `loanwords` change what is stored in the search index, and so do the `dates` keys `reldates` reads while a page is derived (`langpack.INDEX_DATES`: it adds the days a chat turn names to its search text). They are hashed into `index_cols.FOLDS`, so editing one makes the app re-derive old indexes. All other fields only change how a question is read, so they stay out of that hash and an edit costs no re-index. A gated pack's `markers` are hashed too, with `langpack.LATIN_MIN`, `ARAB_MIN`, `DEVA_MIN`, `DEVA_GATED` and `COLLISIONS` (they decide which chat turns `reldates` reads while a page is derived). `stopwords` also decide the name keys of the graph (`cascade.names`); that table is stamped by `graph.RULE` and the stopwords themselves (`graph._rule`), not by `FOLDS`, so an edit refills the name keys.

### `script.translit`

`translit.py` reads every Brahmic letter at its offset from the start of its block, and the pack of that block (the one whose `brahmic_base` is its first code point) changes what it reads. Blocks without a pack, and Devanagari and Malayalam, read from the tables in `translit.py`. Sinhala (U+0D80) is laid out its own way, so its table is in `translit.py` too and its pack has no `brahmic_base`: the al-lakuna is its virama, the inherent a is kept, `ඟ ඬ ඳ ඹ` read ng, nd, nd, mb, and a ZWJ conjunct reads like the same letters without it.

| Key | Meaning |
|---|---|
| `schwa` | What a consonant's inherent vowel reads, and whether it is dropped as in Hindi (at the end of a word and between a vowel plus consonant and a consonant plus vowel): `"a"` keeps it, `"o-drop"` reads it o and drops it, `"a-both"` gives both the dropped and the full reading (Gujarati and Gurmukhi are typed either way). Missing: `"a"` |
| `overrides` | Code point (hex, as `"0982"`) to the Latin letters it reads. A list gives every sound the letter has, and the word gets one spelling for each (Tamil `"0B95": ["k", "g", "h"]`); a word with many such letters keeps only two spellings |
| `clusters` | A consonant, virama and consonant (hex, joined by `+`, as `"0995+09B7"`) read as one sound, or as a list of them |

Both change what is stored in the index, so an edit re-derives old indexes like the other `script` fields.

Ol Chiki (U+1C5A-1C7D) is an alphabet, not an abugida: a letter is one sound, with no inherent vowel and no virama, so it has a letter table of its own in `translit.py` and no pack key. It reads as Zide's romanisation of Santali (the Roman Santali: ᱚ ᱳ o, ᱟ a, ᱛ ᱴ t, ᱫ ᱰ d, ᱝ ng, ᱬ ᱱ n), ASCII only. A sound typed more than one way gives a spelling for each: ᱧ ny or n, ᱲ r or l, the mu ttuddag ᱸ and the mu-gaahlaa ᱺ as n or nothing, a final ᱜ g or k, ᱡ j or c, ᱵ b or p, and a final ᱭ y, i or e; the phaarkaa ᱼ joins its two words and splits them. The gaahlaa ᱹ, the relaa ᱻ and the ahad ᱽ add no letter.

Assamese (`as`) is written in the Bengali block, which Bengali's own pack reads. Its pack has no `brahmic_base`, so Bengali text reads as before; its `script.translit` is laid over Bengali's for a page that holds ৰ or ৱ (`translit.assamese`, read from the raw text: `textnorm` folds them to র and ব, so "অসমৰ" and "অসমর" meet). Such a page's Bengali-script words get a spelling for each way they are typed: শ ষ স as x or s, the inherent vowel and অ as o or a (`"schwa": "o|a-both"`: the dropped and the kept reading too), ৱ as w or b, য as j or y, ক্ষ as kh, khy, ks or x, and one reading for য় ড় ঢ় (they keep their nukta). A word may have up to 48 spellings, then only two. A Bengali page has no x, so "axom" finds only an Assamese page. The pack's `markers` hold no word of Bengali's.

### `@meta`

| Key | Meaning |
|---|---|
| `code` | The language code. Must equal the file name |
| `english` | The language's English name |
| `name` | The language's own name (from CLDR) |
| `scripts` | Unicode script codes in use, as in ISO 15924 (`Beng`, `Arab`, `Deva`, `Telu`, `Taml`, `Gujr`, `Knda`, `Orya`, `Guru`, `Sinh`, `Mtei`, `Olck`, `Latn`) |
| `status` | `machine draft`: written by a model and not checked by a native speaker. A native review would change it and fill `reviewed` |
| `reviewed` | Who checked the pack, and when. Empty while it is a machine draft |
| `sources` | Where the data came from: `cldr` is the CLDR release (`"49.0.0"`); other keys name other sources |

## Generated fields

`scripts/lang_build.py` writes `@meta.name`, `@meta.sources.cldr`, `dates.weekdays`, `dates.months` and `digits` from a CLDR JSON release, and creates a pack that does not exist yet. It keeps every other field of an existing pack. It never downloads: unpack the release and pass the folder.

```
uv run python scripts/lang_build.py --cldr path/to/cldr-json
```

The digits come from the native numbering system of the language in CLDR. The weekdays and months are the wide names of the Gregorian calendar.

`tests/test_langpack.py` runs the script again and compares the output byte for byte with the committed files, when the environment variable `KEEPFOLD_CLDR_DIR` points at the unpacked release.

### Pinned release

| | |
|---|---|
| Source | unicode-org/cldr-json, release `49.0.0` (CLDR 49), the newest stable release when the packs were made |
| File | `cldr-49.0.0-json-full.zip`, 76248823 bytes |
| URL | https://github.com/unicode-org/cldr-json/releases/download/49.0.0/cldr-49.0.0-json-full.zip |
| SHA-256 | `3b1f5d684d29c541d3acf91fe834b3fe36ae0f34775e3ee50e93558bf14ca174` |

The same hash is the digest GitHub shows for the release asset. The archive is kept outside the repository.

### Licence of the CLDR data

The names, months, weekdays and digits come from Unicode CLDR data. Copyright © 2001–2026 Unicode, Inc. Distributed under the Unicode License v3 (https://www.unicode.org/license.txt), whose permission notice follows.

> Permission is hereby granted, free of charge, to any person obtaining a copy of data files and any associated documentation (the "Data Files") or software and any associated documentation (the "Software") to deal in the Data Files or Software without restriction, including without limitation the rights to use, copy, modify, merge, publish, distribute, and/or sell copies of the Data Files or Software, and to permit persons to whom the Data Files or Software are furnished to do so, provided that either (a) this copyright and permission notice appear with all copies of the Data Files or Software, or (b) this copyright and permission notice appear in associated Documentation.
>
> THE DATA FILES AND SOFTWARE ARE PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT OF THIRD PARTY RIGHTS.
>
> IN NO EVENT SHALL THE COPYRIGHT HOLDER OR HOLDERS INCLUDED IN THIS NOTICE BE LIABLE FOR ANY CLAIM, OR ANY SPECIAL INDIRECT OR CONSEQUENTIAL DAMAGES, OR ANY DAMAGES WHATSOEVER RESULTING FROM LOSS OF USE, DATA OR PROFITS, WHETHER IN AN ACTION OF CONTRACT, NEGLIGENCE OR OTHER TORTIOUS ACTION, ARISING OUT OF OR IN CONNECTION WITH THE USE OR PERFORMANCE OF THE DATA FILES OR SOFTWARE.
>
> Except as contained in this notice, the name of a copyright holder shall not be used in advertising or otherwise to promote the sale, use or other dealings in these Data Files or Software without prior written authorization of the copyright holder.
