# Changelog

All notable changes to Keepfold are listed here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow [Semantic Versioning](https://semver.org/).

## [Unreleased]

### Changed

- Automatic backups keep the newest 7 daily ones plus 4 weekly ones (was the newest 4, about 4 days with the daily backup routine). Manual, update and migrate backups keep their own counts. `keepfold doctor` shows a "Backup size" row.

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

### Changed

- A question made only of words like "start", "learn" or "recently" ("What did I do lately?") no longer lists pages that happen to hold those words. With no local model, Chat says what it can answer and shows the closest study answer. Recently and lately also put the newest matching pages first when a question does name a topic.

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
- Chat opens about 2.5 times faster: the local model check is kept and warmed at start, the chat list reads only changed chats, and the app's scripts and styles are cached by the browser until an update changes them.
- On a vault over 5,000 pages, the first Home build reads unchanged pages from the search index instead of parsing every file (a 6,000-page test vault: 15.3 s to 3.5 s).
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
- Prime answers within 200 ms at the 95th percentile on a 50,000-page vault.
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
- Prime answers a broad message about twice as fast in a large vault (50,000 pages).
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
- Zawgyi conversion is 4 to 8 times faster, with the same output.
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
- Search no longer waits while new pages are embedded: the slowest 5% of `keepfold_recall` calls went from 5.1 s to 0.23 s on a 6,300-page vault.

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
