<h1 align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/images/brand/keepfold-lockup-dark.svg">
    <img src="docs/images/brand/keepfold-lockup-light.svg" height="72" alt="Keepfold">
  </picture>
</h1>

<!-- mcp-name: io.github.alenissacsam-2/keepfold -->

<p align="center"><b>One memory for every AI app, kept as plain files on your computer.</b></p>

<div align="center">

[![PyPI](https://img.shields.io/pypi/v/keepfold)](https://pypi.org/project/keepfold/)
[![License: MIT](https://img.shields.io/github/license/alenissacsam-2/keepfold)](LICENSE)
[![Python](https://img.shields.io/pypi/pyversions/keepfold)](https://pypi.org/project/keepfold/)
[![GitHub stars](https://img.shields.io/github/stars/alenissacsam-2/keepfold?style=flat&logo=github)](https://github.com/alenissacsam-2/keepfold/stargazers)

</div>

<p align="center">
  <img src="docs/images/keepfold-demo.webp" width="1000" alt="The real Keepfold app on a made-up demo vault. Home shows 9 reviews due and a rule waiting for a yes. The Study page lists the placement-prep path, the topics to explain back and the mistakes to retry. The Brain page then turns the notes, drawn as a field of points shaped like a brain, as the pointer drags it round.">
</p>

<p align="center"><b>Tell Claude once. Open Cursor, and it already knows.</b></p>

**Keepfold is one memory for all your AI apps. What you tell them, your notes and your decisions are kept as plain files on your own computer, and Claude, Cursor, Codex, Gemini CLI and any other app you connect read from it and add to it. A new chat starts from what you already told the last one.**

Studying? Keepfold Tutor uses the same memory to keep what you know and what you don't, pick your next question from what is due, and build reviews and study plans around your exams. The same Keepfold also works for a team. See [Who it is for](#who-it-is-for).

<p align="center">
  <b><a href="https://github.com/alenissacsam-2/keepfold/releases/latest/download/KeepfoldSetup.exe">Download for Windows</a></b>
  &nbsp;|&nbsp;
  <b><a href="#on-a-mac-from-keepfold-070">Download for Mac</a></b>
  &nbsp;|&nbsp;
  <b><a href="#on-ubuntu-from-keepfold-070">Download for Ubuntu</a></b><br>
  Free. One file. No account. Windows 10 and 11, macOS 14+ on Apple silicon, Ubuntu 24.04+.
</p>

<p align="center">Or in a terminal (<a href="#install-on-macos-and-linux">details</a>):</p>

```
uv tool install keepfold
keepfold setup
```

<p align="center">If Keepfold saves you from re-explaining yourself, a star helps other people find it.</p>

<p align="center">
  <img src="docs/images/hero-loop.webp" width="1000" alt="The Keepfold paper-box mascot on three legs: a paper slip flutters into the slot in its lid, and a folded card listing 2nd-year CS, prefers Python and exam 12 Jan slides out onto a short stack.">
</p>

Keepfold's maker uses it every day. Please [open an issue](https://github.com/alenissacsam-2/keepfold/issues) when something breaks. Questions, ideas and your setup go in [Discussions](https://github.com/alenissacsam-2/keepfold/discussions), which also has a Students section (Hindi, Malayalam and English welcome). Short films are on [YouTube](https://www.youtube.com/@Keepfold), and news goes out on [X](https://x.com/alenissacsam).

<p align="center">
  <a href="https://github.com/alenissacsam-2/keepfold/actions/workflows/ci.yml"><img src="https://github.com/alenissacsam-2/keepfold/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="https://glama.ai/mcp/servers/alenissacsam-2/keepfold"><img src="https://glama.ai/mcp/servers/alenissacsam-2/keepfold/badges/score.svg" alt="alenissacsam-2/keepfold MCP server"></a>
  <a href="https://www.tensorblock.co/mcp/servers/github-alenissacsam-2-keepfold-5ccffc21"><img src="https://mcp-index.tensorblock.co/v1/servers/github-alenissacsam-2-keepfold-5ccffc21/badge.svg" alt="Indexed on TensorBlock MCP Index"></a>
</p>

Windows may say it "protected your PC", because the installer is not code-signed yet. Click **More info**, then **Run anyway**. You can read the [source code](https://github.com/alenissacsam-2/keepfold) and check the file's SHA-256, which is on each [release page](https://github.com/alenissacsam-2/keepfold/releases/latest).

> **New in 1.0.2, the current release.** An unsure list for study topics: mark a lesson "Not sure / Skip for now" in the Study tab, or tell your AI app "not sure about X", and Keepfold keeps the topic on a list until you pass a checked answer on it. Thanks to @easycvbd for asking.
>
> **1.0.1:** Ask when a test or exam is and Keepfold leads with your dated tests, with no model. `keepfold export proof` signs a file with this computer's key and `keepfold verify-proof` checks it offline. `KEEPFOLD_HOME` keeps everything in a folder you choose. Replies to your AI apps are shorter, and the first one after a start is faster.
>
> **1.0.0:** Type `keepfold` alone in a terminal to open a full-screen shell with six tabs and slash commands. You can grade study cards in it. You can run Keepfold on your own server and join it from your other computers with `keepfold remote join`. The student edition shows as Keepfold Tutor. Sync moves your encrypted notes through a sync folder, a USB drive, a git remote or your own network. Network sync is off until you turn it on. Search reads date words in more languages and finds an answer split over two notes. `keepfold forget --dry-run` shows what a forget would change before anything changes. Hindi and Malayalam screens are machine drafts. Corrections are welcome.

<details>
<summary>Earlier releases, 0.8.0 to 0.21.0</summary>

> **0.21.0:** Home shows your goals of the last two weeks and what you did on them. Chat takes `//pref`, `//fact` and `//forget` lines, and in Claude Code you can say "forget that" in plain words; a forget runs only after you say yes. The Brain has a Look menu and a calmer Galaxy, Appearance adds skies by the time of day, and Wrap-up has an activity grid and a local year card. You can stop trusting an AI app, check your history with `keepfold verify log`, export a proof of what you know and add previous-year papers to Review. A crash in the middle of a save is now rolled back.
>
> **0.20.0:** The Brain gets a "What to look at" tile (this week, orphans, gaps, due and wanted pages) with a one-click Link it, a Slice and hide menu, and rings round the pages an AI app just read. A window that hits a bug shows a Reload page instead of going blank, `keepfold doctor` checks disk space and writes a redacted bug report with `--export`, and a failed install says why. The README has a new look and the benchmark numbers show their intervals.
>
> **0.19.0:** Pages fade in and counts roll up, a new notes folder uses room folders, and Chat answers in the language you ask in. You can export flashcards to Anki and copy a morning prep prompt, the night proposes tidy-up cards, and an optional Telegram bot takes notes and runs your daily review from a phone. Writes and forget are safer, and sync now covers late-joining computers and deletions.
>
> **0.18.0:** More ways to make Keepfold yours: an accent colour, text size, density and motion in Appearance, and a Brain look with dots or squares. On Home, Start review opens the review right there, a finished day says so, and People shows who your notes named this week. Chat and Home open faster, private notes stay unlocked for 30 minutes, and Chat asks before an answer uses them.
>
> **0.17.0:** A calmer, more polished app: the theme switch washes softly from light to dark, moving between Home, Brain and Chat no longer flashes, every page has one highlighted action, settings save at once with Undo, and widening what cloud AI apps may read now asks first.
>
> **0.16.0:** Your AI apps learn how you usually work: the skills, tools and steps you use for each kind of task, from what you do and from your Claude Code history. To-dos and decisions come up when you mention their topic, prime says "new ground" instead of listing loose pages, a fact about you changes only in the chat where it came up, and in Studying a solution comes after your attempt.
>
> **0.15.0:** In Studying, your AI apps teach your way: a Teacher card for "teach me" and "I'm stuck", and a whole course's syllabus becomes topics, concepts and steps in one call. The night passes run on their own, search ranks topic pages lower and folds near-copies, placement prep is cleaner, and saves survive a power cut on Mac and Linux.
>
> **0.14.0:** Your AI apps get the answer first: pages about your message lead the prime, with dates and decision status. Studying has everything My own life and work has, plus study, and the first run shows each edition. Four new starter procedures, nine rooms in index.md, a company prep pack and a timed online-test paper for placements, and dozens of design fixes.
>
> **0.13.0:** Study is organised by learning path: placement prep, each study plan and your coursework get their own page, and you can start one right on the Study page. Coursework keeps credits, grades and attendance and shows your SGPA and how many classes you can still miss per course. Each path shows your study minutes and streak, due questions can be reviewed inside the app, solved problems come back for a re-solve, and `keepfold sheet import` reads a problem sheet.
>
> **0.12.0:** The Brain has a full view, a Memory lens that lights each concept by how well you remember it, and a Look quality choice. Vault & Settings gains an Appearance & sound page, Connect AI apps says what an app can and cannot read before you connect it, and Status shows what needs you first. Night mode lifts the cards off a darker ground, the search palette is rounder, and on Windows the title bar blends into the page.
>
> **0.11.0:** A new design for the whole app. A sidebar on a computer and a tab bar on a phone take you between pages, menus and bars float over the page as glass, and every page is rebuilt. The mascot is alive: it breathes, follows your pointer and hops when you tap it, and you can pet it. The Brain has a night look: a 3D brain of points and a galaxy of your topics, with rays and hub names. Search reads more languages, and a query typed in Latin letters finds notes in the original script for many of them; the new word lists are machine drafts that no native speaker has checked yet. The [Search quality](#search-quality) table is unchanged.
>
> **0.10.0:** The app has a new look, with a command palette and a phone tab bar. The first run asks what you will use Keepfold for (studying, your own life and work, or your team), and the welcome guide walks you through the first steps. `keepfold forget` removes a page or a line from everything Keepfold keeps, with a receipt. Encrypted backups are optional, under a passphrase with a recovery key. You can bring in memory from other tools (Hermes Agent, Supermemory, Mem0, Zep and more), each after a dry run, and save web pages with `keepfold clip`. The search benchmark now also covers Bengali, Urdu, Marathi, Telugu, Tamil and Nepali; their numbers are in [docs/benchmarks/search.md](docs/benchmarks/search.md), and the [Search quality](#search-quality) table is unchanged.
>
> **0.9.0: AI apps search your memory better.** Anything marked *(0.9.0)* is from that release. A date in a question is a soft range, so a note from the day after "last week" still shows, marked as outside it. On the 142 answerable questions of a 150-question sample from the public LongMemEval benchmark, `keepfold_recall` finds a chat holding the answer in its top 10 for 94% of them with keyword search and 96% with Fast, and on LoCoMo's 1,536 questions it puts 90% of the evidence in its top 10. Chinese search works, and a search no longer waits while new pages are embedded. Night filing sorts your chats into topics, the app shows what each AI app saved to your memory with Undo on each, and ID numbers such as Aadhaar and PAN are hidden from cloud AI apps. The numbers are in [How well it works](#how-well-it-works).
>
> **0.8.0 rebuilt search.** Keepfold reads the dates ("last week", "in May", "the first time"), sites ("on YouTube") and lists or counts in a question before it searches, in English, Hindi and Malayalam, typed in their own script or in English letters. You can also choose the search model in Setup: **Fast** (the default, English first) or **Best for meaning** (better at meaning and at Hindi and Malayalam, with a bigger download). The numbers are in [Search quality](#search-quality), and a [one-minute film](https://youtu.be/QB6aCrqcx60) shows how it all fits together.

</details>

<details>
<summary>Known issues</summary>

> **Known issues:**
> - Spelling variants still miss sometimes. "biriyani" finds "biryani" and "video" finds "वीडियो". *(0.9.0)* 93 common loanwords such as "radio" also find their Hindi and Malayalam spellings, but a word not on that list, like "keyboard", does not find "कीबोर्ड". When your notes have both "biryani" and "biriyani", each spelling finds only its own pages.
> - *(0.11.0)* Thai, Lao, Khmer and Burmese text is matched by letter pairs, not real word breaks, so a word inside a longer run is found, but a short word can also match inside a longer one. Chinese has no list of common words such as 的 and 了 yet, and no Chinese dates such as 上周.
> - Search by meaning skips pages that score under its floor, so a question whose answer scores low and that matches nothing else comes back empty. *(0.9.0)* A search over chats that finds at least one page fills the rest of its list with the closest pages ([Long chat histories](#long-chat-histories)).
> - An AI app waits about 3 seconds for Keepfold after starting it, and most of that is Keepfold's own imports ([Start-up and indexing](#start-up-and-indexing)).
> - Keepfold's developer wrote the search benchmark's questions, so your own data will score differently.

</details>

*Keepfold was called Cortex before 0.6.2. Version 0.6.2 moves your settings, your vault folder and your AI-app connections over by itself the first time it runs; see [Coming from Cortex](docs/INSTALL.md#coming-from-cortex).*

- **It remembers for you.** Your AI chats, notes, decisions and what you read are saved by themselves, as plain notes in a folder you pick (your *vault*).
- **The AI apps you connect get your context.** Connect an app once, in a click. Keepfold plugs in through MCP, the standard way AI apps use outside tools. Claude Code, Codex CLI and Gemini CLI get your context with the first message of each chat, through a hook. Other apps get it when they call Keepfold's tools. Cursor, VS Code and Codex also get your pinned lines in a rules file.
- **It answers from your own data.** The app's Chat answers questions about your notes, chats and browsing, with sources, using an AI model on your computer. Without a local model, it answers only questions about Keepfold's own records, such as the sites you visited or what is due.
- **It stays private.** No account and no telemetry. Your notes stay on your computer. Keepfold sends nothing about you anywhere on its own: the AI apps you connect see what Keepfold hands them, and the only automatic connection is a check with GitHub for a new Keepfold version, which you can turn off.

*Every screenshot in this README shows the bundled sample vault of Sam, a made-up student, plus made-up demo data. None of it is a real person's.*

## How it works in 3 steps

![How Keepfold works: 1. Install it and pick a folder: everything lives as plain files on your computer. 2. Connect your AI apps: one click for Claude, Cursor, VS Code, Codex, Gemini CLI and more. 3. It remembers as you go: what you work on, decide and study is saved, and your next chat can pick it up. Your notes stay on your computer. No account and no telemetry.](docs/images/three-steps.png)

1. **Install it and pick a folder.** Keepfold keeps everything there.
2. **Connect your AI apps.** One click per app in the Keepfold app.
3. **It remembers as you go.** Your chats, notes and decisions are saved by themselves.

## Keepfold next to other AI memories

Each of these is a good tool built for a different job. This table only lists things you can check in their own docs. A "?" means we could not confirm it.

| | Keepfold | ChatGPT memory | Claude's memory | Basic Memory | mem0 / OpenMemory |
|---|---|---|---|---|---|
| Works across several AI apps | Yes | No, ChatGPT only | No, Claude apps only | Yes, any MCP app | Yes, any MCP app |
| Your memory as plain files on your PC | Yes | No, kept by OpenAI | No, kept by Anthropic (you can export it) | Yes, Markdown | No, a vector database |
| Free and open source | Yes, MIT | No | No | Yes, AGPL-3.0 (a paid cloud is optional) | Yes, Apache-2.0 |
| One-click Windows installer | Yes | Built into the app | Built into the app | No, installs with uv or Homebrew | No, runs on Docker |
| Local chat over your notes | Yes, with an optional local model | No, chats run in the cloud | No, chats run in the cloud | ? | No, it has a dashboard to browse memories |

<!-- Sources for the table, checked 2026-11-26. "?" means not confirmed.
ChatGPT memory: https://help.openai.com/en/articles/8590148-memory-faq and https://help.openai.com/en/articles/8983136-what-is-memory (memory described only inside ChatGPT; view and delete in Settings; remembered information is deleted "from OpenAI systems"; export not mentioned; plan availability "can vary", so we say nothing about price). Not open source: our reading, not stated on those pages.
Claude's memory: https://support.claude.com/en/articles/11817273-use-claude-s-chat-search-and-memory-to-build-on-previous-conversations (on by default on Free, Pro, Max; web, desktop and mobile; shared between Chat and Cowork; included in data exports; experimental import and export). Not open source: our reading.
Basic Memory: https://github.com/basicmachines-co/basic-memory (README: AGPL-3.0, "Free forever"; Markdown files with a SQLite index; Claude Desktop, Claude Code, Codex CLI, Cursor, VS Code, ChatGPT and Obsidian; install with "uv tool install basic-memory" or Homebrew; paid cloud $15/month). No built-in chat is described in the README, so the chat cell is "?".
mem0: https://github.com/mem0ai/mem0 (README: Apache 2.0; self-hosted server with "docker compose up").
OpenMemory: https://mem0.ai/blog/introducing-openmemory-mcp (2025 announcement: runs on your machine; any MCP client, such as Cursor, Claude Desktop, Windsurf, Cline; a vector database; Docker and an OpenAI API key; a dashboard at localhost:3000 to add, browse and delete memories). The openmemory folder was not found on mem0's main branch on this date, so its current state is unconfirmed.
-->

## Contents

- [Next to other AI memories](#keepfold-next-to-other-ai-memories)
- [Made for vibe coding](#made-for-vibe-coding)
- [Who it is for](#who-it-is-for)
- [Is my data safe?](#is-my-data-safe)
- [A tour](#a-tour)
- [Install](#install)
- [Code signing policy](#code-signing-policy)
- [FAQ](#faq)
- [Words you will see](#words-you-will-see)
- [For the curious and for developers](#for-the-curious-and-for-developers)
  - [What Keepfold does](#what-keepfold-does)
  - [The app, section by section](#the-app-section-by-section)
  - [Using it](#using-it)
  - [Privacy](#privacy)
  - [How well it works](#how-well-it-works) (and [search quality](#search-quality))
  - [How Keepfold differs](#how-keepfold-differs)
  - [How it works](#how-it-works)
  - [Local models](#local-models)
  - [Install on macOS and Linux](#install-on-macos-and-linux)
  - [Development](#development)
- [Found a problem?](#found-a-problem)
- [Thanks](#thanks)
- [MIT and Keepfold Teams](#mit-and-keepfold-teams)
- [License](#license)

## Made for vibe coding

You build with Claude Code, Cursor, Codex or Gemini CLI. Each new chat forgets your project, your stack, the way you like code written and what you already decided, so you explain it all again. Keepfold keeps those things and hands them to the app at the start of each chat.

**What an AI app gets.** Sam, the made-up student of the sample vault, types *"Add a save command to my text adventure game"*. Before the AI answers, Keepfold gives it this (a real run on the sample, shortened):

```
## Related
- [[text-adventure]] — A small terminal game: rooms in a dict, one function per command.
- [[functions]] — Functions
- [[loops]] — Loops
```

The AI starts out knowing how the game is built. Sam's sample has no coding preferences, so none show here; with yours, the lines you pinned (say, "Python 3.12, type hints, uv only") and the preferences that fit the message come first.

**What it keeps for you:**

- Your projects, coding preferences and setup (your computer and tools).
- Decisions, including ones found in your git commit messages, which **Review** asks you to confirm.
- Your Claude Code chats, saved as short project summaries, never as code.
- Lines you start with `//pref:`, `//fact:` or `//forget:` in Claude, Codex or Gemini CLI, saved as your own words.

**How it reaches each app.** You connect once in the app's **Connect AI apps**; each change is shown first and each config file is backed up.

- **Claude Code:** a small script Claude Code runs for you (a hook) adds your context to your first real message of each chat.
- **Codex CLI and Gemini CLI:** the same, through their own hooks. Codex asks you to trust a new hook once: open `/hooks` in Codex after connecting.
- **Cursor, VS Code (Copilot) and Codex:** your pinned lines also go in the rules file each app reads, with a line asking it to load the rest from Keepfold.

Cursor, VS Code, Codex and Gemini CLI see only what their profile allows: by default your pinned lines, coding preferences, setup and projects, never your journal, people pages or exams. You can change this per app.

## Who it is for

Anyone who works with AI apps every day.

- **Students:** what is due today, your repeat mistakes, mock tests, and how ready you are for the next exam.
- **Workers:** your projects, decisions and preferences, given to every coding agent, so you stop repeating yourself.
- **Researchers:** papers, notes and AI chats, searchable by meaning, with a Chat that answers from them and shows sources.

## Is my data safe?

- Your notes and chats stay on your computer, in a folder you choose.
- No account and no telemetry.
- No cloud AI model is used. An AI app sees only what Keepfold hands it.
- Notes you mark private stay out of what AI apps get. (One exception: an AI app that asks for a person's page by name gets it.)

[Read the full Privacy section.](#privacy)

## A tour

![The Keepfold Home on a sample vault in the light theme: a morning greeting with the mascot, a Needs you card holding one teaching rule to approve, 9 reviews due today with a Start review button and a week chart, and a Just kept list of concepts.](docs/images/dashboard-home.png)

**Home:** your reviews due today, a Needs you card, and what Keepfold just kept.

![The Needs you page with one card, a teaching rule "Quiz me once before you explain a new idea", saying why it is here and what approving changes, with Yes right, Not right and Later buttons and the next card waiting beside it.](docs/images/app-review.png)

**Needs you:** lines about you that wait for your click. Each card says why it is here and what a yes changes.

![The Study page: one study path, Placement prep, at 33 percent, then three cards for concepts to explain back, mistakes to retry and this week's answers.](docs/images/dashboard-study.png)

**Study:** your paths, concepts to explain back, mistakes to retry and this week's answers. It shows only if you study.

![The Brain page at night with both side panels folded away, showing the 3D brain of 38 memories in 6 clusters with its cluster labels and the view switch for Brain, Galaxy and List.](docs/images/dashboard-brain.png)

**Brain:** your notes drawn as a brain, one cluster per topic. Drag to turn it, click a page to see its links.

![The Brain page with its side panels open: a What to look at panel with the This week, Orphans, Gaps, Due and Wanted lenses and the clusters that changed, and a key with the top clusters, beside the 3D brain.](docs/images/dashboard-rails.png)

Open the side panels to see what changed this week, which notes have no links, and what is due.

![Chat answering "What should I study today?" from Keepfold's own data with no model, a list of today's plan with each concept's state, Copy and Keep as a note buttons and an Exact line under the answer.](docs/images/app-chat.png)

**Chat:** ask about your own notes and chats. With a local model it cites the pages it used; without one, as here, it answers from Keepfold's own records and says it counted them.

**Three honest answers:** [a 60-second demo](docs/demo-three-answers.md) of your rent now, your rent in March, and a blood group you never told it.

*A real run on the demo vault with Qwen 3.5 2B and the search model. A model this small can still get a detail wrong, so check the cited pages; a bigger model (4B, 9B) does better if your computer can run it.*

![Setup as six steps with a progress bar, Notes folder done and Connect AI apps next with a found app and its Connect button, then Search model and Add your history.](docs/images/app-setup.png)

**Setup:** six steps, one at a time. Every step can be skipped and done later.

![The Status page: a This computer check card, Imports clips and chats, the Edition card, the switch that saves new AI chats, and Updates.](docs/images/app-status.png)

**Status:** how each part of Keepfold is doing, and what to do when one needs you.

![Setup's Add your history step with the ChatGPT guide open, showing the three numbered steps to get the export file and an I have the file button, above the other import sources.](docs/images/app-import.png)

**Add your history:** a guide for each source, such as your old ChatGPT chats, that checks the file before anything is imported.

![The Browsing page: import status, the switch that lets cloud AI apps read browsing (off), and a three-way choice for each sensitive category such as Adult, Health and Money and banking.](docs/images/app-privacy.png)

**Browsing:** you choose who may read each kind of site you visit. The cloud switch starts off.

![The Local model page on a 16 GB laptop with no model chosen yet, the use-local-model switch off, a background-work model picker and a Download an Ollama model card.](docs/images/app-local-model.png)

**Local model:** find, download and test an AI model that runs on your computer. Optional.

<p align="center">
  <img src="docs/images/app-phone.png" width="320" alt="The Home page at phone width: greeting, a Needs you card with Not right, Yes right and Later, the Due today count with a Start review button, and a bottom bar with Home, Brain, Chat and More.">
</p>

<p align="center"><b>On a phone:</b> the same Home, with a bottom bar for Home, Brain, Chat and More.</p>

## Install

1. **Download** [KeepfoldSetup.exe](https://github.com/alenissacsam-2/keepfold/releases/latest/download/KeepfoldSetup.exe) (Windows 10 or 11).
2. **Run it.** The file is not signed, so Windows SmartScreen may say it "protected your PC": click **More info**, then **Run anyway**. Click **Install**. It needs the internet this once, for a few minutes, and no admin rights.
3. **Open Keepfold.** A welcome guide walks you through the rest.

**Let your AI assistant install it:** paste one line from [docs/AGENT-INSTALL.md](docs/AGENT-INSTALL.md).

**Connect your AI apps:** [step-by-step for each app](docs/CONNECT.md). After connecting, restart Claude Code, or fully quit and reopen the Claude desktop app.

Later, open Keepfold from the **Keepfold** shortcut on the desktop or in the Start menu. It starts with Windows and keeps running in the tray when you close the window.

**Updating:** click **Restart to update** when it appears, or **Check for updates** under **Status** → **Updates** (0.1.0 has no such button: run a newer `KeepfoldSetup.exe` once). On 0.6.1 or older, the update check can't find new releases, because the GitHub repo was renamed: download `KeepfoldSetup.exe` from the [releases page](https://github.com/alenissacsam-2/keepfold/releases/latest) once and run it. **Uninstalling:** click **Quit** in the app, then remove **Keepfold** under **Settings > Apps > Installed apps**. Your vault and `~/.keepfold` settings are kept; delete them yourself if you want them gone. Silent install options are in [docs/INSTALL.md](docs/INSTALL.md).

### On a Mac (from Keepfold 0.7.0)

For Macs with Apple silicon (M1 or later) on macOS 14 or later. Intel Macs are not supported ([why](#install-on-macos-and-linux)).

1. **Download** `Keepfold-<version>-macos-arm64.dmg` from the [latest release](https://github.com/alenissacsam-2/keepfold/releases/latest).
2. **Open it** and drag **Keepfold** onto **Applications**.
3. **Open Keepfold** from Applications. The app is not notarized by Apple, so the first time macOS says it was not opened: click **Done**, open **System Settings > Privacy & Security**, scroll down and click **Open Anyway**, then confirm with Touch ID or your password. You do this once.
4. If you opened it from Downloads or the disk image, Keepfold asks you to **Move** it to Applications first. A welcome guide then walks you through the rest.

### On Ubuntu (from Keepfold 0.7.0)

For Ubuntu 24.04 or later on a 64-bit Intel or AMD PC.

1. **Download** `keepfold_<version>_amd64.deb` from the [latest release](https://github.com/alenissacsam-2/keepfold/releases/latest).
2. **Open it** with App Center and click **Install** (it asks for your password), or in a terminal run `sudo apt install ./keepfold_*.deb` in the folder you saved it to.
3. **Open Keepfold** from the app menu. A welcome guide walks you through the rest.

**Updating on a Mac or Ubuntu:** click **Update now** under **Status** → **Updates** when a new version is out. The Mac and Ubuntu files are attached to a release about half an hour after it appears; until then Keepfold says to check again soon. **Uninstalling:** press and hold the **Hold to uninstall Keepfold** button under **Status** → **Updates**. Your vault and `~/.keepfold` settings are kept. [docs/INSTALL.md](docs/INSTALL.md) has the details.

Without the app, or as a developer: see [Install on macOS and Linux](#install-on-macos-and-linux).

## Code signing policy

The Windows installer is not signed yet. Keepfold plans to apply to SignPath Foundation for free code signing. The [code signing policy](CODE_SIGNING.md) says what will be signed and who approves it. Conduct rules for the project are in the [code of conduct](CODE_OF_CONDUCT.md).

## FAQ

**Do I need to code?** No. You install Keepfold, then click through the app. The terminal commands in this README are optional.

**Does it cost anything?** Keepfold is free and open source (MIT). Your AI apps' own plans are separate. The optional local model is free.

**Which AI apps work with it?** Claude Desktop, Claude Code, Codex CLI, Gemini CLI, Cursor, VS Code (Copilot), Windsurf (now Devin Desktop), Antigravity and LM Studio connect in one click; Zed, Cline, GitHub Copilot CLI and JetBrains Junie can be connected too. For ChatGPT and Gemini on the web, which can't plug in, the app gives you a short "context pack" to copy and paste. [Step-by-step for each app.](docs/CONNECT.md)

**Is my data private?** Yes, by default. Everything stays in your folder and in `~/.keepfold/` on your computer. An AI app you connect sees only what Keepfold hands it (for Claude, that goes to Anthropic like the rest of your chat). Notes you mark private stay out of it, except a person's page that an app asks for by name. [The details.](#privacy)

**Will it slow my PC?** In our measurement before 0.9.0, on a vault of 1,000 made-up pages (with a reranker that no longer ships), a long-running Keepfold process used about 512 MB of memory with its search models loaded, and about 186 MB after 10 idle minutes, when it lets the models go ([how we measured](docs/benchmarks/memory.md)). An optional local model needs more while it runs.

**Mac or Linux?** The installer is for Windows only, and Keepfold is tested most on Windows; its tests also run on macOS and Linux on every change. From Keepfold 0.7.0 there is an app for Apple silicon Macs and for Ubuntu ([On a Mac](#on-a-mac-from-keepfold-070), [On Ubuntu](#on-ubuntu-from-keepfold-070)). On other Linux systems, or without the app, install it with one `uv` command: see [Install on macOS and Linux](#install-on-macos-and-linux).

**How do I report a problem?** In the app, open **Status**, then **Something not working?**, press **Copy details** and paste them into a new issue ([how](#found-a-problem)). For a security or privacy problem, report it privately as [SECURITY.md](SECURITY.md) explains, never in a public issue.

### Troubleshooting

Start with `keepfold doctor` (or **Status** in the app): it checks each part and prints a fix for anything wrong.

**`keepfold` is not found.** Run `uv tool update-shell`, then open a new terminal. (The Windows installer adds it to PATH for new terminals.)

**The Claude desktop app shows `keepfold` as failed.** Use the full path to `keepfold` in `claude_desktop_config.json` (find it with `where.exe keepfold` or `which keepfold`), then fully quit and reopen the app. [docs/INSTALL.md](docs/INSTALL.md) section 7 has the entry to paste.

**The first reply in a Claude Code chat is slow.** The plugin's hook is loading your context. It waits at most 3 seconds, then asks Claude to load it instead.

**The search model download failed.** Search still works with keywords. Retry with `keepfold model download`.

**Doctor warns about cloud sync.** Move the vault out of OneDrive, Dropbox, Google Drive or iCloud: sync can break Keepfold's file lock and copies private pages off your computer.

**`git push` is refused in my vault.** On purpose: the vault's pre-push hook keeps it local.

**My day ends late.** Keepfold starts a new day at 04:00 in your computer's time zone.

**The app does not open.** Read `app.log` in `~/.keepfold/logs/` ([details](docs/INSTALL.md#10-troubleshooting)).

**"These notes were changed by a newer Keepfold."** Another version wrote them; this one reads but does not change them. Update Keepfold ([section 11](docs/INSTALL.md#11-updating-and-uninstalling)).

**"The vault is busy."** Wait a minute and retry. If it stays busy, close other Keepfold windows and run `keepfold doctor`.

**An upgrade stopped.** Nothing was lost; Keepfold retries when it next opens your notes. Details in [INSTALL](docs/INSTALL.md#10-troubleshooting).

**Search seems stale.** Run `keepfold index rebuild`.

**My AI app lost Keepfold after an update.** Run `keepfold setup`, then restart the app.

**I don't study. Do I see the study parts?** No. The Study tab, exams and deadlines and the study lines on the home card appear only once your vault has a concept, a test or a grade.

**Can I use it without Claude?** Yes. Any MCP client can connect, and the CLI, the app and the dashboard work on their own. The `/keepfold` study modes are a Claude skill.

**Where is my data?** In the vault folder you chose, plus settings, models, logs and chat copies in `~/.keepfold/`. Keepfold also leaves `*.keepfold-*.bak` backups beside the config and rules files of the AI apps you connect. To remove everything, follow [docs/INSTALL.md](docs/INSTALL.md) section 11.

## Words you will see

| Word | In plain words |
|---|---|
| **Vault** | Your Keepfold folder of plain notes and logs. |
| **AI app** | A chat or coding tool with an AI model, such as Claude or Cursor. |
| **MCP** | The standard way AI apps plug into tools. |
| **Chat** | The chat in the Keepfold app that answers from your own data. |
| **Review** | A short daily list of things only you can decide. |
| **Home** | The Keepfold app's first page. |
| **Local model** | An AI model that runs on your computer. Optional. |

[All the names, in plain words.](docs/GUIDE.md#8-the-names-in-plain-words)

## For the curious and for developers

Everything below is detail: what each part does, the full privacy rules, measured numbers, how Keepfold is built and how to work on it. [docs/GUIDE.md](docs/GUIDE.md) is the full user guide. To run it on your own server, read [docs/REMOTE.md](docs/REMOTE.md).

## What Keepfold does

Keepfold keeps a picture of you and a store of what you know, in a folder of plain text files (Markdown notes and JSONL logs, the *vault*) that any editor can open. A software engineer can ask what they decided about a payments retry; a PhD student can ask which papers they read on contrastive learning; a student can ask what to revise tonight.

- **It remembers what you do.** Notes, decisions, projects, sources you read and facts about you are linked pages in the vault, and search finds them by meaning as well as by words.
- **Every AI app starts with your context.** In Claude Code, your first real message brings in your profile, your pinned core lines, the preferences that fit the message and a few related pages. Cursor, VS Code and Codex get your core lines in their rules file (the file that tells an app how to behave), and each app reads only what its profile allows. *(0.9.0)* Your own lines about allergies, diet, accessibility or medical needs (at most 3) and your current goal go into every chat, and later in a chat a message that matches one of your project or decision pages brings that page in too. Apps that load Keepfold's tools only when they need them also get your core lines in the server's instructions, under the same profile rules, with ID numbers hidden.
- **It saves your AI chats.** Claude Code, Cowork and Claude desktop chats are saved as pages by themselves, with no model involved; coding sessions become short summaries, never code. You can import older exports from claude.ai, ChatGPT, Gemini and Perplexity.
- **It brings in the rest of your history.** Notes (Obsidian, Notion, any folder), calendars, documents (PDF, Word), your git projects, reading highlights (Kindle, Readwise, Pocket), sent mail, notes to yourself, Google activity (Search, YouTube and Chrome), location by city, photo dates, Spotify listening, voice memos (transcribed on your computer) and your browser history.
- **It tidies by itself.** What a chat infers about you is saved at once as a guess that AI apps see marked "(ask)". Near-duplicate lines collapse into one, and a newer line replaces the one it says it replaces. Each change can be undone. **Review** asks you about at most five things a day.
- **It answers from your own data.** **Chat**, on your computer, answers questions about your notes, saved chats, browsing and files you attach, with numbered sources. Counts, dates, site lists, day summaries and study questions are worked out by Keepfold itself, so they work with no model at all.
- **It plans your study, if you study.** Quiz answers, grades and mistakes are added to a log that is never rewritten. Mastery levels and memory states (FSRS-6, a spaced repetition method that predicts when you will forget) are worked out from that log every time and never stored, so a wrong grade can be cancelled and everything recomputes. A daily plan orders what to revise. People who do not study never see these parts.
- **It stays on your computer.** No account and no telemetry. The vault is a normal Obsidian vault with its own git history (your choice, git is a tool that records every change), so every change can be reviewed and undone.

## The app, section by section

Keepfold is its own Windows app: a window and a tray icon. The window shows a page served on this computer only (at 127.0.0.1, an address that no other computer can reach, with a key that changes each launch); `keepfold app` opens the same page in a browser. [docs/GUIDE.md](docs/GUIDE.md) describes every section in full.

- **Private switch** (header, Windows Hello): shows private notes and private browsing on the home page while you use them, and locks again when you press it, Windows locks or sleeps, Keepfold restarts, or 30 minutes pass with no private item in use; minimising the window does not lock it. *(0.9.0)* Chat's **Private notes and browsing** setting, a private page that Chat cites, a backup that holds private pages and `keepfold ask --private` ask for it too. Before Chat calls Windows Hello it asks whether to use your private notes for that answer; if you pick **Answer without them**, it says so and does not ask again for 30 minutes. A vault with nothing private never asks.
- **Saved chats:** past and new Claude Code, Desktop Code and Cowork chats become pages every 5 minutes, with no model. In the Claude desktop app's Chat tab, Claude logs each chat as it goes, and a safety net records topics a chat forgot to log.
- **Setup:** vault, connect AI apps, search model (Fast, a one-time download of about 65 MB, or Best for meaning, about 200 MB; without one, search uses keywords only), add your history, local model, try it. Keepfold never changes notes already in the folder you pick.
- **Add your history:** when a claude.ai, ChatGPT or Google Takeout export lands in your Downloads folder, Home offers to import it in one click.
- **Browsing:** after your first import, new history comes in by itself every 10 minutes while the app runs, since browsers keep only a limited history. The local model checks new page titles only while the computer is idle and the model is already loaded.
- **Chat:** never uses a cloud model. **Attach a file** to ask about a PDF, Word or text file; **Save to your brain** imports it. Questions about your own record ("what's due?", "summarize my week", "which sites did I visit this month?") are answered from Keepfold's data, even with no model.
- **Review:** at most five cards a day (**Today's 5**): lines that may steer an AI, teaching rules a chat suggested, lines that clash, corrections you repeated, decisions from your commit messages. Keys: J and K move, Y approves, N dismisses.
- **Night filing** *(0.9.0, on unless you run `keepfold night off`)*: while the app is open, it files new pages and imported chats it is sure about into your topics, and a coding agent's session goes with your projects. The rest become **Unsorted chats** cards in Review: approve, rename or decline a new topic, file chats in a batch, or choose a topic for one chat. Nothing on a card changes until you click.
- **Wrap-up** (its own place in the sidebar, once called Tonight): what was kept today, Today's 5, what each AI app saved today with one **Undo** per chat, what is due tomorrow and what the night shift did. *(0.9.0)* When an AI app saves something to your memory, a note pops up with **Undo** for an hour, and Wrap-up's **Saves** list keeps every save of the day with its own **Undo**.
- **Agent X-ray:** what Keepfold told each AI app in its first calls. **Pin** a line to serve it in every chat, **Mute** one to never serve it, choose what each app may read, and **Dry run** a message.
- **Local model:** pick, load, test and download models; an optional slower **Model for background work** handles browsing imports.
- **Pages** (the app's sidebar on a computer, a tab bar on a phone; `keepfold dashboard` opens it): Home, Brain, Chat, Study (Keepfold Tutor only), Needs you, Wrap-up and Vault & Settings. The offline **Export snapshot** holds Home, Brain and, for students, Study. **Export snapshot** saves an offline copy of your non-private pages with no network access (content security policy `default-src 'none'`).
- **Study:** a test's readiness forecast stays hidden until Keepfold has 30 graded reviews to calibrate it (and they beat a plain base-rate guess). `keepfold today --minutes 30` cuts the plan to fit; `/keepfold mock paper 30` builds a timed paper from your weak spots; `/keepfold sweep` asks 10 cold questions with "how sure? 1-4"; `keepfold digest` suggests topics for imported chats (a yes is never a grade).

## Using it

### With Claude

To add the Keepfold plugin to Claude Code yourself, run these two commands in a Claude Code session:

```
/plugin marketplace add alenissacsam-2/keepfold
/plugin install keepfold@keepfold
```

Talk normally. In Claude Code, the plugin's prime hook (a small script Claude Code runs for you) adds a short Keepfold context to your first real message of each chat (a greeting does not count); in the desktop app, Claude calls `keepfold_prime`, the Keepfold tool that loads that context, itself. Claude records lasting things as they come up and tells you briefly what it wrote. A line about who you are that Claude inferred is saved as a guess, marked "(ask)" until you confirm it. Start a line with `//pref:`, `//fact:` or `//forget:` and Keepfold saves it as your own words.

Type `/keepfold [mode] [topic]` for a deliberate session. The main modes:

| Command | What it does |
|---|---|
| `/keepfold` | Home card: what's due and what's waiting for you |
| `/keepfold learn [topic]` | Today's plan: retrieve first, teach the gap, re-test |
| `/keepfold review` | Only what is due for a refresh |
| `/keepfold short` | At most 5 small steps, for tired evenings |
| `/keepfold sweep` | 10 cold questions across subjects, each with "how sure?" |
| `/keepfold mock` | A mock interview; `/keepfold mock paper [15\|30\|45]` for a timed paper |
| `/keepfold week` | This week's numbers and the confidence mirror |
| `/keepfold about <topic>` | What you know and have on a topic |
| `/keepfold capture` | Save a source and the ideas worth keeping |
| `/keepfold reflect` | The weekly review: confirm or drop lines about you, spot-check grades |
| `/keepfold help` | Every mode and command |

[docs/GUIDE.md](docs/GUIDE.md) explains every mode, the 3D brain, browsing and the terms Keepfold uses.

### In a terminal

| Command | What it does |
|---|---|
| `keepfold app` | Open the Keepfold app (`--no-open` prints the link only; `--port N` picks the port and stops if it is busy) |
| `keepfold today --minutes 30` | Today's plan, cut to 30 minutes |
| `keepfold import <file>` | Import a chat export, notes, a calendar, Google activity, documents, git projects, highlights and more; `--dry-run` shows counts, `--tier private` keeps imported pages private |
| `keepfold ask "question"` | Answer from your notes, saved AI chats and browsing with your local model, with sources; `--private` adds private notes and private browsing (run it yourself, not through an AI app; *0.9.0:* after Windows Hello) |
| `keepfold recall "query"` | Search your vault by meaning and keywords |
| `keepfold doctor` | Health check, with a fix for each problem |
| `keepfold backup` | Zip the whole vault, history included |
| `keepfold undo <session>` | Revert one chat's changes |
| `keepfold exclude add <folder>` | Turn Keepfold off for chats in a folder |
| `keepfold night status` | Night filing of your chats into topics is on unless you turn it off (`night off` stops it, `night run --all` runs every pass now) |

`keepfold --help` lists every command, and [docs/GUIDE.md](docs/GUIDE.md#4-terminal-commands-worth-knowing) explains the useful ones. The MCP tools and event schemas are in [docs/tools.md](docs/tools.md). What stays the same between versions is in [docs/STABILITY.md](docs/STABILITY.md).

### Browsing

`keepfold browse scan` shows counts of your browser history without writing anything; `keepfold browse import` turns it into pages, private by default. New history then comes in by itself from your browsers' own history files. [docs/GUIDE.md](docs/GUIDE.md) section 6 covers every step and setting.

## Privacy

Keepfold is local-first: it works on your computer, not in a cloud. [docs/PRIVACY.md](docs/PRIVACY.md) has the full detail; in short:

- **No account and no telemetry.** Your vault is a folder you choose; settings live in `~/.keepfold/`.
- **What reaches the internet:** the one-time search model download; in the app, downloading Ollama or a local model when you click; and the app's update check, which is off until you turn on **Check for updates automatically** (the welcome guide asks) or click **Check for updates**, and then asks GitHub for the latest Keepfold release a minute after the app starts and every 6 hours (an installed Keepfold downloads a newer installer in the background, and nothing is installed until you click **Restart to update**). Installing or upgrading fetches Python packages as usual.
- **Servers listen on 127.0.0.1 only**, an address no other computer can reach. The app needs a key that changes each launch. The MCP server talks to the AI app directly, not over the network.
- **What the AI model sees.** Whatever a Keepfold tool returns goes to the AI app you are chatting with (Anthropic, when you use Claude). Pages marked `private: true` are left out of search, recall and context. `keepfold exclude add <folder>` turns Keepfold off for chats in one folder.
- **Forget one thing for good.** `keepfold forget` removes a page or one line from the notes, the event log, the search index, the vectors and every other store Keepfold owns, and prints a receipt that also names what it cannot reach, such as git history and backups. `keepfold verify-forgotten` checks the result. [docs/FORGET.md](docs/FORGET.md) has a real receipt.
- **Fix a wrong fact everywhere.** `keepfold correct` finds every place one wrong claim lives and the new line each could get, and changes nothing until you approve it. The old line stays under `## Past`. [docs/CORRECT.md](docs/CORRECT.md) has real output.
- **ID numbers stay off cloud AI apps** *(0.9.0)*. Aadhaar, PAN, passport and card numbers on your pages are replaced with a note such as "[Aadhaar ending 9012, hidden from cloud apps]" in everything Claude, ChatGPT, Gemini and other cloud apps get from Keepfold. Your vault and your local model keep the full numbers. An Aadhaar or card number must pass its check digit, and a passport number must sit near the word "passport", so most other long numbers are left alone; still, about 1 in 10 plain 12-digit numbers that start with 91 also passes the Aadhaar check and is hidden. It is on by default, with its switch on the **Connect AI apps** page.
- **Your vault is yours alone** *(0.9.0)*. A new vault is readable by your account only (folder mode 700 on macOS and Linux). `keepfold doctor` warns when an existing vault is open to others, and `keepfold doctor --fix-permissions` fixes it. A vault that is synced, on a network drive, on another drive than your home folder, on a drive without NTFS or owned by another account is left as it is, with a warning. Tested on Windows so far.
- **Browsing has three settings per category.** *Don't save* (adult, by default), *Local AI only* (health, money, betting, dating, sexuality, drugs and self-harm start here: only a model on this computer may read them), or *Cloud AI apps can read*. Nothing from browsing is visible to cloud AI apps until you turn that switch on. Sign-in, payment and bank pages that Keepfold's built-in lists recognise are dropped and never stored. Add any other site to `deny_domains`.
- **Local models stay local.** Keepfold talks to Ollama or LM Studio (programs that run models on your computer) on this computer only, ignores proxy settings and refuses models whose name marks them as cloud models (Ollama's `-cloud`).
- **Do not publish your vault.** It holds your profile and private pages; a pre-push hook (a git check that runs before sharing) in the vault stops an ordinary `git push` (it is a guard against mistakes; `git push --no-verify` skips it). If your vault already had a pre-push hook, Keepfold keeps yours.

## How well it works

Every number in this section is measured by scripts in this repository on made-up data or public benchmark data in a temp folder, never on a real vault. One command runs most of them again and redraws the charts and tables below:

```
uv run python scripts/readme_numbers.py && uv run python scripts/readme_charts.py
```

The first script writes [docs/benchmarks/results.json](docs/benchmarks/results.json) (numbers only, with each benchmark's exact arguments); the second draws the charts and fills in the tables of this section.

<!-- numbers:machine -->
Measured on 2026-12-04 at commit `44fbd6e`, on AMD Ryzen 7 7435HS (16 logical cores), Windows-11-10.0.26300-SP0, Python 3.14.0; each time is the median of 3 runs. The processor was 50% busy before the runs (median of the samples; other programs were running), so these times are likely slower than on an idle machine.
<!-- /numbers:machine -->

### What it costs a chat in tokens

- A chat's first message gets a prime of about 800 characters at the median (around 200 tokens), over 10 first messages on a made-up vault. The cap is 2,000 characters. Each chat also pays once for Keepfold's tool list: 14,306 characters for Studying and 10,903 for the other profiles. All token figures are estimates (characters divided by 4), not counts from a tokenizer. The tables are in [docs/benchmarks/tokens.md](docs/benchmarks/tokens.md). [docs/benchmarks/tokens-rivals.md](docs/benchmarks/tokens-rivals.md) sets six rival memory tools beside them, and we counted those sizes from their source code and did not run them.

### Start-up and indexing

When an AI app starts Keepfold, it can call Keepfold's tools once the MCP server has answered its first message. The first time Keepfold opens a vault it builds a search index of every note; after that it starts from a saved snapshot and reads only the notes that changed. Script: [scripts/bench_index.py](scripts/bench_index.py) (a vault with the mix of note kinds and lengths of a real one).

<!-- numbers:startup -->
<picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/charts/startup-dark.svg"><img src="docs/images/charts/startup-light.svg" alt="Index and MCP start time by vault size: 1,000 notes: cold build 3.4 s, from the snapshot 230 ms, MCP server ready 2.9 s; 2,500 notes: cold build 8.4 s, from the snapshot 580 ms, MCP server ready 3.0 s; 5,000 notes: cold build 16.8 s, from the snapshot 1.1 s, MCP server ready 2.9 s; 10,000 notes: cold build 33.5 s, from the snapshot 2.4 s, MCP server ready 2.9 s"></picture>

| Notes | Cold index build | Index from its snapshot | MCP ready, first start | MCP ready, later starts |
|---|---|---|---|---|
| 1,000 | 3.4 s | 230 ms | 3.0 s | 2.9 s |
| 2,500 | 8.4 s | 580 ms | 2.9 s | 3.0 s |
| 5,000 | 16.8 s | 1.1 s | 2.9 s | 2.9 s |
| 10,000 | 33.5 s | 2.4 s | 3.0 s | 2.9 s |
<!-- /numbers:startup -->

### Search by meaning

Search by meaning scores every chunk of every page against your question. Adding a page embeds only that page, so the store stays current as you write. These runs use a fast stand-in for the search model, so they time Keepfold's own vector store and scoring; the real model adds the time it takes to embed your question. Script: [scripts/bench_scale.py](scripts/bench_scale.py) `vectors`.

<!-- numbers:semantic -->
<picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/charts/semantic-dark.svg"><img src="docs/images/charts/semantic-light.svg" alt="Semantic search time by vault size: 1,011 pages: search 5 ms, first search after a start 58 ms, add one page 38 ms; 2,511 pages: search 6 ms, first search after a start 136 ms, add one page 60 ms; 5,011 pages: search 11 ms, first search after a start 266 ms, add one page 126 ms; 10,011 pages: search 22 ms, first search after a start 537 ms, add one page 246 ms"></picture>

| Pages | Chunks | Search by meaning (warm) | First search after a start | Add one page |
|---|---|---|---|---|
| 1,011 | 10,011 | 5 ms | 58 ms | 38 ms |
| 2,511 | 25,011 | 6 ms | 136 ms | 60 ms |
| 5,011 | 50,011 | 11 ms | 266 ms | 126 ms |
| 10,011 | 100,011 | 22 ms | 537 ms | 246 ms |
<!-- /numbers:semantic -->

### Search quality

How often does search put the right pages first? On the 4-5 Dec snapshot, the benchmark had 343 made-up notes, AI chats and YouTube visits (312 before 0.9.0 added Chinese ones), and 116 questions with graded answers (the fixture has grown since: [docs/benchmarks/search.md](docs/benchmarks/search.md)): in English, Hindi and Malayalam (in their own script and in English letters) and two in Arabic, asking for lists, spelled two ways, and a few with no answer at all. 23 Chinese questions are scored apart, below the table. The score is nDCG@10: 1 means the right pages are at the top of the first 10 results, 0 means none of them is there. It scores search alone: the 15 questions about a date or the first or latest time are scored without the date filter that reads them first in real use, so they pull every row down a little. Script: [scripts/bench_search.py](scripts/bench_search.py). Measured on the laptop above, CPU only: the 0.7.0 and 0.8.0 rows on 30 Nov 2026, the 0.9.0 rows on 4 Dec, and again on 5 Dec on the release code with the same scores.

| Search | All 116 |
|---|---|
| Keepfold 0.7.0 | 0.638 |
| 0.8.0, **Fast** (the default) | 0.743 |
| 0.8.0, **Best for meaning** | 0.855 |
| 0.8.0, words only (no model downloaded) | 0.735 |
| *(0.9.0)* **Fast** | **0.785** |
| *(0.9.0)* **Best for meaning** | **0.870** |
| *(0.9.0)* words only | 0.757 |

On the 23 Chinese questions, 0.9.0 scores 0.947 with Fast, 0.975 with Best for meaning and 0.952 with words only.

On main on 2 Dec, 38 more questions, written after the 0.8.0 tuning, score Fast 0.771, Best for meaning 0.891. Their scores were read while choosing 0.9.0's word list, so they are no longer fully held out. [docs/benchmarks/search.md](docs/benchmarks/search.md) has them, the scores as an AI app and Chat get them, what the benchmark does not show, and how to run it on your own tool.

What changes in 0.9.0:
- Hindi and Malayalam words like "की" (of) and "എന്തൊക്കെ" (what all) no longer count as search words, so a page that shares only them is no longer a match.
- 93 common loanwords (radio, bus, camera and others) meet their Hindi and Malayalam spellings, and words students write in Hindi or Malayalam script, such as इंटरव्यू and അൽഗോരിതം, find English notes on the same thing.
- "My most recent mock interview" puts the pages clearly about it first. Before, every match was sorted by date, so a weak match from last week came first. "The first show I watched on JioHotstar" lists that service's pages oldest first.
- For `keepfold_recall`, a date in a question is a soft range: pages from that range come first, and pages from other days follow, marked as outside it. Chat stays strict: a question about a day shows only that day's pages, or says it found none.
- Chinese: a word is found inside a longer run of characters (数据库 finds 关系型数据库的索引), Traditional and Simplified characters find each other, and full-width letters and digits search as plain ones. On 17 Chinese questions, words only went from 0.329 to 0.947, Fast from 0.380 to 0.940 and Best for meaning reached 0.966.
- Chat ranks pages the way `keepfold_recall` does, and a search no longer waits while new pages are embedded: that happens in the background.
- `keepfold_recall` and `keepfold_find` answer first and write their Agent X-ray and usage rows afterwards.

What changed in 0.8.0:
- A question is read once, before any search: its dates, sites, and whether it asks for a list, a count, or the first or latest time. Lists and counts are answered by code from your data.
- Full-text search keeps the vowel signs of Indian scripts inside a word. Before, it split words at them, so "काल" matched "कुल केला".
- Hindi and Malayalam typed in English letters match by sound: "veedu" finds "വീട്". Longer words also meet across spellings and scripts: "biriyani" finds "biryani" and "ബിരിയാണി", "video" finds "वीडियो".
- Each model has its own score floor, measured on this benchmark. The English model leaves a question in Hindi or Malayalam script to the word and sound matches, where its scores were noise.
- The English reranker is off by default. It changed the score by almost nothing and made the slowest questions slower, so 0.9.0 removes it.

To choose a search model, open the app's Setup → Search model and click **Use this model**, or in a terminal:

| | Fast (`fast`) | Best for meaning (`meaning`) |
|---|---|---|
| Model | [BAAI/bge-small-en-v1.5](https://huggingface.co/BAAI/bge-small-en-v1.5) | EmbeddingGemma 2 ([onnx-community/embeddinggemma-2-ONNX](https://huggingface.co/onnx-community/embeddinggemma-2-ONNX)) |
| Download | about 65 MB | about 200 MB |
| Peak memory in the benchmark | not measured on its own | more than Fast, see [docs/benchmarks/memory.md](docs/benchmarks/memory.md) |
| Languages | English | many, Hindi and Malayalam among them |
| Licence | MIT | [Apache 2.0](https://ai.google.dev/gemma/docs/gemma_4_license), with Gemma's prohibited use policy |

```
keepfold model use meaning
keepfold model download
```

Either way, Keepfold downloads the model and builds its index at low priority. Search keeps using Fast until that index is complete, so it never stops working. `keepfold model status` shows where it stands, and `keepfold model prune` deletes the model you no longer use.

### Chat's answers from your own data

Questions such as "which sites did I visit this week?", "summarize my day" or "what's due?" are answered from Keepfold's records, not by a model. The vault here is heavy on purpose: 90 days of browsing with 2,000 sites a day, 10,000 notes and 20,000 study events. The first call after an import also reads the data into memory; later calls reuse it. In this run "Summarize my day" is the first question that needs the notes, so its first call also builds the search index of all 10,000 notes from scratch, which Keepfold does once per vault (see [Start-up and indexing](#start-up-and-indexing)). Script: [scripts/bench_chat_data.py](scripts/bench_chat_data.py).

<!-- numbers:chat-data -->
<picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/charts/chat-data-dark.svg"><img src="docs/images/charts/chat-data-light.svg" alt="Chat's answers from your own data: Every site I visited 590 ms; Sites on one day 50 ms; Sites in one browser 930 ms; Summarize my day 590 ms; Summarize my week 700 ms; What should I study today? 750 ms; What's due? 140 ms; Where am I weak? 150 ms; How am I doing? 150 ms; A whole Chat reply (site question) 140 ms"></picture>

| Question | First call after an import | Later calls |
|---|---|---|
| Every site I visited | 610 ms | 590 ms |
| Sites on one day | 50 ms | 50 ms |
| Sites in one browser | 920 ms | 930 ms |
| Summarize my day | 53.7 s | 590 ms |
| Summarize my week | 820 ms | 700 ms |
| What should I study today? | 740 ms | 750 ms |
| What's due? | 130 ms | 140 ms |
| Where am I weak? | 150 ms | 150 ms |
| How am I doing? | 160 ms | 150 ms |
| A whole Chat reply (site question) | 130 ms | 140 ms |
<!-- /numbers:chat-data -->

### The Chat test

The Chat test asks Chat 60 questions about a made-up person and scores each answer in code, with no AI judge (`keepfold chat eval`, or **Run Chat test** under **Advanced** in the app's Chat settings). These runs never load a model, so only the questions Keepfold answers from its own data (counts, first and last dates, study states, an empty month, a private project with Private off) can run. The others are shown as needing a local model, not as failures. Source: [src/keepfold/chat_eval.py](src/keepfold/chat_eval.py), run by `readme_numbers.py` as `keepfold chat eval --no-model` does.

<!-- numbers:chat-test -->
<picture><source media="(prefers-color-scheme: dark)" srcset="docs/images/charts/chat-test-dark.svg"><img src="docs/images/charts/chat-test-light.svg" alt="The Chat test with no model: 27 of 27 data questions passed, 33 need a local model. An exact name: 4 pass, 0 fail, 4 need a model; Plain words: 10 pass, 0 fail, 8 need a model; Other words: 1 pass, 0 fail, 5 need a model; Several pages: 6 pass, 0 fail, 5 need a model; A changed history: 3 pass, 0 fail, 5 need a model; An outdated fact: 0 pass, 0 fail, 2 need a model; Nothing to find: 3 pass, 0 fail, 4 need a model"></picture>

| The search a question needs | Pass | Fail | Needs a local model |
|---|---|---|---|
| An exact name | 4 | 0 | 4 |
| Plain words | 10 | 0 | 8 |
| Other words | 1 | 0 | 5 |
| Several pages | 6 | 0 | 5 |
| A changed history | 3 | 0 | 5 |
| An outdated fact | 0 | 0 | 2 |
| Nothing to find | 3 | 0 | 4 |
| **All 60** | **27** | **0** | **33** |
<!-- /numbers:chat-test -->

Since 0.8.0, Keepfold answers some of the model questions itself, so more questions run here. *(0.9.0)* All 27 pass. In 0.8.0, some failed: two asked two things at once, such as "what does my WAL checkpoints note say and how many times did I visit sqlite.org in October 2026?", and "Summarize what I worked on in July 2026" listed the notes without citing them as sources.

### Browsing history

The first import reads a whole year of history once. After that the app reads only what is new every 10 minutes, so a live read stays short. Script: [scripts/bench_scale.py](scripts/bench_scale.py) `browse` (no local model).

<!-- numbers:browse -->
| Browsing history (synthetic, 5,000 sites over a year) | Time |
|---|---|
| First import of 50,000 visits | 57.8 s |
| The next import with nothing new | 82 ms |
| A live read of 50 new visits (the app does this every 10 minutes) | 3.4 s |
<!-- /numbers:browse -->

### Long chat histories

Two public benchmarks test whether search finds the right part of a long chat history. Both scripts import each history as chat pages in a throwaway vault, one page per chat session, and score retrieval only: there is no reader and no AI judge, so they measure no answer accuracy. Their data is downloaded into the git-ignored `.bench/` folder and never committed. They are run by hand, not by `readme_numbers.py`. Measured on 4 and 5 Dec 2026 on the laptop above, CPU only, with 0.9.0's search, except the LongMemEval row, which is the full 500-question run of 9 Dec 2026 at commit bab3ebff. The 150-question sample had shown Fast ahead (0.965 against 0.944), but on the full set the two are level.

| Benchmark | Questions | Keyword only | Fast |
|---|---|---|---|
| [LongMemEval-S](https://github.com/xiaowu0162/LongMemEval): a chat session holding the answer is in `keepfold_recall`'s top 10 | 470 with an answer, of all 500 | 0.966 (0.949 to 0.981) | 0.960 (0.940 to 0.977) |
| [LoCoMo](https://github.com/snap-research/locomo): share of a question's evidence sessions in `keepfold_recall`'s top 5 / top 10 | 1,536 (categories 1 to 4) | 0.824 (0.806 to 0.841) / 0.892 (0.878 to 0.906) | 0.840 (0.823 to 0.856) / 0.902 (0.889 to 0.915) |

- The bracket after each number is a 95 percent bootstrap interval (10,000 draws, seed 0, questions resampled), from the per-question ledgers in [docs/benchmarks/ledger](docs/benchmarks/ledger). LoCoMo's questions come in 10 conversations, so its intervals are a little narrower than the truth. `tests/test_bench_stats.py` checks these cells against the ledgers.
- A LoCoMo conversation has 19 to 32 sessions, so a random order already puts 0.185 of the evidence in the top 5 and 0.371 in the top 10.
- Mem0, Zep, Letta and others publish LoCoMo answer accuracy judged by an AI model, which is a different measure and does not compare with these numbers.
- The first LoCoMo runs scored lower, for two reasons. Keepfold keeps chats about health and sexuality private by default, out of every search an AI app makes, and the import marked 35 of LoCoMo's 272 sessions that way, so many questions had evidence no search could return. Both scripts now import every session as searchable; your own privacy settings are unchanged. The LongMemEval import had written the answer session of 12 of its 142 answerable sample questions private (38 of the 470 answerable questions in the full set), and fixing it raised the top 10 to 0.944 (keyword) and 0.965 (Fast). The run is `longmemeval-20261205-015056`.
- *(0.9.0)* The soft date range raised LongMemEval's top 10 with both keyword search and Fast.
- *(0.9.0)* The second reason was short lists: a question rarely reaches Fast's score floor against a long chat session. Now a `keepfold_recall` search over chats that finds at least one page fills the rest of its list with the closest pages, after every real match and marked `near`. That raised LoCoMo's top 10 with Fast slightly and LongMemEval's to 0.944 (with the old import), and left the search benchmark above unchanged. [docs/benchmarks/search.md](docs/benchmarks/search.md#long-chats-locomo-4-dec-2026) has the details.
- Scripts: [scripts/bench_longmemeval.py](scripts/bench_longmemeval.py) and [scripts/bench_locomo.py](scripts/bench_locomo.py). LoCoMo's data is CC BY-NC 4.0.

*(0.9.0)* After a restart with nothing changed, Home and the Brain open from the brain the app last drew: on a made-up 5,000-page vault in 2.4 s, and on 20,000 pages in 9.0 s, far faster than a full rebuild ([scripts/bench_scale.py](scripts/bench_scale.py) `home`, run once on 4 Dec with the processor busy). The first page embedded after such a restart redraws the brain in about 1.2 s at 5,000 pages and about 8.5 s at 20,000, close to an app that never restarted.

### Tests

<!-- numbers:tests -->
6,989 automated tests (`uv run pytest --collect-only -q`).
<!-- /numbers:tests -->
They use only made-up data in `tests/fixtures/` and temp folders.

### What is not measured here

- How good Chat's answers are with a local model: the 33 Chat test questions that need one. Run `keepfold chat eval` with a 2B model loaded to see them.
- The real search model's time to embed a question or a page (the vector runs use a fast stand-in).
- How fast chat exports, notes, documents and the other sources import.
- Memory and disk use (beyond the snapshot size), the app's page load and the 3D brain's frame rate.
- macOS and Linux: every time above comes from one Windows laptop. *(0.9.0)* Best for meaning's search scores are also checked on macOS (Apple silicon) and Ubuntu by a GitHub workflow anyone can run, and they match Windows.
- Answer accuracy on LongMemEval and LoCoMo: those runs score retrieval only.
- How memory does in each writing form (English, Hindi and Malayalam in both scripts, Chinese), for Keepfold and three rivals: [docs/benchmarks/forms.md](docs/benchmarks/forms.md).
- Whether the study plan and readiness forecasts predict real test results.

## How Keepfold differs

Other open-source memory projects, compared only on facts each one states in its own README and license. This table says nothing about their speed or quality.

| Project | License | Where the data lives | Storage | Models its README names |
|---|---|---|---|---|
| Keepfold | MIT | A folder on your computer | Markdown and JSONL files (an Obsidian vault), with a SQLite search index | A local embedding model for search by meaning (optional); an optional local chat model (Ollama or LM Studio) |
| [Graphiti](https://github.com/getzep/graphiti) ([README](https://github.com/getzep/graphiti/blob/main/README.md)) | Apache-2.0 | A graph database you run (Neo4j, FalkorDB or Amazon Neptune); self-hosted | A temporal knowledge graph of entities, facts and episodes | An LLM and an embedder you supply; OpenAI by default, local servers such as Ollama or LM Studio through OpenAI-compatible endpoints |
| [Basic Memory](https://github.com/basicmachines-co/basic-memory) ([README](https://github.com/basicmachines-co/basic-memory/blob/main/README.md)) | AGPL-3.0 | Your disk; an optional paid hosted cloud | Markdown files, searched on SQLite or Postgres | FastEmbed embeddings; an optional reranker (a local FastEmbed cross-encoder or a LiteLLM provider) |
| [claude-mem](https://github.com/thedotmack/claude-mem) ([README](https://github.com/thedotmack/claude-mem/blob/main/README.md)) | Apache-2.0 | `~/.claude-mem` on your computer; cloud sync is opt-in | SQLite, with Chroma for semantic search | An observer model that turns tool activity into observations (its providers include Claude and OpenRouter) |

Licenses are from each repository's license as GitHub reports it; the rest is from each README as of November 2026.

## How it works

```mermaid
flowchart TB
    subgraph apps["AI apps"]
        CC["Claude Code<br/>plugin + prime hook"]
        CD["Claude desktop<br/>Chat and agent mode"]
        OT["Gemini CLI, Cursor, VS Code, Windsurf,<br/>Codex, Cline, JetBrains, LM Studio"]
    end
    subgraph pc["Your computer"]
        MCP["MCP server<br/>keepfold mcp (stdio)"]
        GATE["Access gate<br/>agent profiles, privacy audiences,<br/>untrusted_note wrapping"]
        CLI["CLI<br/>keepfold ..."]
        APP["Keepfold app<br/>127.0.0.1 + key<br/>Home, Chat, Setup, X-ray, Review"]
        VW["keepfold.vault<br/>lock, temp file, atomic replace, secret scan"]
        VAULT[("Vault in git<br/>Markdown notes + JSONL events")]
        IMP["Importers<br/>AI chats, notes, calendar, Takeout, documents"]
        BR["Browse brain<br/>history import + receiver"]
        BS[("Browse store<br/>visits, one item per video or page")]
        SRCH["Search<br/>see the next diagram"]
        FOLD["Levels and FSRS states<br/>folded from events"]
        NIGHT["Night pass, off by default<br/>after each chat import, files chats<br/>under your topics, proposes decisions"]
        LLM["Local model, optional<br/>Ollama or LM Studio"]
    end
    CC & CD & OT -->|MCP| MCP
    MCP & APP -->|reads| GATE
    GATE --> SRCH & FOLD
    MCP & CLI & APP & IMP -->|writes| VW
    NIGHT --> VW
    BR --> BS
    BS -->|day pages| VW
    VW --> VAULT
    VAULT --> SRCH & FOLD
    BS --> SRCH
    LLM -.->|Chat answers| APP
    LLM -.->|sorts and summarises| BR
```

### How a question is searched

```mermaid
flowchart LR
    Q["A question<br/>'what did I watch on YouTube last week?'"]
    P["Read once for every path<br/>dates and ranges in English, Hindi and Malayalam,<br/>earliest or latest, how many, named sites"]
    CODE["Answered by code<br/>lists, counts, earliest, latest,<br/>what you watched"]
    subgraph arms["Search, filtered by date and site first"]
        FTS["Full text<br/>whole words in every script"]
        PH["Sound match<br/>romanised Hindi and Malayalam"]
        VEC["Meaning<br/>small local embedding model"]
        VIS["Visits<br/>each video or page you opened"]
    end
    FUSE["Ranked together<br/>recency for activity questions"]
    OUT["Results with an explain line<br/>in Chat, keepfold ask and the MCP tools"]
    ANS["A local model writes the answer<br/>citing the results"]
    Q --> P
    P -->|lists and counts| CODE
    P -->|topic + filters| arms
    arms --> FUSE --> OUT
    CODE --> OUT
    OUT -.->|if a local model is on| ANS
```

- **The vault is the source of truth.** Notes are Markdown with YAML front matter; learning evidence is JSONL events under `events/`. Every write goes through one module that takes a lock, writes a temp file and replaces the old one atomically, and refuses text that looks like a secret. With git on, each chat's changes are one git commit.
- **Everything else is derived and disposable**: the search index, the vector cache, levels, the plan and the dashboard. Delete them and Keepfold rebuilds them.
- **Search reads a question once for every path** (Chat, `keepfold ask` and the MCP tools). Dates and ranges in English, Hindi and Malayalam, "earliest" and "latest", "how many" and named sites such as YouTube or JioHotstar become filters before anything is ranked. Lists and counts are answered by code, so they work with no chat model. Everything else combines whole-word full-text search in every script, a sound match for romanised Hindi and Malayalam, meaning from a small embedding model that runs locally (downloaded once), and each video or page you visited as its own result. `keepfold recall --explain "<question>"` shows how a question was read and why each result ranked where it did.
- **Each AI app sees what its profile allows.** Agent profiles in the app give each app its scopes; private notes and private browsing never reach Claude or other cloud apps.
- **Note text is treated as untrusted.** Over MCP it is wrapped in `<untrusted_note>` tags so the model can tell your notes from instructions; in cards and the dashboard it is escaped and stripped of links and images.

### A study session, step by step

1. You type `/keepfold learn` in Claude. The skill calls `keepfold_start`, which opens a session and returns the plan.
2. For each item Claude usually calls `keepfold_ask` to log the question (and, when it has one, a short expected answer), then asks you. You answer and say how sure you are, 1 to 4.
3. Claude calls `keepfold_grade` with the verdict, the hints used and any mistake. The server stamps the event's id, time and source; the tool input cannot set them.
4. The levels fold replays the log: the concept's state (Not started, Unverified, Learning, Needs refresh, Solid) and its FSRS memory card (stability, difficulty, next due date) update.
5. The next `keepfold_start` or `keepfold today` plans from the new state. When the chat ends, the session closes and its changes become one git commit; `keepfold undo <session>` reverts it.

The tool schemas are in [docs/tools.md](docs/tools.md).

## Local models

A local model is optional. Keepfold uses it to sort and summarise your browsing, to answer in **Chat** and to find facts about you in your recent chats while the computer is idle. It never leaves your computer.

- **Ollama** is recommended: the app's Setup can install it (`winget` on Windows, Homebrew on macOS; on Linux it shows the command).
- **LM Studio** is the alternative, through its own `lms` command.

If Ollama or LM Studio already holds a chat model, Setup lists it first under **You already have**: click **Use this one**, then **Test**. Nothing else downloads, and Install Ollama is hidden while a runner already works.

Model sizes the app offers (Qwen 3.5):

| Model | Download | When |
|---|---|---|
| `qwen3.5:2b` | about 2 GB | the default, on every computer |
| `qwen3.5:4b` | about 3 GB | under **More sizes** (labelled Larger): a strong laptop (16 GB RAM with 8 GB free, or 8 GB of graphics memory) |
| `qwen3.5:9b` | about 6 GB | under **More sizes** (labelled Larger): the same, and slower again |

Without the app: install Ollama, run `ollama pull qwen3.5:2b`, add `localllm: {enabled: true}` to `~/.keepfold/config.yaml`, and check with `keepfold llm status`.

## Install on macOS and Linux

From Keepfold 0.7.0, most people on a Mac or Ubuntu want the app instead: see [On a Mac](#on-a-mac-from-keepfold-070) and [On Ubuntu](#on-ubuntu-from-keepfold-070). The steps below are for other Linux systems, for a terminal-only install, and for developers.

Keepfold is on [PyPI](https://pypi.org/project/keepfold/). With [uv](https://docs.astral.sh/uv/getting-started/installation/) installed, in a terminal:

```
uv tool install keepfold
keepfold setup
keepfold app
```

`keepfold setup` asks where your vault goes and connects Claude; `keepfold app` opens the app in your browser, where **Connect** adds your other AI apps. Update later with `uv tool upgrade keepfold`. This also works on Windows if you'd rather skip the installer.

Intel Macs are not supported, because the search engine (onnxruntime) has no Intel Mac build; on a Mac, Keepfold needs Apple silicon (M1 or later).

### From source

This is the way for developers. You need uv and git. In a terminal:

```
git clone https://github.com/alenissacsam-2/keepfold ~/Keepfold-app
cd ~/Keepfold-app
uv tool install --editable .
~/.local/bin/keepfold app
```

On Windows without the installer, use PowerShell:

```
git clone https://github.com/alenissacsam-2/keepfold "$HOME\Keepfold-app"
cd "$HOME\Keepfold-app"
uv tool install --editable .
& "$HOME\.local\bin\keepfold.exe" app
```

Keep the `Keepfold-app` folder: the installed program runs from it (it also holds the Claude Code plugin and the Chat skill). If a new terminal says `keepfold` is not found, run `uv tool update-shell` and open a new terminal. [docs/INSTALL.md](docs/INSTALL.md) has every step for a first-time user, manual setup for each client, updating and a full uninstall.

Prefer a terminal to the app's Setup? `keepfold setup` asks the core questions (vault, sample, search model, Claude Code plugin, Claude desktop config) and runs the checks. `keepfold setup --dry-run` shows the plan and changes nothing; `keepfold setup --sample` adds the sample vault of Sam, a made-up student, so you can try things at once (`keepfold sample remove` clears it later).

## Development

```
git clone https://github.com/alenissacsam-2/keepfold keepfold
cd keepfold
uv sync
uv run pytest -m "not slow"   # the quick loop
uv run pytest -n auto         # the full suite on every core, before a commit
uv run pytest -m perf         # the timing benchmarks, alone (they skip under -n)
uv run ruff check
```

Always run Python through `uv run`. Tests use only synthetic data in `tests/fixtures/`; two read-only smoke tests run against a real vault only when `KEEPFOLD_REAL_VAULT` is set. The rules for contributors and AI agents are in [CLAUDE.md](CLAUDE.md), and [filemap.md](filemap.md) describes every file.

- **README numbers:** `uv run python scripts/readme_numbers.py && uv run python scripts/readme_charts.py` re-measures everything in [How well it works](#how-well-it-works) on made-up data, redraws the charts and rewrites its tables. Run it on a quiet machine. `readme_numbers.py --quick` is a fast smoke run with small sizes.
- **Claims ledger:** [docs/CLAIMS.md](docs/CLAIMS.md) traces every public number to its source, command and dataset hash.
- **Corrections log:** [docs/CORRECTIONS.md](docs/CORRECTIONS.md) records published numbers that turned out wrong and how they were fixed.
- **Long chat benchmarks:** `uv run python scripts/bench_longmemeval.py --data .bench/longmemeval/longmemeval_s_cleaned.json` and `uv run python scripts/bench_locomo.py --download` score retrieval on LongMemEval-S and LoCoMo (see [Long chat histories](#long-chat-histories)). Their data stays in the git-ignored `.bench/`.
- **Windows installer:** `uv run python installer/build.py` builds `dist/KeepfoldSetup.exe` (Windows only). The sources are in [installer/](installer/).
- **The `/keepfold` skill:** edit `skills/keepfold/`, then run `uv run python scripts/build_skills.py` to refresh the plugin copy and `dist/keepfold-skill.zip`.
- **A demo vault:** `uv run keepfold init <folder>` then `uv run python scripts/make_demo_vault.py <folder>` fills a throwaway vault with Sam, the made-up student, and made-up study history, as in the screenshots. Never point it at a real vault.

Layout in brief: `src/keepfold/` is the Python package (`vault/` for every write, `events.py` for the log, `levels/` for the folds, `planner/` for Today, `tools/` for the tools (`mcp_server.py` serves them), `cli/` for the commands, `app/` for the Keepfold app, `browse/` for browsing); `src/keepfold/assets/` holds the dashboard and app pages; `plugin/` is the Claude Code plugin.

## Found a problem?

In the app, open Status, then Something not working?, and press Copy details: it copies versions and what is on or off, never your notes, chats, browsing or file paths. Paste it into a new report on the [Issues page](https://github.com/alenissacsam-2/keepfold/issues/new/choose); see [CONTRIBUTING.md](CONTRIBUTING.md). For a question rather than a bug, ask in [Discussions](https://github.com/alenissacsam-2/keepfold/discussions).

## Thanks

Keepfold learned from other open-source projects. These are the ones an idea in Keepfold came from. We took ideas, plus two small code ports, both listed in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md): the secret-detection rules adapted from gitleaks (MIT) and the Zawgyi detector and converter ported from google/myanmar-tools (Apache-2.0). Everything else we wrote ourselves.

- [Hermes Agent](https://github.com/NousResearch/hermes-agent) (MIT): ideas from its memory system. The Chat knows you from a few core lines, each prompt carries only what changed, playbooks an agent writes wait for your review, a save nudge comes every few turns, memory lines are checked for injected and invisible characters, and crowded or unused lines go to Review. `keepfold import hermes` reads its memory files and sessions.
- [Harness²](https://github.com/google-research/harness2) (Apache-2.0): the four lesson verdicts, helped, hurt, no effect and confounded, so a lesson records what it did rather than only what it said.
- [memhtml](https://github.com/memhtml/memhtml) (Apache-2.0): its point that a half-embedded vault should not be ranked on partial vectors. Pages without a vector yet rank by their words alone, and the benchmark scored that above its fix of dropping the meaning arm.
- [claude-mem-lite](https://github.com/sdsrss/claude-mem-lite) (MIT): Chinese search indexes overlapping two-character pieces on both the index and the query side, with a Chinese stop list.
- [GoodMemory](https://github.com/hjqcan/GoodMemory) (MIT): overlapping two-character windows for Chinese keyword search, which Keepfold's Han columns follow.
- [OpenCC](https://github.com/BYVoid/OpenCC) (Apache-2.0): Chinese search uses its Traditional-to-Simplified character table, so a Traditional query finds a Simplified note and back.
- [textfold](https://github.com/chenxiachan/textfold): a stop list of common Chinese question bigrams, so question words do not count as search terms.
- [Graft](https://github.com/AEndrix03/Graft) and [eidetic](https://github.com/LARIkoz/eidetic): labelling thin matches as weak instead of passing them on as answers. When a search runs on words alone, `keepfold_recall` now marks such hits as weak and names the missing word.
- [gitleaks](https://github.com/gitleaks/gitleaks) (MIT): secret patterns for writes and the clip path, adapted by hand. The notice is in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
- [NEOTH](https://github.com/The-Geek-Freaks/NEOTH): a forget also clears the log rows still waiting to be written.
- [Portable Memory](https://github.com/MacPaw/portable-memory) (spec): the `mem` export format follows its spec, so a Keepfold export can be read by other tools.
- [Google myanmar-tools](https://github.com/google/myanmar-tools) (Apache-2.0): Zawgyi detection and conversion are ported from it. The licence is in `src/keepfold/assets/zawgyi.LICENSE.txt`.
- [ECC](https://github.com/affaan-m/ECC) (MIT): its skill-scout vetting steps and handoff checklist became two starter playbooks, `adopt-a-skill` and `hand-off-to-another-ai`. Notice in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
- [Agent Memory Atlas](https://github.com/neoneye/agent-memory-atlas): a code-grounded guide to over 900 memory systems. It is how we found the projects above, and one of its reviews of Keepfold led to a change in how promoted reflections need your ask.

## MIT and Keepfold Teams

Keepfold is the architecture: a local vault, search, an MCP server and the apps on top. Three products sit on it: Keepfold Tutor (for studying), Keepfold Personal (your own life and work) and Keepfold Teams (a team server a group shares). Keepfold Teams comes in two plans: Teams, for small groups with shared spaces on a server that runs on a laptop or a VPS, and Enterprise, which adds single sign-on and SCIM, key management, audit export, retention rules and an admin console.

Keepfold has two licenses, and the line between them is a folder.

- **MIT:** everything in `src/keepfold/` and the rest of this repository. That is the app, Keepfold Tutor and Keepfold Personal, the MCP server, search, the vault format, imports, backup, forget, `keepfold vault release` and the read gate (`seams.py`) that keeps a team's vault closed to anyone the team server has not let in. It is free, and it never needs the Keepfold Teams package.
- **Keepfold Teams license:** only `ee/keepfold_business/`, the separate `keepfold-business` package. It is the Keepfold Teams server: sign-in, roles, spaces and grants, the steward queue, the audit trail, the team web pages and the license check. You may read it, try it and develop with it. Running it for a business needs a paid subscription for the active users, and it is free for 30 days and up to 5 users to try. The license text is a draft that a lawyer has not reviewed yet.

The core never imports the Keepfold Teams package. A team vault opened without the team server serves nothing, and `keepfold vault release <path>` turns it back into a plain vault with no key. Your data is never held back: export always works, even when a license has lapsed. [docs/TEAM.md](docs/TEAM.md) explains how to set up and run a team server; [docs/STABILITY.md](docs/STABILITY.md) says what plugins can rely on.

## License

MIT for everything outside `ee/keepfold_business/`. See [LICENSE](LICENSE). The Keepfold Teams package has its own license, described [above](#mit-and-keepfold-teams).
