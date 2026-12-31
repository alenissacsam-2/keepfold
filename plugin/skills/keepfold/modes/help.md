# Help (`/keepfold help`)
No session: do not call `keepfold_start`. `/keepfold help <word>` (for example `help study`, `help terminal`) shows only that section.

1. **Greet them.** One warm line with their name (from prime or the brief) and the time of day, for example "Good evening, Sam!" Then: "I'm Keepfold, your second brain. I remember what you study, what you get wrong and who you are, and I plan what to revise next."
2. **Show the reference below**, as written. It is the full list; don't drop rows.
3. **Close** by asking what they would like to do, and suggest three things to try: `/keepfold learn`, `/keepfold sweep`, and `/keepfold short` if it is late.

---

## Study
| Command | What it does |
|---|---|
| `/keepfold` | Home: a short map of what's due, what's coming and what's waiting, then it asks what you want |
| `/keepfold learn` | Today's plan: ask first, teach the gap, re-test. Add a topic to focus: `/keepfold learn dbms` |
| `/keepfold review` | Only what is due for a refresh |
| `/keepfold short` | Tired? At most 5 small steps, your confident misses first |
| `/keepfold sweep` | 10 mixed cold questions with "how sure? 1–4"; explanations at the end |
| `/keepfold cards <page or topic>` | Drafts flashcards, shows them, saves only the ones you say yes to |
| `/keepfold exam <test>` | A practice paper from a dated test's concepts, graded as you answer |
| `/keepfold mock` | A mock interview (coding, aptitude, HR, project rounds) with a debrief |
| `/keepfold mock bank` | Drafts STAR stories from your projects; saves one only after you approve it |
| `/keepfold log` | Records a result you report ("4/5 on the TCS aptitude test") |
| `/keepfold week` | This week's numbers |

## Second brain
| Command | What it does |
|---|---|
| `/keepfold about <topic>` (or `/keepfold <topic>`) | What you know and have about a topic |
| "what do I know about X?" | Search your whole notes folder by meaning; no command needed |
| `/keepfold capture` | Saves a source (article, PDF, video) and the ideas worth keeping |
| `/keepfold project <name>` | One project: status, decisions, next steps |
| `/keepfold plan` | Make or extend a learning path: phases, steps, linked concepts; paste a syllabus and it becomes steps |
| `/keepfold reflect` | Weekly review: confirm or drop what's waiting about you, idea clusters, spot-checks of how a chat graded you |
| `/keepfold map` | Opens the brain and lists in the Keepfold app; Obsidian's graph is Ctrl+G |

## Chats
| Command | What it does |
|---|---|
| `/keepfold save` | Saves what's worth keeping from this chat; you approve the list first |
| `/keepfold history` | Saves older Claude Code chats, a few at a time |
| `/keepfold harvest` | Distils your imported Gemini, Perplexity and Claude chats, about 10 minutes a night. It reads only your own messages and writes "What I explored" lines on topic pages. |

## About you
| Command | What it does |
|---|---|
| "save this about me" | Saves a preference or personality line, after your yes |
| `/keepfold help` | This list |

## Without any command
In every chat Keepfold already knows you from your first message, saves what's durable (facts, sources, decisions, quiz answers) and tells you when it wrote something. Each chat's changes can be undone in one step.

