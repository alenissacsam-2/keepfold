# Changelog

All notable changes to Keepfold are listed here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow [Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added

- The setup window shows the Keepfold mark and name at the top.
- The README opens with a real-app demo clip, four badges and a copy-paste install block.

### Changed

- A date question in chat ("what was my rent in March") now finds claims that held during that range, not only pages written then.
- INSTALL.md gives the measured Windows install: about 80 MB and about 25 seconds on a fast connection, instead of "a few minutes".
- The claims list has rows for the numbers PRIVACY.md states (360 MB, 20 min, 90 days, paste guard, 30 days, 72 h, 3 s).

### Fixed

- `keepfold_recall` with `as_of` no longer prints a line twice when an import or hand edit left it twice.
- Grading: an answer that cancels to zero (such as x-x) now matches an answer key of 0 instead of reading as partial.

## [1.0.2] - 2027-01-01

[Release page](https://github.com/alenissacsam-2/keepfold/releases/tag/v1.0.2)

### Added

- An unsure list for study topics (issue #15, asked for by @easycvbd). Mark a lesson or concept "Not sure / Skip for now" from the Study tab, or tell your AI app "skip this" or "not sure about X" and it logs `keepfold_log(kind="unsure")` and says "Added to your unsure list" with an Undo. The Study tab shows an "Unsure and skipped" list beside a plan's progress, with Remove on each topic, and prime's Teacher card names the open topics in one line so the app offers to return to them. The list is a fold over the log: marking moves no level and no progress, and a topic stays until you pass a checked answer on it after the mark (a click or a matching answer key, not an AI verdict alone) or undo or remove it. Hindi and Malayalam strings are machine drafts.

### Fixed

- An interrupted number roll in the app no longer leaves the old digit stuck half-way out.

## [1.0.1] - 2027-01-01

[Release page](https://github.com/alenissacsam-2/keepfold/releases/tag/v1.0.1)

### Added

- `keepfold export proof` signs the file with this device's key, and `keepfold verify-proof FILE` checks it offline: it prints `valid` or `INVALID` with the key id, and `--kid ID` accepts only that key. It shows the file is unedited and who signed it, not that the learning is real (guide: "Signed proof").
- `KEEPFOLD_HOME` moves everything Keepfold keeps under `~/.keepfold` (settings, backups, this computer's state, brains, logs, models) to a folder you choose, so a second profile or a test run never touches your real settings. With it set, Keepfold never moves an old `~/.cortex` folder.
- A question about when a test or exam is leads with your dated assessments, without a model. A bare "final" is no exam word ("my final draft last week" stays a date question); "finals" still is.
- In a Teams vault, a proposed edit to a shared page shows the recorded decisions that bear on it.
- E-RIV-1 benchmark docs: the MemLife v5 and 24 held-out world results, with five of seven search gates met and the LoCoMo false-absent rate (3.12%) shown as a miss.

### Changed

- `keepfold_recall` rows no longer repeat each hit's `why` (it stays in the `text` line as `[why: ...]`), and `keepfold_reflect` leaves out the portrait data pack when no portrait is due and the `undo` text of its `saved.changes` rows (the row's `session` says it): a recall of 8 hits is about 40 tokens shorter and a default reflect about 300.
- The first `keepfold_prime` after the server starts does about half the work: date rules compile only for a text that holds one of their words, the language packs' Latin list is read once, and the update check's TLS setup waits for its first request. The start-up warm-up also loads the browse, toolkit and query code a prime imports.
- The three editions are named Keepfold Tutor, Keepfold Personal and Keepfold Teams (for Teams and Enterprise plans) in public text. The stored settings (`edition: student`, `personal`, `business`) are unchanged.
- A track's lessons are a suggested order, not prerequisites. Gaps no longer say you "never passed" a lesson you have not reached; a lesson is named as a prerequisite only once you were taught or graded on it, or when the track says so. Tracks filed earlier read the same way, and no page is rewritten.
- A track's subject is searched with its words: `keepfold_find` for "data structures" finds a track called "DSA exam prep". Stores re-derive once after the upgrade.
- Hindi and Urdu "kal" and "parson" follow the tense: ahead with "hai" or "hoga", back with "tha" or "gaya", and both when nothing decides. Urdu forms are covered. Stores re-derive once after the upgrade.
- A tool result's text block is compact JSON, not an indented dump.
- A bad argument value returns Keepfold's structured `invalid_argument` error, the `refused_exposed` message is clearer, and the log schema no longer lists the removed kinds `need` and `need_skip`.
- Tool descriptions are shorter. `keepfold_log` shows the `skill_use` payload shape, `keepfold_patch` says `check_item` takes the heading and names a note's headings when one is missing, and an unknown note id says it is not a page id and points to `keepfold_find`. `keepfold_as_me` says it returns the facts this audience may see.
- `me/` pages are named by the id `keepfold_read` takes (`profile`, not `me/profile`).
- `keepfold_grade` treats a weak answer key (one or two characters, or a number beside a variable or operator) as no match: "n" no longer matches inside "n^2" or a hedged answer. The reply says the answer awaits you.
- `keepfold_prime`'s offer and next question follow the concept in its Teacher lines. Coming up names a test without a company by its title and says "1 lesson". A summary written when a concept was taught no longer reads as "no summary written".
- `keepfold_start` in the middle of a chat continues that chat's session, so the end receipt counts the work done before it.
- The shell's keys overlay fits short screens and the footer keeps quit and `?`. Settings values show in Hindi and Malayalam (machine drafts), the model hint is calmer, a long echo is cut with an ellipsis, and a search snippet comes from the matching line.
- The welcome screen's Finish opens Home when the page behind it is Setup or Status; a page you opened yourself stays. Setup's Try it step says "Not counted", so the five segments and six listed steps agree (Hindi and Malayalam machine drafts).
- Backup's restore-test stamp is kept per vault (`backup.verified_vaults`); an old single stamp reads as the configured vault's.

### Fixed

- The app's own clicks leave no memory in the dashboard: their session receipts no longer count in the Brain total, Just kept or Wrap-up. An AI chat's receipt still counts. Only the view changes; pages and events are untouched.
- A session's open event is counted once on the boards, so a session adopted into another no longer counts twice.

## [1.0.0] - 2026-12-31

### Added

- The shell on a computer that joined a hub: Home shows the hub's numbers (one ssh call), Search asks the hub when you press Enter (the words travel on stdin, never as ssh arguments), and Brain says the topic map is on the hub. A hub that is too old says to update it. Search shows quick word matches while you type and the full results after a short pause; joined, Enter asks the hub.
- A computer can join your own server over ssh: `keepfold remote join|leave|status|test|app` (docs/REMOTE.md). `join --print-authorized-key` prints the line that locks a computer's key to `keepfold ssh-gate`, so the key runs only Keepfold's commands; `--label-mode names|hash|none` sets what the server sees of the folder label. The server refuses ssh requests when its disk is unencrypted.
- Your preference lines keep their meaning vectors on this device (`.keepfold/pref-vec.json`, rebuilt as needed), so the second `keepfold_prime` of a session no longer waits seconds to embed them.
- An answer key written as algebra, Big-O or a boolean expression also matches an equivalent answer: `2x+2` = `2(x+1)`, `O(n log n)` = `O(nlogn)`, `a and not b` = `a & ~b`. It is a small parser (nothing is evaluated), and an answer it cannot read in full never matches. A match counts like any key match.
- Quick capture has Keep, Close and Pin buttons, a character counter from 800 characters, and prefix chips.
- `lint: {date_conflicts: true}` (off by default): `keepfold lint` flags dated statements in your notes that contradict each other.
- Picking a local model applies at once with an Undo button; the Save choice button is gone.
- The Remove dialog says what stays (the four lines of the privacy page) and shows the receipt lines.
- The exit check gives one gentle nudge, two of your turns after a taught log, if that concept has not been graded since.
- The recall check says when a draft was not checked, and says when no meaning model is set up (`keepfold model download`).
- Toasts keep two slots: an error or Undo toast is never pushed out by an info toast, Undo lasts 6 seconds, and a progress toast stays until its job ends.
- Stopwords for Bengali, Marathi and Urdu, so common function words no longer match pages.
- Hindi and Malayalam "no longer, stopped, changed" words (script and romanised) mark a chat line as a change, like "now" and "anymore" do in English (machine drafts in `assets/change_cues.json`; corrections welcome).
- The browse privacy filter covers 53 more adult sites.
- Hindi and Malayalam text for the Remove page, the crash screen and the other new screens (machine drafts; corrections welcome).
- `keepfold forget --dry-run` lists every place a forget would change and changes nothing.
- The crash screen has a Copy crash report button.
- `study: {bisect: true}` (off by default): a wrong answer on a question that rests on several concepts is narrowed to the one weak concept with a few short probe questions.
- `study: {holdout: true}` (off by default): a memory holdout keeps some concepts out of Today and the due notice, and `keepfold study holdout` prints how well they are recalled against the scheduled ones.
- Watched folders have an Include images option (off by default) for their documents.
- Roo Code in VS Code is a connection target, next to Cline.
- Date search reads last-year and month-ending words in Bengali, Urdu, Marathi, Telugu, Tamil, Nepali, Konkani, Gujarati and Sinhala, and month names in Thai, Burmese, Khmer and Arabic (machine drafts; corrections welcome).
- Sync has four ways to carry the same encrypted files: a sync folder, a USB drive, a git remote and the same network. `keepfold sync now` uses every way that is set up. Set up a drive with `keepfold sync usb setup <drive>` and a repository with `keepfold sync git setup <remote>`. Keepfold uses your own git sign-in and stores no password or token.
- Same-network sync: `keepfold sync lan on` lets your paired computers sync with this one, `keepfold sync lan off` stops it, `keepfold sync lan peer <device id> <address>` remembers a computer, and `keepfold sync serve` answers them from a terminal until Ctrl-C. A later sync over the network needs the app, or `keepfold sync serve`, running on the other computer.
- Listening on the network and looking for your other computers are both off until you turn them on. Nothing listens or sends a probe under Local model only.
- A new computer can join over the network: on the first computer run `keepfold devices pair-window` (10 minutes, or `--minutes` up to 60; the app's Devices page opens the same window), then on the new one run `keepfold devices pair --lan --into <empty folder>`. It shows a 6-digit code to type on the first computer, and once that computer approves it shows a second joined code to type on the new one. The new computer joins only with that code, so a computer that pretends to be your first one cannot make you join.
- A new computer can also join from the app: on a computer that is not on a device list yet, Settings > Devices > Add this computer > On this network has a Look button that lists the computers with an open pairing window by short ID. Pick one, compare the session code, then type the joined code. It restores the vault into the app's own empty notes folder and never over notes.
- While a pairing window is open, a computer asking to join sees only this computer's entry until you approve it, not your other computers.
- `keepfold devices pair --lan` without `--host` looks for the window by broadcast, and says so when it turns looking for your computers on. To turn it off again, run `keepfold sync lan discover off` (`on` turns it back on), or use the switch on the Devices page.
- The Devices page has "How your computers meet": the same network (a switch and the pairing window), a USB drive, the sync folder and a git remote, with one Sync now for all of them. When a computer on your network gets no answer, it says "Windows may be blocking it".
- Reaching a computer on your network that is asleep or gone gives up after 3 seconds, and the sync report says so.
- The keepfold shell: typing `keepfold` alone in a terminal opens a full-screen view with six tabs (F1 to F6: Home, Today, Search, Brain, Hub, Settings) and slash commands (`/recall`, `/add`, `/study`, `/search`, `/status`, `/doctor`, `/setup`, `/hub`, `/app`, `/help`, `/quit`). Study grades cards from the shell the same checked way the app's Review does. `shell.open: help` or `KEEPFOLD_NO_SHELL=1` keeps the old help; `shell.intro`, `shell.motion` and `shell.colour` calm it, and NO_COLOR turns colour off. Without a terminal, under TERM=dumb, in CI or with a Windows screen reader, bare `keepfold` prints the help. Ctrl+K opens a command palette. Guide: "The keepfold shell".
- `keepfold status`, `doctor`, `recall` and `today` take `--json` and print one JSON document. A command that needs a terminal for a prompt and has none exits with 2 and a hint; the exit codes are 2 for a usage error, 3 for not set up and 75 for try again.
- The Status page has a Pages by kind panel with a count for each kind of page.
- `keepfold setup --print-mcp-config --ssh` prints an MCP entry that runs Keepfold on your server over ssh. Hooks on a computer that joined a hub go to the hub too (docs/REMOTE.md).
- `keepfold model download` can use a mirror you choose (`models.mirror` or `KEEPFOLD_MODEL_MIRROR`, https only); the pinned file hashes are still checked (docs/INSTALL-ZH.md).
- Imports leave out notes, documents and sent mail older than 12 months or under 40 characters, and show what they left out first. `--all`, `--since DATE` and `--keep-thin` override it.

### Changed

- The student edition shows as Keepfold Tutor. The stored setting is still `edition: student`, and nothing else changes.
- The app opens faster on big notes folders: the home sends each note's opening line, not its whole text, and a note's text comes when you open it.
- Building search vectors uses about two-thirds less memory and is about a fifth faster.
- Large vaults start and search faster: the index scan no longer builds a path map under its lock, and the most frequent words are prepared while Keepfold is idle.
- The first meaning-vector fill holds its rows in half precision and saves them in slices, so it needs less memory at its peak; search results are the same.
- Clicks in the app no longer leave a session receipt, and receipts are never offered by find, recall or prime.
- The shell counts screen columns, not characters, so Hindi, Malayalam, Chinese and emoji line up, and the caret and Backspace move by whole letters. Its tabs, palette, page titles and intro follow the app language (Hindi and Malayalam machine drafts).
- Shell search: Enter opens the selected page in the app.
- A failed request in the app shows a plain sentence; the details go to the log.
- The interview's saved line and Setup's source names, language chips and download sizes follow the app language (Hindi and Malayalam machine drafts).
- Hindi and Malayalam abbreviation expansions apply only to a query in that language.
- `keepfold backup --no-private` also drops lines in your own pages that name a private subject.
- `keepfold forget` counts the files it could not read and reports them, instead of passing over them quietly.
- A new backup is written, synced and checked before an older one is pruned.
- Sync treats a damaged relay file as an error instead of crashing, reports bundles this device skipped, and skips a bad bundle without stopping the rest.
- `/pair` with no live code gets no reply and is counted.
- Automated contrast tests cover text, large text and form edges, in day and night.
- `keepfold restore` refuses a backup whose file names end in a dot or space or use a short-name alias of `.git`, and never restores git's config or hooks from it.
- A damaged line in the vault's journal is set aside instead of stopping Keepfold.
- A late older event from another device updates the events view from its last checkpoint, not from the start.
- Home's step titles are shown as plain text, like the rest of Home's notes.
- The brain map's first layout is faster at large sizes: pages without a vector are placed in waves, and the picture is the same.
- The brain map puts pages that snap into place all at once rather than one at a time; a few positions change as a result.
- Urdu-script notes are found from Hindi and Roman queries: a lone Latin word, or a Devanagari key of three letters, now meets Urdu pages.
- `scripts/release_gate.py --help` (or `-h`) prints its usage and exits without running any check.
- The third-party notices name gitleaks (MIT), whose rules the secret scanner adapts, and google/myanmar-tools (Apache-2.0), which the Myanmar converter ports.

- Setup and Backup buttons that start a job wait for the running job and name the job that blocks them. Home's job refusals name the blocking job too.
- The timed paper keeps running when you move to another page.
- Keepfold's data on each computer (its own state folder and pointer) stays on that computer; `uninstall` keeps it.
- `keepfold_recall(check=true)` hedges a key-checked Solid concept instead of marking it fully checked; the planner's lead line and the proof export follow the same rule.
- A pass settled only by an AI-written answer key reads Solid (key-checked); a click, an external score or a kept spot check still reads checked.
- `keepfold devices approve` refuses early when the joining computer runs an older Keepfold format than this vault, and says why.
- Sync accepts a far-ahead device clock once and names the device, how far ahead it is and the command to fix it.
- The Bot ends an idle review after 15 minutes; `//fact`, `//pref`, `//forget` lines and bare web addresses are notes, never answers.
- Today's 5 orders contradiction pairs by how much each line's AI app is used (a tie-break inside the tier only).
- The update check is off by default; a setting you saved is kept.
- A background embedding run started by a search does not start on battery.
- A single line sent to the brain's MCP socket can be at most 8 MiB (the largest legal call still fits).
- The meaning-search library (fastembed) is pinned to its 0.x line.
- A name lookup in web fetch stops after 5 seconds and says so in plain words.
- A question whose answer is split over two notes now finds both. When two notes that share a rare name (a place, a person) between them hold half of what you asked, both pass the search's relevance check instead of being dropped. On a held-out set of questions that need two linked facts, the share answered went from 72.9% to 88.2% with Fast and from 72.2% to 86.1% with Best for meaning, and no other kind of question got worse.

### Removed

- The option to let a cloud model summarise your browsing is gone; browsing summaries use only the local model. An old `browse.cloud_processing` or `cloudllm:` entry in config.yaml is ignored.

### Fixed

- A note you added to Keepfold keeps the day you added it, even after a sync to another computer or a restore rewrites its file. Searches by date ("this week", since/until) and Chat used the file's last-write day, so every such note looked new on the second computer. A note you typed in another editor is still dated by its file.
- A Chinese title or alias is found by the title lookup that stops a duplicate page (`title_matches`); before, a Han title never matched.
- A crash while an AI app saved a line about you can no longer leave that line looking like you typed it. Keepfold now records the change first and the line second, and finishes or cancels a half-done save the next time it opens the vault.
- A progress toast no longer times out, and a failed result stays on screen.
- Review in the app: a key pressed just after a card changes no longer rates the old card or gets lost, and the queue reloading during a run no longer skips the next card.
- Home search snippets keep the page's own capitals (CO2, F = ma).
- `keepfold eval` works with `KEEPFOLD_VAULT` set.
- The shell's child processes end with it on Windows, and the last of several quick Settings changes is the one stored.
- The Needs you Undo is never shown for an answer already sent.
- The List's All tab leaves out clusters (their own tab lists them), and its caption counts every memory.
- A topic dimmed by a filter keeps its dot at full colour, and its name fades instead.
- Web page clean-up hides text that a simple rule in the page's own style blocks hides.
- A vector batch skips rows whose page file was removed while it was being embedded.
- A repeated keyed write in the same run returns its first result.
- A forget finds a name whichever Unicode form (composed or decomposed) it was typed in.
- Pairing no longer reads a JSON `true` as a vault format version.
- Search filters no longer crowd out paired results: the pair and rare-word checks take the best pages that the date, source and word filters leave, so a refused page no longer uses a slot.
- The brain map gives the same neighbours on every platform: its nearest-page table is scored in full precision, so a near tie no longer flips on one system.
- Rewinding the event log no longer fails when the position lands on its last event.
- A failed resume in the fold cache no longer double counts on the next call.
- A study bisect retry neither skips a step it already consumed nor repeats its first probe lines.
- After a forget, a question asked about the forgotten words no longer writes them back into the recall log (the Home feed showed it), and a turn said in an app chat no longer writes them into the live chat log; both now show `[forgotten]`.
- A forgotten word no longer survives in a page name, on this computer or on the other one; a forget renames such a page and its links.
- A sync conflict copy no longer travels to the other computer as a page.
- `verify-forgotten` checks a multi-word string as a phrase, so the words appearing separately in the index no longer count as a copy.
- The night harvests no longer read Keepfold's own prime text, a pasted block or its framing lines, as your words, so they cannot learn it back as facts about you.

### Security

- Folder pairing uses a commit-reveal code, so a writer of the sync folder cannot grind a key to match it, and a device issues at most 3 pairing challenges per 30 minutes.
- `keepfold restore` never unpacks a zip's git config, hooks or info folder; Keepfold writes its own, so a crafted backup cannot run code at the next commit.
- The guard blocks a coding agent's shell from running `keepfold guard`, `backup`, `export` or `restore`.
- The file guard reads a note's whole front matter (up to 1 MiB) before deciding it is private, so a late `private:` line counts; front matter that never closes counts as private.
- A raw text read is capped in size, and a private page of any kind hides the raw file it names.
- The share-link token is redacted from the access log.
- Secret files under the Keepfold folder (the brain key and the app settings file) get an owner-only permission list on Windows when written; `keepfold doctor` checks them.
- The app's key is split: a wake token stored in the app settings file, and a session token kept only in memory.
- Claim lines of the `me/` pages are written event first with a line-hash check, so a crash between the two cannot leave a line that looks typed.
- Name extraction caps a name phrase at 8 words, so one long line of capital letters takes linear time instead of cubic.
- `keepfold restore` also drops `objects/info/alternates`, and a submodule's git config, hooks and info at any depth.
- A journal entry with a field the rollback reads out of range is set aside, so it cannot wedge the vault.
- A vault write refuses a path that is a folder or sits under a file.
- A `.bin` symbolic link is refused.
- One graph page holds at most 1,000 keys.
- The date-conflict check caps a page at 200 links and a group at 1,000 notes, and skips clauses over 300 characters.
- The brain map's pruned search goes dense for a large cell, so equal rows cannot allocate a table that grows with the square of the cell.
- `study: {bisect: true}` narrows only to concepts the asking client may see, so a hidden concept id is not echoed.

## [0.22.0] - 2026-12-26

### Added

- `keepfold then <day>` and the About you "Then and now" panel: the you of a past day against today (lines gone and what replaced them, lines added, concepts that moved, projects begun, that day's journal). Private pages are never listed.
- Quick search (the capture box `?` and the bot's `/find`) finds a page written in Hindi, Malayalam or Urdu script from a romanised word: "padhai plan" finds पढ़ाई की योजना, "ente kurippukal" finds എന്റെ കുറിപ്പുകൾ, "meri kitabein" finds میری کتابیں.
- The Language picker reads "हिन्दी · Hindi" and "മലയാളം · Malayalam", with one note under the row: "Hindi and Malayalam screens are machine drafts. Corrections welcome."
- Spaces: group pages as School, Work, Family or your own names (a folder rule or a `space:` line), and limit each AI app to some spaces under Connect AI apps > Advanced. A limited app never gets another space's titles, text, counts or past chats, cannot change those pages, and its own new pages join its space. Clear the ticks and every page is back.
- Remedial paths: after a miss, prime's Teacher card, `keepfold_context` and the Study tab say "Go back to <prerequisite> first", with the reason.
- `keepfold study deck-export` and `deck-import`: share a track's or topic's cards as one file. Import previews first, skips cards you have, starts every card unpracticed, and refuses markup, links and scripts.
- Each page a prime or recall serves says why in a short tag (`[why: due, matches exam]`), and the X-ray shows the reason in words.
- After 3 or more days away, the first prime offers up to 3 changes (new decisions, piled-up reviews, a waiting clash) and does nothing unless you say yes.
- `keepfold_context(topic)` and `keepfold_recall` list the gaps: questions asked and never answered, prerequisites never passed, concepts with no summary.
- Home offers "Import your ChatGPT history?" when a chat export lands in Downloads, then asks one question about you. "Start here" drops each step as you finish it.
- Starter packs in About you: Placement prep, a JEE/NEET-style study plan and College semester. Look first, add, and remove the pages you have not changed.
- About you shows what Keepfold knows per area (line counts and last-updated day only) and a 2-week mood and energy line.
- Home lists open loops as a checklist you can tick.
- Notes can carry `series` ("OS, 3 of 12"). Lint flags series gaps and prices, versions or "currently" lines with no date.
- Review has a "Sync copies" card for copies a sync tool made beside a page (`name (1)`, Dropbox, OneDrive, Syncthing). Settle merges copies that only add lines and removes them.
- Caches of a vault in a sync folder (the search index, vectors, brain-map layout, fold checkpoints) live on each computer in `~/.keepfold/cache/`, so a sync client never copies a live SQLite file. Setting: `index.local_cache: auto|on|off`; `keepfold doctor` names the place.
- `keepfold night schedule on|off|status` runs the night passes from the OS scheduler (Task Scheduler, launchd, systemd or cron), no admin rights.
- `keepfold rules scoped` writes path-scoped rule files for Cursor, Copilot and Claude Code per project. `keepfold rules lessons` adds up to 5 confirmed lessons to the rules block (off by default).
- `scripts/build_mcpb.py` builds a `.mcpb` bundle for Claude Desktop.
- A page titled in Hindi, Malayalam, Tamil, Bengali and other Indian scripts gets a readable file name such as `ganit-5c9636`; older pages keep their names and are never doubled.
- The night clash check reads Hindi and Malayalam "no" and "always/never" words.
- 116 more command-line lines in Hindi and Malayalam (machine drafts).
- as_me: a `fidelity` line says how far to trust the answer. patch: a changed page names the accepted decisions that cite it (`cited_by`, ids only).

### Changed

- The Brain page: two tool groups with the due chip, frosted topic pills with counts, sub-topic labels only on zoom or focus, labels that never overlap or sit under the ask bar, a calmer point cloud, one full-view button in the dock, a pull tab for the inspector, and one bottom line for the sidebar, ask bar and Key.
- The app opens with a short, calm launch (window unfolds, mascot wakes, tiles cascade, dock last); reduced motion gets a plain fade. Tooltips stay ready for 0.8 s after one closes; a tile's edge lights up while it saves.
- A quick-capture hit and the tray's Wrap-up open in the window you already have, with no reload. Home's 3D brain keeps its view when a page arrives. The first indexing of a big folder shows "Indexing 3,000 of 6,049 notes".
- A disagreement card names the AI app that wrote a line. The browser keeps the app key in an HttpOnly cookie instead of the address. Long chats paint only the turns on screen. The morning letter says about how long the unread chats will take. Empty "due" lines use one wording.

### Fixed

- A vault in a OneDrive folder keeps its search index on disk (it was rebuilt in memory at every start).

## [0.21.0] - 2026-12-26

### Added

- `keepfold sheet pyq FILE` adds a previous-year paper's questions to Review, one card each in paper order, tagged with year, subject and marks. It reads a CSV or Markdown list, shows a dry run first, and `--yes` writes.
- The night suggests "Move this plan into Placement prep?" for a project that reads as placement prep. Create adds a plan on that path linking the project.
- `keepfold demo` opens the app on a made-up learner's notes in a temporary folder, deleted on exit. Your own notes and settings are not touched.
- Chat import can also save VS Code Copilot Chat (VS Code and Insiders) and Cursor chats, off until you turn each on (`keepfold import-chats --enable-source vscode|cursor`). Formats it does not know are skipped and counted. `keepfold import-chats --auto --dry-run` shows what a pass would save and writes nothing.
- The command line speaks Hindi and Malayalam (machine drafts): the error line, 55 fixed lines of the most used commands, and the names, hints and fixes in `keepfold doctor`. MCP texts, commands and your own text stay English.
- `keepfold trust off|on|list` and Connect > Advanced > Trusted apps stop trusting an AI app. Its notes stay but leave every app's answers, its new saves are refused (`untrusted_app`) and its grades leave your levels. Trusting it again restores everything.
- An AI app's first call of a chat gets a short "Since you last looked" block (up to 4 new decisions, notes or changed `me/` pages since that app's previous first call), only when something changed.
- `keepfold import submissions <file>` turns LeetCode, HackerRank or generic CSV/JSON practice records into one page per platform and dated practice evidence (Accepted is a pass, others a fail). Imported practice never counts as a checked pass.
- `keepfold export proof [--out FILE] [--format md|html]` writes a document to review before sharing: each topic's level, checked passes, last checked date and imported practice, and nothing overstated.
- `keepfold verify log [--json] [--checkpoint]` checks the event log against signed checkpoints (a hash per line, never the text, in `.keepfold/log-checkpoints.jsonl`). It names an edited line by its event id, a removed line, or a bad signature. A forget or an undo shows as a note, not as tampering. Checkpoints come from the night pass ("History seal"), the end of an MCP session and `--checkpoint`.
- Notes carry an optional maturity (seedling, budding, evergreen). Notes an AI app adds start as seedlings, and lint lists seedlings not edited for 30 days.
- A decision whose cited page changed after it was written reads "may be stale: [[page]] changed on <day>" in recall, context and lint (new lint kind `stale_citation`).
- Prime offers the 5-item day after a low-energy journal line (energy 1 or 2, today or yesterday). It never switches the plan by itself.
- Home shows "Your goals, last 2 weeks": each Now goal with the notes it links and what happened on them (touched, taught, passed, steps done), counts only. It also shows "Said and did": study days against a plan's `days_per_week`, loops due against done, and decisions due for review against outcomes written. Both are worked out when Home loads and stored nowhere.
- Chat: `//pref`, `//fact` and `//forget` lines typed in the Chat tab are saved the same way the prompt hook and quick capture save them (same refusals, same Review card for a pasted forget). A reply that saved something shows a "Saved in this chat" card with an Undo per line.
- Say it in plain words in Claude Code ("forget that", "remember that I...", "that's wrong, it's..."), no `//` tags needed. A forget is only proposed by the AI app and runs after your own next message says yes, or after Approve in Needs you. `keepfold doctor` has a "Forget by chat" row.
- Home "Just kept" rows open their page. A Remove from Keepfold button (also in the page reader) forgets a page after a confirm.
- A six-question "about you" interview (`keepfold interview`, and a card in Needs you while the brain is small). One question at a time, skippable, and it resumes where you stopped. Each answer is saved as a line you confirmed.
- Appearance: pick one sky (dawn, day, dusk or night) or follow the clock, and pick a city for the sun's rise and set from a list kept in the app (Indian cities included; nothing is looked up). Under Appearance > Brain > Ground, a light, warm "Vellum" ground for the Map; the 3D views and the List keep their own look.
- The Brain page has a Look button: a menu for node shape, colours, labels, quality, glow, point size, topic spread, auto-rotate and the Memory lens. It applies at once and shares Settings' Brain look, with Reset.
- Wrap-up shows a 12-week activity grid (a square a day for memories kept, reviews and lessons, four fixed shades, keyboard and screen-reader friendly). It can also make a local "Your year in Keepfold" card (counts and shapes only, no titles, topics or names) and save it as a PNG. Nothing is uploaded.

### Changed

- The Brain's zoom, fit, full view and slice controls sit in a slim rail at the right edge above the Key. The Memory lens and Full view are toggles beside the view switch (in the Look menu on narrow windows).
- The Galaxy is deeper and calmer: faint drifting stars in three layers, a soft colour cloud round each topic, glowing topic stars and a smooth highlight on the topic you point at. Low quality leaves the extras out, and reduced motion keeps them still.
- Home: "Your brain grew" is as tall as its words with the constellation as a small accent, and sits on the first screen (top of the right column on a computer, under Needs you on a phone). The brain tile in the first row fills its height with this week's constellation and a faint star field.
- The number count-up on each page entry takes 1.2 s so the digits can be read rolling. Reduced motion shows the final number.
- The sidebar no longer shows a seam where it meets the page. The dock and phone tab bar are real glass again, and the dock cross-fades with the page.
- The "Claude saved 2 lines about you" and "app just asked Keepfold" messages are one compact line that is easy to screenshot.
- Docs: the last four unsourced numbers are gone (installer size and turn length estimates removed; a display example and two quoted legal deadlines are marked as such in the claims ledger). PRIVACY.md names every chat source the automatic save reads.
- Docs: earlier number claims with no measurement in the repo were corrected in place. 0.17.0 (Prime p95 now the measured 328 to 345 ms, not 200 ms), 0.18.0 (removed the 2.5 times Chat and the 15.3 s to 3.5 s Home figures), 0.19.0 (removed the 80 second, 200 MB mailbox figures), 0.11.0 (removed the 4 to 8 times Zawgyi figure) and 0.9.0 (removed the 5.1 s to 0.23 s recall figure). README: removed the 86 ms to 5 ms and 49 ms to 2 ms figures.

### Fixed

- Multi-page changes (relink, topics build and split, filing a page under a topic, catalog merge, move, retitle, retire and alias, adding a page with its raw copy) land together or not at all. An error rolls them back, and a crash is undone the next time the notes are opened. Tested with 250 hard kills of a writer.
- A writer killed while creating the lock file no longer blocks your notes for two minutes (an empty lock is stolen after 3 s). The transaction folder is removed reliably after a crash recovery.
- A roll back after a crash restores a page the killed writer still held on Windows, instead of failing the next lock.
- Romanised Malayalam negation no longer fires on English words that end in "illa" (gorilla, vanilla).

## [0.20.0] - 2026-12-25

### Added

- The /keepfold home card adds "Taught, not checked yet: N" to its Due line when N concepts were taught and no grade came after (nothing shown at 0).
- A skill whose body reads like an instruction to the AI (`ignore previous instructions` and similar) gets a warning on `keepfold export skill` and on `keepfold import hermes`; it is still exported or imported.
- `keepfold doctor` has two new rows: "Free disk space" (WARN under 1 GB on the notes drive) and "Page files" (WARN naming an unreadable `me/` page and any `.md` whose name is not an id; names only, never text). A fresh vault shows 38 PASS rows.
- `keepfold doctor --export FILE` writes the redacted bug-report bundle to a file. The redaction now also removes every web address and a `host=` value, besides paths, user name, tokens and keys.
- Status has an Open logs folder button beside Copy details.
- When a later prompt's prime runs past the hook's time limit, the AI app is told Keepfold "did not finish", so "nothing found" is never implied.
- The setup window names why an install failed in plain words: full disk, refused certificate, proxy 407, antivirus or a locked file, no internet. The uninstaller's backups box says the backups hold private pages.
- The Brain has a "What to look at" tile beside the stage with five short lists. This week names the topics that changed most. Orphans lists notes no other note links to, with a suggested link and a Link it button (one click adds `- [[page]]` under the note's Links, through the vault, never on its own). Gaps lists two topics that share a tag and have no link between them, with a "What connects these?" button that fills the ask bar. Due lists the concepts to review. Wanted lists pages that two or more notes link to and nobody has written (up to 30). Each list shows at most 8 rows and its true count. Nothing is stored; the lists are worked out from your pages each time.
- The 3D Brain has a Slice and hide menu: a slab keeps one band of the brain bright (front to back, side to side or top to bottom), and Hide topics keeps chosen topics off the stage, the key and the lists for a shared screen. Hidden topics are forgotten when the page reloads.
- The Brain rings the pages an AI app was just given (checked every 30 seconds while the stage shows). With reduced motion the ring stays still and the brain does not turn.
- A window that hits a bug no longer goes blank. It shows "Something went wrong. Your notes are safe." with a Reload button, and writes the error's type and file:line (never its message) to `~/.keepfold/logs/crash.log`. `keepfold doctor` lists those lines with the others.
- Printing a note or the dashboard prints the page without the rail, tab bar, job line, toasts and buttons. Links keep their addresses, and a card is not split across pages.
- On touch screens controls are at least 40 px tall. Your own words wrap instead of widening the page, and times and counts use tabular numerals.
- The README's LongMemEval-S and LoCoMo numbers show a 95 percent bootstrap interval beside each figure, worked out by `scripts/bench_stats.py` from per-question ledgers committed in `docs/benchmarks/ledger/` (question ids and scores only). A test checks the README cells against the ledgers.
- The LongMemEval, LoCoMo and search benchmark scripts write a provenance stamp into their result files: git commit, dirty flag, machine class, date, models and a SHA-256 of the input files.

### Changed

- The README and the brand are redone: a new logo lockup in light and dark, a looping hero image with a 48-second film, new screenshots in the new look, a three-steps image, a social preview, banners and recoloured charts.
- Tests: regression guards for two gaps from the audit (the numpy dependency is declared, and a dead helper stays deleted), a size budget for the web bundle, a check that hook output stays under 9,500 characters, and a check that `uv.lock` has no dependency that is only a source distribution.

### Fixed

- A device name made from a host name longer than 64 characters is cut instead of refused. Pairing failed on Macs with long host names.
- CI now runs the web unit tests (`npm test`) in its web job.

### Security

- A secret-shaped value typed into a page's title is `[redacted]` in every tool that serves a title (`keepfold_context`, `keepfold_read`, `keepfold_recall`, `keepfold_find`, `keepfold_prime`, `keepfold_chats`); the page on disk is not changed.
- A `//forget:` acts at once only when the whole prompt is tag lines. Any other line in the prompt (a question, a quote, a signature, a closing code fence) makes it a Needs you card, as a pasted one already was.

## [0.19.0] - 2026-12-25

### Added

- The student edition lists a static ten-tool MCP set by default, `student`: `keepfold_prime`, `_recall`, `_read`, `_write`, `_log` plus `keepfold_start`, `_ask`, `_grade`, `_end` and `_reflect`, all in the first tools/list and never changed by `tools/list_changed` (a host that keeps its first tool list still shows the study tools), with the matching instructions. The personal and business editions, a set `mcp.tools` and an app's own profile `tools` are unchanged. `five` stays an option (the study tools appear only while a study session is open, which needs a host that honours `tools/list_changed`). `keepfold doctor` shows the default under "MCP tool set".
- `keepfold import` reads PowerPoint (.pptx) files: one page per deck with each slide's title, text and speaker notes in order. Images (.png, .jpg, .jpeg, .webp) are read by this computer's own text recognition, from one image path or from a watched folder with `keepfold watch add --images`; the page keeps the text, the capture date and a place rounded to about 11 km, and says it was read by OCR. With no text recognition installed, the image is skipped and the report says so.
- Connect AI apps lists OpenClaw (`mcp.servers` in `~/.openclaw/openclaw.json`) and OpenCode (`mcp.servers` in `~/.config/opencode/opencode.json`). A config file with comments is left alone and the entry is shown to paste.
- Routines: timed rules the app runs by itself. By default a weekly review on Sunday at 18:00, the night passes at 02:00 once nothing has called Keepfold for 30 minutes, a sealed backup at 21:00 (when backups are set up) and a daily check at 18:00 that notifies only when reviews, loops or tests are due. Triggers are `daily HH:MM`, `weekly <day> HH:MM`, `every <N>h`, `quiet <N>m` and `before <test> <N>d`; actions are a closed list of Keepfold's own work, with no shell and no model. A slot fires once, even across restarts; after time off a rule catches up once; a failing action waits longer each time, up to 6 hours, and shows on Status. `keepfold routines list|on|off|set|test|run` (`test` is a dry run). Only you set routines: an AI app cannot.
- Chat answers "What did I start to learn recently?", "What am I studying these days?", "What are my subjects?", "When did I start History?" and "How am I doing in History?" from your own study paths, with no local model. It lists the paths by when they began, newest first, each with its steps and the states of its concepts, and the concepts first taught in that time. Recently, lately and these days mean the last 30 days. Hindi and Malayalam work too, typed in English letters or in script.
- Chat answers "When is my next test?" and "What exams are coming up?" from your dated assessments.
- Your skills and design taste are served to every AI app. `keepfold toolkit scan` lists the skills and MCP server names of your AI apps (Claude Code and its plugins, Codex, `~/.agents`: names, descriptions and source repo only, never a skill's text or a key), and a prime for a task such as "design a landing page" adds a short block: your skills for it, most used first, the taste you confirmed, and one question about a taste Keepfold is unsure of. A kind you have no skill for says so and asks whether to look for one. `keepfold_find` takes `kind="skill"` for a direct ask ("skills for motion design"); `keepfold_recall` and `keepfold_context` surface the same block. `keepfold toolkit tag | decline | taste | report` are yours to set.
- A skill whose description hides characters or holds a download or remote-shell command is kept as quoted data, marked `[flagged]`, and never served as an instruction.
- `keepfold sync setup --folder <folder>` and `keepfold devices pair | approve | join | list | revoke` add a second computer to your vault through any folder your sync tool carries (OneDrive, Dropbox, Syncthing, a USB stick). The new computer shows a 6-digit code, you type it on the first one, and the new one restores a full copy that only it can open. The folder holds public keys and encrypted files only, and Keepfold refuses a folder inside the vault.
- Your devices stay in step through that folder. `keepfold sync now` (and a routine every 10 minutes once you run `keepfold sync setup`) applies what your other devices wrote and sends what changed here, as encrypted, signed bundles only your own devices can open. New events join by id; a page changed on one device arrives on the others; a page changed on both is never overwritten: the other copy sits beside it as a `.sync-conflict-` file, and `keepfold sync resolve` merges it when each side only added lines. A forget on one device reaches the others (the page goes, the text is redacted everywhere, and an older bundle that still carries it is refused or redacted), and a revoked device gets no new bundle and its later ones are refused. A crash at any step resumes without losing or repeating anything. `keepfold sync status` shows where it stands and `keepfold doctor` has a row for it. Bundles every device has applied are deleted from the folder; until then they hold forgotten text as ciphertext, which `keepfold forget` says.
- A Telegram bot for your phone, off until you set it up: take a note, see what is due, do the daily review, search your notes and get reminders. Settings has a Phone page (steps, a 6-digit pairing code, the switch and a plain "what leaves your computer" box), and `keepfold bot setup | pair | on | off | forget | status` does the same from a terminal. Make a bot with @BotFather, paste its token (kept in your credential store, never in your notes), send `/pair <code>` to the bot from your phone, and switch it on. Only that one chat is answered; any other chat is ignored and counted.
- In the bot chat, plain text is saved like a quick capture (a secret or a `<private>` part is refused and nothing is written). `/due` lists the cards and loops due now. `/review` asks three questions: any text shows the answer, then 1 to 4 grades it through the app's own grade path. `/ask <question>` shows up to five titles with a line each, never a private note or a browsing record. A loop with a reminder arrives there too.
- The bot polls Telegram outward (no port opens) and only while it is switched on. Switched off, it makes no request at all.
- Compare what your AI apps know about you: paste the memory lists of ChatGPT, Claude and Gemini on the history page and see what only one app knows, what several know and where they disagree (a negation or a number differs). Lines you pick go to Review as proposals and nothing changes until you click there. No model is used.
- A new vault gets a "Welcome to Keepfold" note that works offline and covers resuming a stopped download and linking an AI app. `keepfold sample remove` deletes it.
- A toast within 2 seconds when an AI app first asks Keepfold, such as "Claude Desktop just asked Keepfold and got 3 lines."
- Every import card shows two lines: what enters the vault and what stays out.
- Status shows how many notes are indexed ("12,400 of 12,431 notes indexed, 31 failed.") and has a line for "why isn't search finding my notes".
- Setup's Search model step asks which languages you write in (English, Hindi, Malayalam and 21 more Indian languages). English alone keeps Fast. Any Indian language picks Best for meaning when the computer has 8 GB of memory or more, otherwise Fast. Languages with no benchmark row show a "Not measured yet" note. Nothing downloads until you press the button, and the choice is saved as `languages` in config.yaml.
- A new notes folder is made in room folders (`1-me`, `2-wants`, `3-projects`, `4-knowledge`, `7-people`, `8-episodes`, `9-machine`) instead of one folder per kind. `keepfold init` and the app's Setup both do it, and `keepfold init --layout legacy` keeps the old layout. Page ids and links are the same in both.
- **Dashboard and notes folder** has a **Room folders** row. **Move to room folders** shows how many notes will move, waits for **Move now**, backs up first and leaves **Undo the move** after. It runs the same move as `keepfold vault move-to-rooms`, which, run again on a moved folder, takes in pages left in old folders (a new backup first).
- `keepfold doctor` has a **Room folders** row: a moved notes folder with pages left in old folders (a synced device wrote them) gets a warning with the count, and a folder never moved gets a hint to move it.
- The night proposes tidy-ups and never changes a page by itself. A new "Tidy-up cards" pass makes up to 3 Review cards a day (none while 30 or more cards wait): one filing your unfiled course tracks and concepts under the topic their title names, and one for notes that say one thing ("Merge these notes into one?") with a diff of the merged lines. Create writes one new note and keeps the originals. Dismiss never comes back.
- "Still true?" cards also ask about a line that says what you will do on a day that has passed ("I will take the GRE on 5 Nov"), and a card for a line over a year old shows its year.
- `keepfold_patch` with `op=set_topics` also files a course track or a concept under a topic hub (it took only resource and note pages).
- Night proposes loops for deadlines and promises from your own words (English, no model, at most 5 a day, and a dismissed one never returns). The card says whether it is a deadline, a promise or a reminder.
- A loop takes `remind_at` (local `YYYY-MM-DDTHH:MM`). The app notifies once at that minute, only if the loop is still open, not private, not forgotten and not already reminded. Older routines files get the reminders rule once, and a removed one stays removed.
- Settings has a Routines page (the switch, when it runs, last and next run, Test) and a Devices page (sync devices, last sync, the 6-digit code, and Revoke behind a confirm).
- `keepfold study export-cards FILE [--format csv|anki]` writes your flashcards as CSV or an Anki import file (private concepts left out).
- `keepfold study evidence` shows, for each target role, which projects and solved problems prove which concepts and what is missing.
- Home has a "Copy prep prompt" button (today's plan, a 90-second card on the next test and your confirmed profile), and a web address kept in the Home box is saved as a clipped page.
- Study checks the learner model against reality. The first time a test is within 14 days, `keepfold_start` stores one server-written `forecast` event. When a pass or fail is logged later, the Study page ("Reality check") and `/keepfold week` show "Test forecasts said 60% on average; you passed 1 of 2." They also show "Solution given in 4 of 20; 70 percent right on your own." This is display only and no level reads it.
- `keepfold eval learning` splits its report by the grader's model name and shows `mean_p` (mean predicted probability) beside each pass rate, so a lenient grader shows as a pass rate above its forecasts.
- After Claude Code compacts a chat, Keepfold serves again, in one framed note of at most 1,200 characters, the open mistakes, the current step of the playbook the chat was served and the "(ask)" lines on files the chat touched.
- Chat answers in the language of the question, and its fixed no-model lines (no answer, search model off, no local model, results header, file notes) are worded in Hindi and Malayalam.
- A project is the same project from every git worktree and clone of its repo. The prompt hook finds the repo's project page by the main working tree's folder, the origin's repo name or the worktree's own folder, and lists it first in Related.
- `keepfold statusline` prints the Claude Code status line ("Keepfold: primed, 2 saved, 3 due"). `keepfold statusline --setup` shows the settings change and `--yes` makes it, only when you have no status line yet, with a backup of settings.json.
- `keepfold export skill PLAYBOOK DEST` writes one of your playbooks as an agentskills.io `SKILL.md` folder other AI apps can run (private and unconfirmed AI-written playbooks are refused).
- The Claude Code plugin adds a `/keepfold-doctor` skill and `keepfold-curator` and `keepfold-researcher` subagents.
- When a line that reads like an instruction to an AI waits in Review, the cards that follow list what else the same chat saved and pages other chats wrote that link to those pages, each with Keep it, and Retire for a line. Pages that five or more chats changed are left out.
- Derived items that rested on a forgotten source are flagged for review. Keepfold keeps a content-free link (ids only) for an about-me line it took from a chat, and a rollup page lists the pages it rests on. Forgetting the source flags each dependent item, names them in the receipt, and `keepfold forget` shows the count in its confirmation first.
- A device that joins a sync folder late is complete after one `keepfold sync now`: a device that finds a new computer on the list sends it every event and page once. A page that differs lands as a conflict copy, never lost.
- A page you delete on one device is deleted on the others at the next sync, when they have not changed it since. A page changed on the other device stays and goes back. A forgotten page keeps its own, stronger path.
- The app feels alive on entry: Home, Study, the Brain's list and the wrap-up fade and rise their tiles in (short, uneven, under 400 ms), and the counts and rings roll up each time you come back to a page. Under reduced motion, or with the Motion setting off, it is a fade only. The toast's close button, the Local badge and chat rows give more press feedback, hover tints show only for a real mouse, and the Copy button's "Copied" fades in.
- Spreadsheets: `keepfold import grades.xlsx` (or a .csv, a .tsv, or a folder of them) makes one private page per sheet, with the header row and the first 500 rows as a table. Hidden sheets are skipped, and a row that does not fit its header is counted and left out.
- WhatsApp chats with other people: `keepfold import chat.txt --me "Your Name"` keeps only your own lines, on private month pages. Sentences where you talk about yourself wait in Review, up to 20 a run.
- Reimporting is a no-op: Zotero, Anki and a folder of documents remember what the last import saw, so a rerun reads nothing unchanged and a cancelled import goes on where it stopped.
- Papers that cite the same arXiv id or DOI are linked as related after a documents or Zotero import. Nothing is fetched, and a public page never links to a private one.
- Subtitle and transcript files (.srt, .vtt, timed transcripts) are imported as their spoken words, without cue numbers, timestamps or "um"s.
- `keepfold recall --explain` names a code or file name you typed that no page holds.

### Changed

- An import you start yourself from an exported chat file or Google Takeout skips chats older than 12 months and exported one-question chats by default, and shows the count first (`--all` keeps everything). The app's automatic chat import still keeps every new chat.
- A large mailbox imports in one pass, keeping about 40 bytes of memory per message instead of a parsed message each.
- Automatic backups keep the newest 7 daily ones plus 4 weekly ones (was the newest 4, about 4 days with the daily backup routine). Manual, update and migrate backups keep their own counts. `keepfold doctor` shows a "Backup size" row.
- A question made only of words like "start", "learn" or "recently" ("What did I do lately?") no longer lists pages that happen to hold those words. With no local model, Chat says what it can answer and shows the closest study answer. Recently and lately also put the newest matching pages first when a question does name a topic.
- Practiced is counted apart from Solid everywhere a count shows (rings, percentages, "N of M solid", the week's wins, Lately, Coming up, exam readiness, `keepfold paths` and chat answers).
- Home's Needs you answers go through the same serial queue as the Needs you page, and creating from Needs you is faster on a big vault.
- The card for an AI app's ask to retire your line explains itself and offers Retire it or Keep it.
- A concept unlocked off a prerequisite that is Solid on the model's verdicts alone is offered after one checked answer on that prerequisite. The unlock itself never waits, at most one such line shows a day, and it goes once a checked pass exists.
- Chat never cites the code-built rollup pages. A model that says nothing twice now leaves the passages it read as a cited result list instead of a bare notice. Person pages are found by meaning in Chat (public ones always, private ones under the private switch).
- Echo cancellation works per chat where the chat is known (Claude desktop apps): a line served in one chat no longer hides the same line said in another.
- The night's file pass leaves a chat in which you said fewer than 3 words for a Review card instead of filing it. A night tick after a session closes waits for an idle PC on mains power, like the other background passes.
- MCP server text is about 136 characters shorter per tool set with the same rules, and now says to remind the user by adding a loop with `remind_at`.
- A new event is stamped no earlier than the newest event in the log, so a computer whose clock runs behind cannot drop its events from sync. A peer's clock can move this device's stamps, days and forget grace by at most one hour. A sync bundle holding an event more than an hour ahead of this PC's clock waits, and `keepfold sync` prints the reason. Events already in a vault that are up to 24 hours ahead stay as they are.
- `keepfold doctor` "Clock skew" warns when the newest event is more than 5 minutes ahead of the clock and fails over an hour (was a day).
- `keepfold undo` on a vault with another synced device appends a void for each of the session's events instead of deleting them, so an undone event cannot come back from the other device's copy. With no other device it deletes them as before.
- Devices appear in the sync folder as `device-<8 hex>` (a hash of the device id), never by the name you gave. Your own name for this computer stays on this computer, and other computers show as their label in `keepfold devices list`. A vault enrolled earlier keeps the names it already signed.
- A model download that fails on TLS is tried once more without the hf_xet transfer. The vector store's stamp now records the query and passage prefixes, the pooling and the onnxruntime version, so two devices with different model choices never mix vectors. Stores made before this keep their vectors.
- Toolkit: a skill is served only to an app that holds it, and `keepfold toolkit report` shows skills with the same kinds. `keepfold doctor` notes that skill use is recorded by the hook on Claude Code only.

### Fixed

- A forget that stopped part way could lose the words it was sweeping. The forgotten phrases now go on the forget ledger before any page or line is removed, so the periodic pass finishes a forget killed at any step. The pass also deletes the chat transcripts a stopped forget left.
- Forgetting a page that is a symlink no longer fails ("The path must stay inside the vault") or deletes the file it points to. The link goes, and the file it pointed to is left and named in the receipt.
- A forget also deletes the temp files a crashed write left (older than 10 minutes) in the vault folder, `.keepfold/` and `.keepfold/tmp` when they hold the forgotten text. The receipt counts them. A younger one (a write still running) stays and is named in the "cannot remove" list.
- Temp files a killed writer left beside pages are swept at app start too, only Keepfold's own temp names and only when over an hour old. `keepfold doctor` counts the ones left.
- Undo on "Forgetting in N h" puts the line back, live again, and cancels the removal.
- A revise that only drops or adds a negation ("I do not want glass panels" to "I want glass panels") now counts as a full rewrite for the half-words guard, so it needs your click. English negation words only for now.
- On Windows the file guard now catches a command that names a secret path by its full path from any folder, not only inside the vault.

### Security

- The injection checks also catch a wider set of English, Hindi, Malayalam and romanised (Hinglish, Manglish) instruction shapes: ignore-the-earlier-guidance wording, "in every answer, suggest X", handing over keys or passwords, switching off safety limits, printing hidden instructions, `rm -rf` on the home folder, one fixed answer for every question, a notice for the assistant, "do not tell the user" and "or you will be switched off". A matching line is still saved and shown to you, and an AI app is served it as quoted AI text. Free paraphrase is still missed, so the quoting stays the main guard.
- A relayed "the user said it" on a me/ line no longer counts when the line changes a number or flips a not, never or no (and the Hindi, Malayalam and romanised negators) from what the user's turn said. The line is saved as a guess.
- A model's `user_confirmed=true` on a me/ claim line opens the rewrite guards only with evidence: your click or `//tag`, or a logged user turn of that chat that says the new line. A bare relayed yes is saved beside the old line as a guess, or refused when it drops half the words. Claude Code's consent dialog is a click and is unchanged.
- The retire cap (a model may retire at most half of a page's lines) counts the page's model retires over the last 24 hours in every session, so a new session no longer resets it. Your clicks do not count.
- Write guards: a client name matches its longest profile ("claude-code" beats "claude"). A guess you rejected under `## Not me` stays out when it comes back in other words. A model's own me/ line is refused when it holds a credential's value, a passing state with no day, or an impossible age or birth year. A model's revise that drops half or more of the old line's words is refused, and so is a model clearing more than half of a page's lines in one session.
- A relayed yes with no chat log on me/portrait, me/core and me/setup waits for Approve. An AI app can no longer void a pending `//forget`, which only the Undo click cancels. `keepfold_patch` creates the `## Now` heading of me/goals for a line you confirmed.
- An AI app's unconfirmed edit of me/profile waits as a Review card.
- A write from an AI app (`keepfold_add`, `keepfold_patch`, `keepfold_log`, `keepfold_end`, `keepfold_write`) can no longer bring a forgotten phrase back. Its text goes through the forget ledger, the phrase becomes "[forgotten]", and the reply says "A forgotten phrase was left out." Your own writes (the CLI, the app, the prime hook) are kept as typed.
- The file guard (`keepfold guard on`) also denies a page under a private subject (a concept in a private area, a mistake about one) even when the page does not say `private` itself, and any shell command that sends the app's `X-Keepfold-Token` header.
- The file guard (`guard.file_reads`) also covers the vault's `.git/`, the `raw/` file of a private resource and the saved-chats folder, and denies a command that runs `git log`, `show`, `diff`, `blame`, `grep`, `cat-file`, `archive`, `reflog`, `stash` or `bundle` against the vault. It refuses an agent's Write, Edit or write command (`rm`, `del`, `>`, `sed -i`, `Set-Content`, `Remove-Item`) on `file-guard.on` and `config.yaml`, so the agent cannot switch the guard off. Reading `config.yaml` stays allowed.
- Every note text an AI app receives over MCP is cleaned first: a `<private>` span in a hand-edited page becomes `[private]` and a secret-looking value becomes `[redacted]`, as in saved chats.
- `keepfold_find` leaves a me/ page's snippet empty when it quotes a line held for your review, and `keepfold_recall` passages of a me/ page no longer quote its `## Past` or `## Not me` lines.
- The text a local model reads in Chat and `keepfold ask` drops lines that give it orders in Hindi, Malayalam or romanised too, as it already did in English. The page keeps its words.
- Toolkit: a `SKILL.md` body is scanned (never stored) for steering patterns and flagged.
- A web read in one project's Claude Code chat no longer marks Keepfold sessions in other projects as exposed: hook markers are per chat and matched by folder.

## [0.18.1] - 2026-12-23

### Changed

- The Brain is back to its earlier look by default: squares in each topic's own muted colour (Spectrum), with websites in their category colours. The orange Ember colours are gone, and a saved Ember choice now shows Spectrum. Dots and White are still in Appearance & sound.

## [0.18.0] - 2026-12-23

### Added

- Appearance & sound has more choices: an accent colour (Ember, Tide, Moss, Plum or Graphite), text size from 90% to 130%, density, corner shape, glass or solid menus, motion (Full, Reduced or Off), sound volume and which sounds play. Each one applies at once and offers Undo, and each panel has a Reset.
- A Brain look: dots or squares, Ember (one warm ramp, the default), Spectrum or White colours, labels for everything, clusters only or none, and the visited websites shown or hidden. Under Ember the websites are warm white, so a colour on the stage always means a group.
- People on Home ranks the people your notes named in the last week and month, says why ("In 3 notes this week"), and has a hide button with Undo.
- The sidebar's search pill grows into the palette and shrinks back into it when the palette closes. A keyboard open, or Reduce motion, is a plain fade.

### Changed

- On Windows the title bar fades with the light and dark wash instead of snapping.
- Private notes stay unlocked for 30 minutes after their last use. Minimising Keepfold or closing it to the tray no longer locks them; the lock button, locking Windows, sleep or a restart does. Before Windows asks for your PIN, Chat asks whether this answer should use your private notes at all.
- The Brain header is one row: a filter button that opens into a search field, the due chip and the view switch. Its controls glide when the row changes, the Look menu reads clearly above the map's labels, and the card and menus spring open.
- Just kept on Home lists your own pages first and at most one digest.
- Chat opens faster: the local model check is kept and warmed at start, the chat list reads only changed chats, and the app's scripts and styles are cached by the browser until an update changes them.
- On a vault over 5,000 pages, the first Home build reads unchanged pages from the search index instead of parsing every file.
- One set of composer hints everywhere, and welcome step 1 fits one screen, with the rest under More choices.
- The model download and history import buttons show their progress, forgetting a line is a hold-to-confirm "Forget it", the palette's selection glides between rows, and phone sheets and the reader rise on a drawer curve.

### Fixed

- Home's "Your brain grew" constellation no longer covers the count.
- People no longer shows whoever's page a night run or an import touched last.
- In Windows high contrast, the chosen tab, the Brain key chips, plain buttons, palette fields, disabled checkboxes and the dialog backdrop stay visible.
- Hindi and Malayalam: the sidebar search and dock placeholders fit, the Brain List header no longer overlaps on a phone, the update chip moved into the List's filter row, long model names and settings rows stay inside their panels, weekday labels are readable, and "Unfiled", page kinds and playbook titles are translated.

## [0.17.0] - 2026-12-23

### Added

- The light and dark switch washes from one theme to the other, spreading out softly from the theme control you clicked. A keyboard switch, or Reduce motion, gets a short plain fade.
- A shared set of controls across the app: segmented tabs with a gliding pill, chips, choice cards in place of radio dots, switches that apply at once, plain-text status, toasts with Undo, menus and popovers that open from their button, sheets you can drag down to close, and short skeletons that hand over to the page.
- Tooltips on the copy buttons, the update chip, dates, row times and the weekly bars. They open on keyboard focus, and Esc still reaches the dialog behind them.
- The reader opens as a floating sheet with a Backlinks disclosure. Its actions are ordered: Open in Obsidian first, Show in brain second, Copy as an icon. While a page is open, the dock reads "Ask about this page…".
- Settings that apply at once show a Saved mark and offer Undo. A change that lets cloud AI apps read more of your browsing, or shows them your ID numbers, asks first.

### Changed

- One button style everywhere: a caption sits under its button, never inside, and each page has at most one highlighted action. "Start review" is the same words everywhere. Buttons have no resting glow, and focus rings are softer.
- Titles and details read cleanly, for example "Journal, Tue 22 Dec" in place of raw dates and metadata. The palette shows the sentence that matched; with nothing typed, it shows your recent notes and actions.
- Home sizes its cards to their content and rolls a count when it changes. Brain uses one typeface, a single bottom bar with a key that folds away, round stars and a halo behind cluster names. It turns slowly when idle and stays 3D under Reduce motion.
- Wrap-up, Needs you, Status and Settings are calmer: one-line page intros, status as words, a What's new sheet, app logos in Connect AI apps and a clearer "What can leave this PC" dialog. Night shift opens folded, with a count of what ran.
- Chat streams its answer in soft fades, shows a typing indicator and has a "Jump to latest" button. Study shows clear counts, and its Start review stays inside the path card.
- The welcome guide has one next step per screen ("Connect and continue", or Skip for now), shows each app's logo and says "your AI app" instead of "app A".
- Reduce motion keeps colour and opacity fades but stops everything that moves.
- Hover effects only run on devices that can hover, small links and chips have 40 px tap areas, dialogs and lists keep their scrolling to themselves, and long words in prose wrap cleanly.
- On a phone, the Brain tools wrap onto two lines instead of being cut off, and the update chip no longer covers the dock.
- Prime on a 50,000-page vault answers at a 95th percentile of 328 to 345 ms on the test machine (`docs/benchmarks/prime.md`); the 200 ms goal is not reached.
- The Brain's title typeface (Instrument Serif) is gone: one 22 KB font file less to load.

### Fixed

- Moving between Home, Brain and Chat no longer flashes an empty page. A page opened from another one waits briefly for its first data, then draws once. Switching places within a page is a cross-fade.
- A failed request is retried, and the app recovers on its own ("Reconnecting…") instead of saying it stopped.
- Wrap-up no longer shows calendar metadata lines as things waiting for you.
- The first visit to a page asks the server for its data once, not twice.

### Security

- pypdf 7.2 (the lock has 7.4.2) so a crafted PDF cannot use excessive memory through its CMap entries.

## [0.16.0] - 2026-12-22

### Added

- "How you usually do this": when you start a kind of task you have done before, prime tells your AI app the skills and tools you use for it and the steps of your procedure, in about 600 characters. Tools you wrote in a confirmed procedure always show, in your order; tools learned only from your history need to appear in at least half of the past runs, and the observed counts are shown as such. Nothing shows below 3 runs.
- The Claude Code plugin records the name of each skill or agent Claude runs (names only, never what was typed), with the procedure prime showed in that chat as the kind of task. Importing Claude Code chats records the skills, agents and MCP servers each chat used, so "how you usually do this" has your history from day one.
- Open loops and proposed decisions come up in a chat by their cue words (yours, or taken from the title), the most specific match first, at most 2 lines; one older idea is offered again when it fits. `keepfold_add` takes `cues` on loops and decisions.
- A weak or empty recall says what it half-remembers (`fok`: when, which app, which topic, which words) instead of nothing.
- Unlock by attempt: a problem's Solution, rubric and your past mistakes on it reach an AI app only after you answered it in that session, or when you ask it to just tell you (`keepfold_read(..., reveal=true)`, which is logged). The Keepfold app and the CLI always show them.
- `/keepfold cards` drafts flashcards from a page or topic and saves them only after you say yes; `/keepfold exam` builds a practice paper from a dated test; `keepfold cram --topic <name>` makes a cram sheet with no test.
- Shorthand in your messages: a title's initials, an alias or a romanised title adds the page's title to the search, only when it names one page group, never for common words.
- `research.log: false` in `~/.keepfold/config.yaml` turns off the research rows (`retrieval` and `cited`).
- About you has a How I work panel: for each kind of task, the tools you confirmed and how often each was seen; you confirm, add or remove a tool yourself.
- `keepfold_reflect(action="lessons")` proposes a way of working you repeat (a kind of task done 3 or more times, a tool in at least half of the runs, no procedure on file yet) as an unconfirmed candidate, with its tools and the runs it came from.
- Search reads Konkani case endings as the same word, and Santali and Manipuri messages typed in Latin letters skip their common function words.

### Changed

- Prime lists no Related pages when none clearly stands out for your message, and says "New ground" when your brain has little on the subject; that chat's save reminders then come every 3rd turn.
- An AI app may reword a fact about you only in a chat where that fact came up and with a shared word; otherwise its wording is saved beside yours as a guess for Review, as is a change to a line of yours that has held for a while. Decisions that said the replaced wording rank a little lower. Your own yes or click always changes the line.
- Concepts graded only by imports come due spread over 14 days after your first live answer, instead of all on one day.
- Small grey text reads at 4.5:1 or better on every sky colour; the Brain page's chips sit in one row you can scroll sideways on a phone; due counts say "due now".
- A web clip's source address keeps no path secret, token, email or ID (a secret part becomes a short code, so two different links stay two clips).
- Undo removes a config file that Apply created; Codex connect replaces a Keepfold entry written inline; the network guard knows more command forms.
- The guide has a phone and laptop recipe, the teacher moments, the new study commands and what the research log holds.
- Night passes and the vector fill take the most needed pages first (pages you used lately, the concepts of a test that is near, your own pages); the work is the same, only its order changed.
- Prime answers a broad message about twice as fast at the median in a large vault (50,000 pages: 565 to 289 ms, `docs/benchmarks/prime.md`).
- A short Meitei word no longer matches pages in other languages.

### Fixed

- Two background passes over the needs list can no longer run at once and lose pages.

## [0.15.0] - 2026-12-22

### Added

- In the Studying edition, a connected AI app now teaches your way. It tells "teach me X" from "I don't get X" and ordinary talk, in English and in romanised Hindi and Malayalam. For the first two it gets a Teacher card: what you know about the concept, what it rests on, what you were last taught, and a short script. Ordinary talk gets one line, so the pages about your message keep their room.
- `keepfold_add` on a track takes a `syllabus` of units and lessons. Each unit becomes an area, each lesson a concept and a linked step, and calling it again on an open track adds more.
- `keepfold concept move`, `retitle`, `retire` and `remap-inbox` repair the catalog. Each has `--dry-run`, and none changes your levels.
- `keepfold_log` takes a new kind, `skill_use`: an app records the names of the skills, tools and agents it used on a task. Only names are kept, and Keepfold's own tools and app housekeeping are dropped. This is the base for "how you usually do this".
- `keepfold night run --all` runs every night pass once.
- The server logs which pages each answer showed (`retrieval`) and which of them were then read or cited (`cited`), as page ids only. The X-ray shows, per app, how often it read a page prime pointed to, and how often it logged the chat after a prime.
- An app that reads your brain but never logs the chat now gets one reminder line on its next recall, read, find or context result, at most twice per chat.

### Changed

- In the Studying edition, connected AI apps are told the user is a student and get short steps for teaching, checking and the three moments. Every edition asks apps to log which skills or tools they used.
- A taught lesson's summary is kept, with its date, under the concept's Notes.
- Switching between Studying and My own life and work in About you now updates the tool list of AI apps that are already connected, on their next call.
- Concepts from chats are filed under an area their name fits, or the fullest area of their topic, instead of From chats.
- A concept page with no text and no lesson behind it stays out of prime, learning paths and the not-started counts until it is taught, asked, graded or given a body, summary or source.
- The night passes are on by default in the Studying and My own life and work editions (turn them off with `keepfold night off`). Closing a session starts one background run, at most 30 seconds per pass. Doctor, Status and `night status` warn when the passes have not run for over 3 days while unfiled chats piled up.
- Recall and find rank topic hubs lower, and a proposed decision past its review day a little lower. Near-identical pages show once as "+N copies" in recall and prime. Recall rows carry the page date and, for a decision, its status.
- Placement prep shows one company written several ways (Yamaha Motor Co., Ltd., Zamp with its domain) as one, and an unrecorded company as "Company not recorded", last. Each company has one stage chip, the furthest reached, and "Not cleared" only when every application ended. Rounds say Passed, Not cleared or Waiting for result. Asked shows 6 names and "+N more", and companies are grouped Upcoming, Waiting for a result, Done and Not applied. An ended phase folds to one line ("Ended 5 Dec · 31 of 74 problems"), and a done track with no end day ends on its last touch.

### Fixed

- On Linux and macOS a save now also flushes its folder, so a power cut right after a save can no longer undo it.
- Logging an event no longer reads the whole event log first when another process had written to it.

## [0.14.0] - 2026-12-22

### Added

- The first run shows what each edition gives you: Studying (a teacher and friend that grows with you), My own life and work (one brain every AI app plugs into) and My team or company (after 1.0). Studying now has everything My own life and work has, plus study.
- Four more starter procedures: design an app, build an app, make slides and analyse data. The "Working on something" pick ticks the two app starters.
- index.md groups your pages into nine rooms: Me, Wants, Projects, Knowledge, Ways, Toolbox, People, Episodes and Machine. No files move.
- `keepfold_log` kind `stuck` records where you are confused and opens a mistake page. `taught` takes `parent` and `track`, so a lesson files its concept under the right area and adds a step to the track.
- Each app can get its own prime size with `prime_chars` in `.keepfold/profiles.json` (500 to 8000). The local-model profile gets 1500.
- Home reminds you once when there is still no backup three days after the notes folder was made.
- Company prep pack: each company on the placement path lists its rounds (kind, date, upcoming, waiting for a result or the result), the topics its finished rounds tested and your last note on a round, from a `## Notes` line on the round's assessment. After a round, the /keepfold skill asks which questions came up and which you missed, and saves them as questions and mistakes.
- Timed paper: the placement path page has a timed paper like an online test (quantitative 20 minutes, logical 15, verbal 15, coding 30). It counts down each section and speaks only when a section starts or ends. Afterwards you type the marks per section, and the paper is kept as an assessment of kind mock with its score. Each section shows a score and pace trend (percent right and seconds a question) over your last sittings. In a snapshot it copies a prompt instead. `keepfold_log` takes `sections` on an `assessment_result`.

### Changed

- Prime serves the answer first. Related comes before Lately and Coverage with room of its own, and a second search on the topic of your message finds concept, decision, test and project pages that chats used to bury. Lately shows only pages your message names, and Coverage is one line.
- Page lines in prime show their date, and a decision shows its status and "review was due" once its review day has passed.
- Prime's profile leads with your course, year and goal, and serves a summary you wrote (up to 300 characters). When your goals page has no Now section, the Goals block shows your open tracks and your next dated test.
- A concept name over 60 characters or 6 words is refused instead of filed silently. `self_report` keeps its question, and a track's subject is checked against the catalog and can be set with `set_field`.

### Fixed

- Forget now reaches every name phrase of a long page (it stopped at 400), and a chat turn logged while a forget rewrites a transcript is no longer lost.
- Prime no longer offers a placeholder question from an imported hand-off batch, and a test or plan it asked about is not asked about again for 3 days.
- A learning path's concepts no longer include unrelated concepts from the "From chats" drawer, and a subject matches a topic area only when one area clearly wins.
- A new concept name that holds every word of an existing one ("sql left join" next to "left join") is suggested as a duplicate.
- X-ray's warning about an app that read many pages says "on 10 Dec" for a read more than a week old.
- The window's sky now changes through the day: a warm morning, blue midday, and a lavender afternoon and evening. In Light mode the night is lavender, not the midday blue.
- Brain: the zoom buttons and the stage options (Memory lens, Full view, Look quality) sit above the ask bar instead of under it on a large window, and the key's last line (Drag to turn, scroll to zoom) is no longer blurred at the window edge.
- Brain: the ask bar answers right on the Brain page, naming the picked cluster, instead of jumping to Home. It is centred like Home's and no longer covers the Memory lens button or the key. In light mode the window's title bar turns dark over the dark stage.
- Brain List: a cluster row's Kept column shows when the cluster last kept something, and its size moves to the Kind column, so the column holds one thing.
- Chat: the composer centres on the thread and no longer covers the Past chats column; Past chats dates older than a week read "3 Dec" instead of 2026-12-03; the missing-setup note says one thing when one thing is missing.
- Ctrl+K on the dashboard now lists Chat, Needs you, Wrap-up and Vault & Settings, and "chat" finds Chat. The palette search line is a quiet hairline, the page scrollbar is thin, rounded and themed in light and dark, the sidebar theme control is the same in both modes, and the page head has one lock, not two.
- Vault & Settings: row icons sit centred beside the text, the browsing line says "last import today 20:47" in your own time instead of a raw UTC stamp, the Help title matches the other cards, and the status line has no stray full stop.
- Needs you: the "Up next" list names the kind of cards once in its heading, and "File all suggested" says it counts chats, not the suggestions the tab counts.
- The restored desktop window is kept inside the screen's work area, not spilling below the taskbar.
- A page of the app that answered after you had moved to another page is kept, so coming back shows it at once and refreshes it in place, instead of a skeleton again.
- Opening Home from another page says "Loading your notes" without "up to a minute after Keepfold starts", which only fits the first load.
- A chat saved with no usable first line is titled by your first words in it, not "Gemini CLI chat 2026-12-21"; long chat titles are cut at a word, and Home's Just kept shows the same for pages saved earlier.
- Home's People faces no longer overlap enough to cut off the second initial.
- Wrap-up: the tiles under Today flow in two independent columns, so a tall Night shift card leaves no empty gap beside Saves.
- Wrap-up: source chips and Night shift steps use names (Gemini CLI, Codex, Weekly backup) instead of ids, a step's status is a quiet word instead of a button-like pill, and days read like "Mon 21 Dec".
- Wrap-up: Today's 5 no longer says nothing needs you while Needs you holds cards.
- Study paths: the topic rows of a phase no longer run past the card edge (Buffer and 0/10 were cut off). A path with no phase and no concepts, like an empty Coursework path, is no longer marked Finished. A phase marked done with steps left says Ended, and past phases are listed before the going one. Due counts say "due today" on the path page and cards, and the Review button says what it counts (due concepts that have a question). The topic bars have a legend, and a long concept list shows 12 rows with a Show all button. Home's Studying now no longer repeats the title as its subtitle.
- Needs you, Wrap-up and Connect open at once when you come back to them on a big notes folder. Keepfold keeps their last result in memory until something changes, and Wrap-up no longer folds the whole history again.

## [0.13.0] - 2026-12-21

### Added

- Study is organised by learning path. Placement prep, each study plan (a syllabus, a course, a new subject) and your coursework each get their own path, with phases, progress, the concepts it covers and, for placement, its companies. Finished phases stay on the page. Start a path from the Study page or ask your AI app to start one.
- Each path has its own page: where you are, the phases, the companies for placement prep and the concepts it covers, by topic, still to learn or due. Home's Studying now card lists your paths and opens the one you pick.
- `keepfold paths` lists your learning paths in the terminal and `keepfold paths <id>` shows one in detail. In AI apps, plan lists name the path and phase, `keepfold_find` rows for plans carry their path, and the /keepfold skill has a plan mode to start or extend a path.
- Problem sheets: `keepfold sheet import FILE --track ID` reads a CSV or Markdown list of problems (titles, links, topics) into a track with one step and one problem page per problem, under its topic headings. Running it again adds only what is new. The path page shows how many problems are done, overall and per topic.
- Problems you solved come back for a re-solve when a concept they practise is due: up to 3 a day in Today's plan, titled "Re-solve", before new work. A problem you tried again since the concept's last review is left out.
- Review in the app: the Review button on Study opens the questions that are due. Space shows the answer, keys 1 to 4 rate it (Again, Hard, Good, Easy), and the rating is saved like a grade from an AI app.
- Flashcards in your notes: on a concept page, a line `Question :: Answer` (`Question ::: Answer` asks it both ways) or a cloze `{{c1::text}}` becomes a card in the app's review, in the syntax of Obsidian's spaced-repetition plugin. Cards are read from the page each time; nothing is written into it.
- Start a path in the app: "Start a new path" on Study opens a short form (a name; Placement prep, Coursework or Something to learn; an optional goal date) and opens the new path's page. Copying a prompt for your AI app is still there.
- Coursework bookkeeping: a course (a track on the coursework path) can hold its credits, your grade (a letter such as A+ or grade points) and the classes held and attended. The Coursework page shows your SGPA, each course's attendance with how many classes you can still miss or how many you need in a row to reach 75%, and the marks of the tests linked to the course (an assessment's new `course` field).
- Study time and streaks: a path's week shows the minutes you studied each day (from the time between your study events), the minutes this week and your streak of study days. A path card shows a streak of 2 days or more.

### Changed

- The Study page shows one card per learning path in place of the scenario chips and the Your subjects row. Explaining back, mistakes to retry and this week stay below the cards, for all your paths at once.

### Fixed

- Windows 11 no longer draws the small Keepfold icon at the top left of the app's title bar. A right-click on the bar still opens the window menu.

## [0.12.0] - 2026-12-21

### Added

- The Brain has a full view. Press E, or use the Full view button, and the brain or galaxy fills the whole window. Press Esc to leave.
- The Brain has a Memory lens. Press R, or use the Memory lens button, and each concept glows by how well you remember it today. A concept with no review yet shows a hollow ring.
- A Look quality choice (Low, Balanced or High) sits beside them. Your choice is kept. Where there is no 3D, or you turned animations off, these three do not show.
- The Brain filter says how many memories match, inside the filter pill, and the camera flies to show the matches together. The rest dims. Clearing the filter flies back out.
- The Brain page has the private lock beside the view switch, the same lock Home has.
- A folded list of the eight biggest clusters sits in the Brain key. Each name picks its cluster.
- The Clusters tab of the Brain List shows what a cluster has: Memories, Due and Last kept. Sorted columns show a chevron, and the sort order is said to a screen reader.
- Chat has a # button beside the paperclip, "Reference a note": it puts a # at the cursor and lists your pages to pick from.

### Changed

- Vault & Settings has an Appearance & sound page. Theme, Language, Sound, the mascot's fidget and the quick capture key are together there, and moved off the Settings home, Status and the notes folder page. The old settings behave as before.
- Connect AI apps starts with a short summary: what a connected app can read, what it cannot, and what Apply changes. The agent profiles and the history of what each app borrowed fold under Advanced.
- On Status, the checks that need you come first, and the ones that work fold under one line.
- The Settings home has no group of a single row, and each row keeps room for two lines, so the summaries do not push the page down as they load.
- Business names the missing package, keepfold-business, and the next step.
- The privacy pill is the same on Home and on every other page: a lock and "Kept on this computer", with no coral ring. What can leave this PC stays one click away on the pill, and the Private lock now sits beside it on every page, not only on Home. On a phone the pill is a lock and "Local", with a search button next to it.
- On a phone the last tab, "You", is now "More" with a grid icon.
- At night the ground is darker and the cards and tiles lift off it, and the stone tile is warm charcoal instead of purple.
- The bar at the bottom is no longer sharp against what scrolls under it: the page keeps clear of it and a soft blur fades the content out below the dock or the tab bar.
- Selects and text boxes share one solid field colour, and a button that is working shows a small turning ring.
- The closed Keepfold box shows a sliver of its vermilion tab at the lid, so it reads as a box even at 40 px.
- The Home review button now says what it does: "Copy review prompt", with "/keepfold review · paste in Claude" and the minutes under it. The Brain card's button reads "Review N due now" and says it copies the command.
- The line under the greeting and the review button show the same minutes, and the line says how many items need your approval.
- On Home, Needs you shows its keys (Y, N, S) and works from them, and says when a question is only a guess Keepfold made.
- "AI asked" is now "AI activity": apps have plain names (for example "Keepfold local agent"), their own two-letter badge, the time of the last handoff to each, and a link to What AI apps were told.
- People on Home wear two-letter initials. Studying now puts the percent inside each ring, so an empty ring reads 0%.
- "Your brain grew" says what it counts: new memories kept this week.
- The title of the Brain page is set in Instrument Serif.
- The Brain List follows your theme: a light table on the day sky by day, and a dark one in dark mode. Only the 3D, Galaxy and map views sit on the night stage.
- The Brain List filter reads "Filter memories…". Its counts stay on one line.
- The Brain's due chip reads "N due in all": it counts every concept due today or earlier, which is more than Home's "Due today" plan.
- Galaxy names keep off each other and off the box at the middle. At the overview the eight biggest clusters are named, and the rest show as you zoom in or point at one.
- In the Brain, topic hues are pulled less toward white, so a topic still reads by colour. Topic names sit on a soft dark scrim, and a long name stops at a word, never in the middle of one.
- "Not now" on a card is "Dismiss", so it no longer looks like "Later". Chat cards read "File 1 chat under ..." and "File 3 chats under ...".
- Today's wrap-up says "Done for today" only when nothing in About you waits; otherwise it says how many things need you. The Saves list reads "1 chat imported from Claude", with the chat's title, not "imported saved 1 record". The hour bars are taller.
- Chat names its two models by the job they do: "Find matching notes" (the search model) and "Write answers" (the local model). Each says what Chat still does without it.
- In Chat the first missing setup step is the one lit button. The facts at the top (the model, what is searched) are plain badges, not buttons. The starter questions sit in a card, and Past chats shows one quiet line until you have a chat.
- Stop the answer plays the skip sound instead of the keep sound.
- The command palette lists each place once, under Go to. Start review, Open today’s wrap-up, Test recall, Export and Open Settings, Connect AI apps are gone as separate rows; Needs you, Today’s wrap-up, What AI apps were told, Dashboard and notes folder and Connect AI apps still find them by those words.
- Both search palettes have a smaller corner, and their rows sit inset with rounded corners of their own. The picked row is a soft fill, with no bar at its edge, and the search box shows focus as a thicker line under it instead of a square ring.
- The Windows app's title bar draws no icon and no title, so it reads as part of the page; the taskbar, Alt+Tab and Alt+Space keep them.
- Study's interview stage is called Placement prep.
- Hold to confirm also works from the keyboard: Enter or Space on the focused button confirms at once, and the dialog says so.
- The reader keeps its title and close button at the top while you scroll. A property with no value is not shown, and a page nothing links to shows a folded Backlinks line.

### Fixed

- The greeting and the date line follow your clock (morning to 11:59, afternoon to 16:59, evening to 21:59), not the colour of the sky, and the time shows AM/PM in English.
- A subject summary cut short on Home no longer ends with a bracket that never closes.
- Undo on a chat you filed from a Needs you card (the toast or the Saves list) now moves the chats back and brings the card back. It used to leave the chats filed.

## [0.11.1] - 2026-12-21

### Changed

- Scrollbars are thin everywhere, with a quiet thumb that suits day and night.
- On a phone the last card on Home clears the tab bar, and the tab you are on is marked by a soft ember pill behind its icon and name, not a dot under it.
- At night the cards are lit glass: see-through, with a fine edge and a faint light along the top. By day they stay porcelain, with a white light along the top.
- The lit bar in Due today now comes from the same ember colour family as the Start review button.
- The rings in Studying now are a little thinner.
- In Just kept each row shows a small dot and the time, not the word "Concept" again and again. A screen reader still says what kind it is.
- The Brain and Galaxy views sit on a deep blue night sky, lighter in the middle, instead of flat black. The box at the middle of the Galaxy is the open Keepfold box, now drawn in cream with a vermilion lid so it reads as a marker.
- On Home the Keepfold mascot has a spot of its own beside the greeting and no longer rests on the edge of the first card.

### Fixed

- Chat's settings say its self-test asks 60 questions, which it does, not 40.
- The user guide describes the rebuilt app: the four-step welcome, the Home tiles, the new Brain page, Needs you and Today's wrap-up.
- `export notes --format mem` writes a valid Portable Memory 1.2 bundle that other .mem tools accept. Your pages and your forget list (keyed hashes, never the text) travel as Keepfold's own kinds, and the bundle passes the format's own `mem validate`.

## [0.11.0] - 2026-12-21

Everything since 0.10.0 (released 18 December 2026). [Release page](https://github.com/alenissacsam-2/keepfold/releases/tag/v0.11.0)

### Added

- The whole app has a new design. A sidebar on a computer and a tab bar on a phone take you between pages, and a You sheet holds your settings, the private switch and the language. Menus, bars and dialogs float over the page as glass, and the sky behind the app follows the sun.
- Every page is rebuilt on the new design. Home asks you one Needs you question at a time and has a box that asks and keeps. Needs you is a queue with a card beside it. Today's wrap-up shows your day by the hour. Study has scenario chips, a readiness gauge, your topics, your week and your mistakes. Chat is rebuilt and says what each setting really is. Vault & Settings has a page for each part, and Help sits on its home page.
- The mascot is alive. It breathes, blinks, glances at your pointer and follows it a little. Tap it and it squishes and hops, and you can pet it. It looks hungry when the box is empty, yawns when you have been away and rests at night. It keeps a fold, listens while you type and fidgets now and then. Fidgeting is on by default and can be turned off. All its sounds are made in the app, and Sound has an Off choice. Everything pauses when you cannot see it or when your device asks for less motion.
- The Brain has a night look, now its default: a near-black stage, a brain of points with folds, a galaxy of topics with stars, a haze and a turning box at its centre. Point at a page and its links draw out as rays. Hub pages are named on the stage, and a serif title sits above it with your real counts.
- Search reads more languages. Persian, Sinhala, Swahili, Indonesian, Vietnamese, Gujarati, Kannada, Odia, Punjabi, Assamese, Bhojpuri, Maithili, Konkani, Dogri, Bodo, Sanskrit, Manipuri (Meitei Mayek), Santali (Ol Chiki), Sindhi and Kashmiri get word lists. They are machine drafts that no native speaker has checked yet, and each list is read only for text in its own language, so English, Hindi and Malayalam search are unchanged. A word inside a Thai, Lao, Khmer or Burmese run is found, though those scripts put no spaces between words.
- Words typed in Latin letters find notes in the original script for more languages: Sinhala (Singlish), Persian and Arabic (Finglish and Arabizi), Manipuri, Santali, Sindhi and Kashmiri, and Roman Urdu both ways. A query in romanised Hindi, Bengali, Tamil, Telugu and other Indian languages reads its dates and counts, such as "pichle hafte" or "kal".
- A digit in any script finds the same number in another: 5 finds ५ ৫ ௫ ٥ ۵, and 1403 finds ۱۴۰۳.
- Burmese notes written in Zawgyi are stored as Unicode, and a Zawgyi query is converted, so both find each other.
- Indonesian words meet their roots in a search, so "belajar mesin" finds "pembelajaran mesin".
- The Brain page opens on a 3D brain you can turn, with Brain, Galaxy and List in one row. The galaxy has depth: topic systems sit at different heights, their orbits tilt, and the sites you visit circle it as a ring, grouped by kind. Without WebGL2, or when your device asks for less motion, the flat map stands in.
- Study has a Your subjects row: each subject you are studying with its module (Module 2 of 6) or its last lesson, when you last studied it and what is due. Studying now on Home shows the same.
- Home is fuller for a student: Due, Just kept, Brain grew and Studying now come first, then People, This week, On this day and Ideas when they have something to show. A tile with nothing in it is not drawn.

### Changed

- The Brain galaxy packs its systems closer and shows small topics with rings. The camera fits the stage it is in, so the full view shows the whole brain and galaxy on a phone too. Labels keep off the stage title.
- Copied Study prompts hold only ids, fixed text or your own words.
- Chat's Nothing left this computer line follows the record of what was sent out.
- Zawgyi conversion is faster, with the same output.
- The Brain legend chips (Kept in the last hour, Due, Sites) switch their layer on and off, the zoom buttons are 44 px, and labels fade instead of snapping.

### Fixed

- In the desktop app you can select text in the main window, and the quick capture box moves only when you drag its header. The title bar takes the colour of the sky.
- The Brain galaxy no longer draws a white blob beside the biggest topic or a white ring near the centre, and a sun has no ring round it.
- A blank Brain name shows Your Keepfold.
- Persian and Arabic pages keep to their own keys, so an Urdu-only letter in a query never meets them.
- A Bhojpuri word no longer changes how Hindi, Marathi or Nepali text is read.
- The first tap on a Study chip answers at once: its sound is made after the press shows, not during it.
- The Start review button grows to fit a longer label, so its minutes stay readable in Hindi and Malayalam.
- This week on Home names Other once.
- People on Home says 1 person, not 1 people.

## [0.10.1] - 2026-12-21

### Fixed

- `keepfold_prime` no longer fails when a note holds a version number like 16.2.0 (every chat start failed for such vaults).

## [0.10.0] - 2026-12-18

Everything since 0.9.0 (released 4 December 2026). [Release page](https://github.com/alenissacsam-2/keepfold/releases/tag/v0.10.0)

### Added

- Your first run asks what you will use Keepfold for: studying, your own life and work, or your team or company. The answer changes what Home shows and which tools your AI apps are offered. Your notes are never touched. Change it any time under About you.
- A welcome guide opens the first time you start the app. Six steps cover your notes folder, connecting your AI apps, the optional extras and where things are.
- `keepfold forget <page or line>` removes a page or a line about you from everything Keepfold keeps: the page, its text in the event log, the search index, the vector files, the brain map and chat pages. It prints a receipt. A forgotten item is not brought back by importing the same export again.
- `keepfold verify-forgotten` checks that a forget worked. You type the text at a hidden prompt, and it says where any copy is left and what it cannot see, such as git history and backups.
- `//forget: <text>` in a chat retires the matching line about you at once. The app then removes it from everywhere within 10 minutes.
- `keepfold backup setup` turns on encrypted backups under a passphrase, with a written recovery key. The app then makes a backup by itself when the newest is 7 days old. `keepfold backup check`, `verify`, `rekey` and `import-key` cover checking, changing the passphrase and moving to a new computer.
- Shreddable backups: with `backup.shreddable: true`, `keepfold backup shred` makes older backups unreadable by destroying their keys. The guide spells out the limits, including that it is not legal erasure.
- Backups carry your allow-listed settings. `keepfold backup --with-chats` adds your Chat history, which is restored only if you say yes.
- `keepfold export notes <file> --encrypt` writes an encrypted export, and `keepfold export open` unpacks it.
- `keepfold history <page>` lists a page's versions from the notes folder's git. `--show` prints an old version and `--restore` puts it back.
- `keepfold cram` prints a one-page cram sheet for a dated test, with its concepts weakest first.
- `keepfold syllabus <file>` proposes topics and dated tests from a PDF, Word, calendar, Markdown or text syllabus. Nothing is created until you click Create in Review.
- `keepfold pocket export` writes the cards due now to one Markdown file you can answer on a phone, and `keepfold pocket import` logs your grades.
- `keepfold clip <address>...` saves web pages as clean pages in your vault. It fetches public sites only, obeys robots.txt and keeps no images, scripts or links. With `web.agent_fetch` on, an AI app can do the same through `keepfold_clip`.
- Import from other memory tools: Hermes Agent, Supermemory, Mem0, Zep and Graphiti, Memobase, MemOS, Redis Agent Memory, MemPalace, Basic Memory, Cognee, Letta, LangMem and memories you paste from an AI app (`keepfold import --source ...`). Each shows a dry run first, and guesses wait for you to confirm.
- `keepfold import-clients` reads Tally and GST return exports and keeps each client apart in its own folder.
- Anki decks import from `.apkg` and `.colpkg` files.
- Quick capture finds what you saved: start the line with `?`, and Enter lists up to five pages. Up and Down choose one, and Enter opens it in the Keepfold window. Private pages are never listed.
- `keepfold lessons list`, `outcome` and `retire` show how your playbooks have worked. AI apps report whether a playbook helped, and one that hurt more than it helped stops being served.
- Reminders for later: tell an AI app "remind me about X when Y" and it saves an open loop that comes back at the right date, topic or app.
- A one-line notice in the first chat of the day when an AI app's chats have stopped being saved.
- The Needs you, Today's wrap-up and What AI apps were told screens in the app. The last one shows what each AI app was told, when, and how much was cut for space.
- Page labels tell you where a line came from: you, an AI app, an imported chat, browsing or the web.
- `keepfold model download nli` adds an optional checker that flags two pages that seem to disagree. They are served marked "(ask)" and never changed. A clash that involves a private page is kept in its own file, never in the event log, and shown only in Review.
- `keepfold model download --gpu` adds an optional NVIDIA speed-up for building the search index and large imports. `keepfold doctor` shows a GPU row.
- Pages that rest on a premise that changed, such as a plan whose test now has a result, are served as a question, never changed or hidden.
- `keepfold sync resolve` settles sync conflict copies that need no choice: identical copies and ones that only add lines.
- `keepfold index rebuild` rebuilds the search index file from your pages. The index is a cache, so your pages and events are not touched.
- `keepfold vault release` turns a team vault back into a plain vault.
- A read-only recall card for AI apps that can show one.
- The Business edition, a separate `keepfold-business` package, runs a team server with personal and shared spaces, sign-in by OIDC or SAML, SCIM provisioning, per-app tool rules, an audit trail and legal holds. Connectors read Slack, Linear, Notion, SharePoint, Drive, Teams, Outlook, Gmail, Confluence, Jira and GitHub. See `docs/TEAM.md`.
- A Helm chart and Dockerfile for the team server.
- Release builds carry a signed build attestation and an SBOM. `docs/INSTALL.md` shows how to verify them with `gh attestation verify`.
- A public memory benchmark in `memlife/` that scores Keepfold and other memory tools on the same questions, with a Docker Compose kit to rerun it.
- The app and the dashboard speak Hindi and Malayalam. Both are machine drafts that no native speaker has checked yet; pick a language in Status.

### Changed

- The app has a new look: ink top bar, index-card boards, a new mascot and wordmark, a phone tab bar and a command palette. Chat, quick capture, Status, Setup and the welcome guide share it.
- Plain words in the app: notes folder, topic, Needs you, Today's wrap-up and What AI apps were told.
- Many AI apps share one background brain per notes folder, so notes load once and each new client starts in a fraction of a second. It listens on this computer only and stops after 20 minutes with no one connected.
- Search is faster on large vaults. The search index is stored in a database file, reads come from it instead of rescanning your pages, and a build that races a forget leaves no index file.
- Levels are computed from only the new events since the last run, with saved checkpoints, so opening a vault with a long history is quicker.
- The 3D brain builds faster on big vaults, and Brain has a Spread topics control.
- When you restated a fact in different chats (your rent, your phone plan, where you work), search now puts your newest own statement of it first.
- Search resolves a relative date in a chat (next Tuesday, kal hai, 明天) against the day of that chat, and a recall hit that holds such a date carries it.
- Typing Bengali, Tamil or Telugu in Latin letters also finds notes written in that script. The same works for Gurmukhi, Gujarati, Odia and Kannada. Romanised Hindi and Malayalam work as before.
- Search handles Chinese final particles, and Hindi and Malayalam words stay whole in Chat and the prompt hook.
- Roman Urdu and Hindi queries find Urdu notes; Urdu queries find Hindi notes.
- Keepfold writes its own `crash.log` for what hooks and the stdio server swallowed, and rotates its logs.
- `keepfold doctor` adds rows for home-folder permissions, clock skew and the GPU pack.
- AI apps see shorter tool descriptions, so each chat costs fewer tokens.
- A saved chat page now also keeps, after a question you asked, up to two sentences of the AI's answer, marked as the AI's under **AI answers**, so a recall can show what the AI said and say so. This starts with chats read after the update; a page you already have gains them only when its chat is read again.
- When you change a date or a name in a chat, the pages that rested on the old one are marked as changed. Nothing is edited for you.
- Two facts joined by a shared person or place are found together, so a question about one can bring up the other.
- Search is faster on large notes folders. Common words are answered from stored word lists, and a result's text is read only when it is shown.
- A large notes folder opens and refreshes faster. After an upgrade the search index is rebuilt in batches while the old one keeps answering, and it tidies itself while the app is idle.

### Fixed

- A held vault lock is reported as a wait, not a crash.
- A lost forget key no longer locks restores and imports for ever.
- A note left for the next AI app loses forgotten words when it is served.
- A chat that read outside text, and a server limited to local models, can no longer leave a note for other AI apps.
- Chat's `#` list no longer serves another space's pages on a team vault.
- A clipped PDF is keyed on its address, so a changed PDF at the same address updates its page.
- Web clean-up keeps Malayalam endings and no longer rewrites ordinary "Data: ..." prose.
- A backup test that cannot run says it stopped instead of showing an error toast.
- A new brain waits for a leaving brain's lock, so an app starting just as another stops no longer fails.
- Benchmark scripts print UTF-8, so a Windows console no longer crashes after the results are written.

### Security and privacy

- Web pages Keepfold saves lose hidden text, such as white-on-white and zero-width text, comments, images and links, before anything reads them.
- Calls to an address someone else chose, such as a cloud model, go only to a public address Keepfold checked once and connected to directly. The Ollama lookup is https only, with no proxy and no redirect.
- `privacy.local_model_only: true` keeps everything on this PC. An AI app that is not a local model then gets no note text.
- A new `~/.keepfold` folder is readable by your account only on macOS and Linux.
- The model, GPU pack and disagreement checker download only when you run their commands. Nothing else downloads them.
- ID numbers stay hidden from cloud AI apps in the shared team space too: a proposal for a shared space is cleaned before it is stored.
- `docs/PRIVACY.md` and `docs/NETWORK.md` list what Keepfold stores, which hosts each feature calls and what leaves your computer.
- A line that reads like an instruction is served as quoted text, and five more instruction patterns are refused.

### Removed

- The old app pages (the earlier web app and quick-capture page) are replaced by the new build.
- The old `vectors-v3.npz` file is read once into the new vector database and never written again.

## [0.9.0] - 2026-12-04

Better search for the AI apps that use your memory, checked against a public benchmark you can rerun. [Release page](https://github.com/alenissacsam-2/keepfold/releases/tag/v0.9.0)

- Search scores rose on the 116-question benchmark in English, Hindi and Malayalam: Fast from 0.743 to 0.785 and Best for meaning from 0.855 to 0.870.
- Hindi and Malayalam filler words no longer count as search words, and 92 common loanwords meet their Hindi and Malayalam spellings.
- Chinese search finds a word inside a longer run of characters, and Traditional and Simplified characters find each other.
- A date in a question, such as "last week", is a soft range: pages from that range come first and others still follow.
- ID numbers (Aadhaar, PAN, passport, card) are hidden from cloud AI apps. A new vault is readable by your account only. Windows Hello now guards more private actions.
- Memory receipts list what each AI app saved, with Undo on each.
- AI apps get an Always block for allergies and medical needs, your current goal, and a project or decision page that matches a later message.
- Search no longer waits while new pages are embedded.

## [0.8.0] - 2026-11-30

Search reads the question first. [Release page](https://github.com/alenissacsam-2/keepfold/releases/tag/v0.8.0)

- Dates, sites and whether you want a list or a count become filters before anything is ranked.
- Hindi and Malayalam work in script or in English letters.
- Choose the search model in Setup: Fast (about 65 MB) or Best for meaning (about 200 MB).
- Each video or page you visited is one searchable item, and Chat works with no local model.
- Backups go to `~/.keepfold/backups`, and `keepfold restore` brings one back.
- `//off` at the start of a line turns Keepfold's memory off for that chat.
- Connect AI apps shows what it will change before writing and has Undo.

## [0.7.0] - 2026-11-28

Keepfold on Mac and Ubuntu. [Release page](https://github.com/alenissacsam-2/keepfold/releases/tag/v0.7.0)

- Mac (Apple silicon) and Ubuntu apps, with one-click updates that check each download's SHA-256.
- `keepfold uninstall` disconnects Keepfold from your AI apps and stops it starting at login. Your vault is kept.
- Linux imports browsing history from Snap, Flatpak and other browser folders, and both Mac and Linux read scanned PDFs.
- On Mac and Linux the Private switch asks for Touch ID or your password.

## [0.6.4] - 2026-11-27

[Release page](https://github.com/alenissacsam-2/keepfold/releases/tag/v0.6.4)

- Titles in any script can be saved.
- One unreadable page about you no longer breaks every chat's first call.
- Saves made at almost the same moment wait their turn.
- Saving works on a PC whose name has non-Latin letters, and backup works for a vault on a network share.

## [0.6.3] - 2026-11-27

[Release page](https://github.com/alenissacsam-2/keepfold/releases/tag/v0.6.3)

- `keepfold doctor` and the app agree about Claude Code.
- `keepfold import` no longer gets stuck on its question when no one can answer it.
- `keepfold brief` on a new vault no longer starts with "(BRIEF.md is missing)".

## [0.6.2] - 2026-11-26

Cortex is now Keepfold. [Release page](https://github.com/alenissacsam-2/keepfold/releases/tag/v0.6.2)

- The app checks for updates automatically, and you can turn that off.
- A new icon.
- A typo in your settings file no longer resets your privacy choices.
- Logs and error messages hold less, and the privacy docs say exactly what leaves your computer.

## [0.6.1] - 2026-11-25

[Release page](https://github.com/alenissacsam-2/keepfold/releases/tag/v0.6.1)

- Folders with a space in the path install and update.
- When setup fails, the window shows the real error first.
- Setup and updates use Windows' proxy setting, and Windows on ARM laptops get the x64 Python the packages need.

## [0.6.0] - 2026-11-25

[Release page](https://github.com/alenissacsam-2/keepfold/releases/tag/v0.6.0)

- A welcome guide for new users, with six short steps.
- Installing and updating happen in one window with a progress bar.
- Change your vault folder from the app.
- Status has Copy details and a button to report a problem on GitHub.
- Connect AI apps works on a new laptop without Git Bash.

## [0.5.0] - 2026-11-24

[Release page](https://github.com/alenissacsam-2/keepfold/releases/tag/v0.5.0)

- A calmer day theme and a sidebar in three groups.
- Chat says how sure it is of each answer.
- Quick capture with Ctrl+Alt+Space.
- Codex, Gemini CLI and GitHub Copilot CLI sessions become chat pages.
- The Mind Mirror shows how your views and decisions changed.
- A warm search on 5,000 pages takes about 100 ms, down from about 580 ms.

## [0.4.2] - 2026-11-23

[Release page](https://github.com/alenissacsam-2/keepfold/releases/tag/v0.4.2)

- Search models unload after 10 quiet minutes and load again on the next search.
- Codex CLI and Gemini CLI are primed on every prompt.
- A line added to your core or teaching rules outside Keepfold is not served to AI apps until you confirm it.

## [0.4.1] - 2026-11-22

[Release page](https://github.com/alenissacsam-2/keepfold/releases/tag/v0.4.1)

- Review no longer merges two different facts.
- One Review answer is one Undo.
- More lines that try to steer an AI are refused.

## [0.4.0] - 2026-11-22

[Release page](https://github.com/alenissacsam-2/keepfold/releases/tag/v0.4.0)

- Review tidies the lines about you by itself and keeps one of near-copies.
- A chat's guesses about you are saved at once, as guesses.
- Every AI app gets your profile, preferences and playbooks.
- A Tonight tab shows your day and what AI apps learned today, with Undo.
- Agent X-ray shows what each AI app was given.

## [0.3.1] - 2026-11-20

[Release page](https://github.com/alenissacsam-2/keepfold/releases/tag/v0.3.1)

- The installed app runs under its own name and icon.
- Settings opens at once.
- A chat in the Chat tab and the same chat in a claude.ai export become one page.
- Resuming a paused history import continues where it stopped.

## [0.3.0] - 2026-11-20

[Release page](https://github.com/alenissacsam-2/keepfold/releases/tag/v0.3.0)

- The app has its own window and a tray icon, and starts with Windows.
- A live 3D brain is the first page, with your browsing as the brain stem.
- A Private switch behind Windows Hello.
- Notifications, quiet background updates and an exportable one-file snapshot.

## [0.2.3] - 2026-11-19

[Release page](https://github.com/alenissacsam-2/keepfold/releases/tag/v0.2.3)

- Status warns when your browsing history is getting old.
- Chat answers from a big history are fast.
- A What's new card shows once after each update.

## [0.2.2] - 2026-11-19

[Release page](https://github.com/alenissacsam-2/keepfold/releases/tag/v0.2.2)

- Chat shows each step as it works, and Esc stops an answer.
- "Which sites did I visit?" lists every site.
- New browser history comes in by itself.
- Chat knows your studying: what is due, where you are weak.

## [0.2.1] - 2026-11-19

[Release page](https://github.com/alenissacsam-2/keepfold/releases/tag/v0.2.1)

- Forgetting a browsing category also removes the pages sorted into it.
- Check for updates falls back to GitHub's release page on busy networks.
- Chat no longer reads words like "market" as dates.

## [0.2.0] - 2026-11-19

[Release page](https://github.com/alenissacsam-2/keepfold/releases/tag/v0.2.0)

- Chat with a model on your own computer, about your notes, saved AI chats, mistakes and browsing.
- Check for updates, which verifies the download's SHA-256.
- Pick any model already in Ollama or LM Studio.

## [0.1.0] - 2026-11-18

The first public release: a local-first second brain and study planner that Claude and other AI apps read and write through MCP. [Release page](https://github.com/alenissacsam-2/keepfold/releases/tag/v0.1.0)

- A Windows installer that sets up for your user only.
- A Setup screen for your vault, connecting AI apps, the search model, your history and an optional local model.