## Terminal (`keepfold …` in any terminal; from a source checkout, prefix `uv run`)
| Command | What it does |
|---|---|
| `today` / `brief` | Today's plan / brief, teaching contract and Today |
| `dashboard` | Opens the Keepfold app's home (starts the app if needed) |
| `paths` (`paths <id>`) | Your learning paths: where you are in each, or one in detail |
| `recall "query"` | Searches your notes folder by meaning and keywords |
| `log assessment\|result\|solved\|taught` | Records results by hand |
| `reflect` | The weekly review pack |
| `lessons outcome <playbook> <verdict>` | Record how a lesson (a playbook) worked: helped, hurt, no_effect or confounded |
| `lessons list` (`--private`, `--json`) | Every lesson: served or not (and why), its verdict counts, last use and apps |
| `lessons retire <playbook>` (`--why`) | Retire a lesson: its tag becomes playbook-past and a line joins its Past section; `undo` takes it back |
| `claims` (`--summary`, `--unasked`) | Lines about you: all, how well Keepfold knows you per page, or saved without asking |
| `chats` / `import-chats` | Past chats / import a claude.ai export |
| `clip <address>...` | Save web pages as vault pages (`--file`, `--dry-run`, `--tier`) |
| `bot` (`setup`, `pair`, `on`, `off`) | A Telegram bot for your phone: capture, what is due, the daily review |
| `import-clients <path> --source tally\|gst` | Tally exports or GST returns, one folder per client under clients/ in your notes folder (owner only by default) |
| `digest` | Review chats imported since the last digest; each topic you confirm is a touch, never a grade |
| `harvest status` | Progress of learning from your old chats, and undo commands |
| `safety-net` (`--dry-run`, `--undo`) | Record the topics and concepts your recent chats covered that the chat forgot to log |
| `fact-harvest` | Save facts you stated about yourself in recent chats as guesses about you (needs a local model already loaded) |
| `pocket export` (`--limit`, `--out`) | Write the cards due now to `Pocket review.md`, to answer on a phone |
| `pocket import [file]` | Log the grades you filled in (again, hard, good, easy); each card once |
| `syllabus <file>` | Propose topics and dated exams, quizzes and deadlines from a syllabus (.pdf, .docx, .ics, .md, .txt); nothing is saved until you click Create in Review |
| `cram [test]` (`--topic`, `--out`, `--json`) | A one-page cram sheet for a dated test, or for a topic with `--topic <name>`: its concepts, weakest first; changes nothing |
| `study export-cards <file>` (`--format csv\|anki`) / `study evidence` (`--json`) | Your flashcards as a CSV or Anki file / per open role, what your projects and solved problems prove and what is missing |
| `study deck-export <file>` (`--track` or `--topic`) / `study deck-import <file>` (`--yes`) | Share a track's or topic's cards as one deck file / preview a deck file, then add its new cards; cards you have are skipped, a card with a link or markup is refused, new cards start unpracticed |
| `statusline` (`--setup`, `--yes`) | The Claude Code status line: primed, saved today, due now; `--setup` shows the settings change, `--yes` makes it |
| `export context` | A paste-ready "about me" file for ChatGPT, Gemini or Cursor |
| `pack general\|coding\|writing\|interview\|research\|review` | A context pack (≤ 1,500 characters, or 5,000 with `--chars 5000`) to paste into a web chat |
| `undo <session>` / `void` | Revert one chat's changes / cancel one record |
| `backup` | Zip the whole notes folder |
| `restore` | Unpack a backup zip into a new or empty folder, never over a notes folder |
| `correct "<wrong>" --to "<right>"` (`--propose`) | List every place one wrong fact lives (pages, about-me lines, goals, lessons, plans) and the fixed line for each; `--propose` sends the about-me fixes to Review, where you Approve them |
| `verify-forgotten` | After a forget, check that no copy of the text is left in the notes folder or in ~/.keepfold (read-only; the report never shows the text) |
| `retire-key` | Give up a forget key that is lost for good, so restores and imports are no longer refused for it; text forgotten under it can come back |
| `verify-proof <file>` (`--kid`) | Check offline that a proof file from `export proof` is unedited and see which key signed it; compare the key id with the one the student gave you |
| `doctor` / `lint` / `relink` | Health check / notes folder problems / fix Obsidian links |
| `status` (`--json`) / `version` (`--json`) | How Keepfold stands here (notes folder, search, sync, app; changes nothing) / the version, Python, edition and install mode |
| `remote` (`join`, `leave`, `status`, `test`, `app`) | Use a Keepfold vault on your own server over ssh from this computer's AI apps (see docs/REMOTE.md) |
| `shell` | Open the full-screen Keepfold shell in the terminal (bare `keepfold` opens it too) |
| `vault release` / `vault move-to-rooms` | Turn a Keepfold Business team folder back into a plain notes folder / move your notes into room folders (a dry run until `--apply`, `--undo` goes back) |
| `migrate` | Move what Cortex (0.6.1 and older) left: settings, notes folder, AI-app connections |
| `agent-text` | Every fixed text Keepfold shows an AI app, with its size per app |
| `rollups` (`--since YYYY-MM`) | Write the week, month and year summary pages (code only, no model) |
| `eval` (`all`, `learning`, `recall`) | How well search and the study forecasts are doing |
| `topics` (`status`, `attach`, `build`, `eval`, `split`) | The topic tree |
| `concept` (`add`, `alias`, `merge`, `duplicates`) | Edit the concept list |
| `catalog sync` / `replay` | Keep the catalog in step / recompute all states |
| `model` (`download`, `build`, `status`) | The local search model |
| `index rebuild` (`--vectors`) | Rebuild the search index from your notes folder; `--vectors` also rebuilds the search vectors |
| `browse` (`scan`, `import`, `status`, `pair`, `serve`) / `llm status` | Your browsing as day pages, filtered on this laptop / the optional local LLM |
| `routines` (`list`, `on`, `off`, `set`, `test`, `run`) | The timed rules the app runs: a weekly review, the night passes, a backup |
| `devices` (`pair`, `approve`, `join`, `list`, `revoke`) | Pair a new computer with this notes folder, list your devices, revoke one |
| `sync` (`setup`, `now`, `status`, `resolve`) | Keep your own computers in step through a folder you choose (encrypted); `now` runs it at once, `resolve` settles a conflict copy |
| `trust` (`off`, `on`, `list`) | Stop trusting an AI app: what it wrote stays but is not served or counted, and it cannot write; `on` brings it back |
| `guard` (`on`, `off`, `status`) | Keep a coding agent's file tools out of your private pages (Claude Code plugin; off by default) |
| `toolkit` (`scan`, `list`, `tag`, `decline`, `taste`, `report`) | The skills and tools your AI apps have, which skill to use for which kind of task, and your taste |
| `exclude add\|list\|remove` | Folders where Keepfold stays off (e.g. a work repo) |
| `watch add\|list\|remove` | Folders (or Zotero) the app imports by itself: their new and changed files, every 10 minutes |
| `voice import` / `forget` / `kill` / `access` | Your writing samples / delete a person's page / emergency stop / what was read as you |
| `session close\|sweep` | Close leftover sessions |
| `demo` | Opens the app on a made-up notes folder in a temp folder, deleted when you close it |
| `setup` / `init` / `sample remove` / `mcp` / `uninstall` | Install, create a notes folder, remove the sample, run the server, remove the app (your notes folder stays) |

`keepfold --help` prints every command; `docs/GUIDE.md` explains each in detail.
