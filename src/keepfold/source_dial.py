"""The Source Dial's two lines on every import card: what enters the vault, and what stays out.
Each pair is one sentence per side, taken from docs/PRIVACY.md's line for that source (a test
holds the sources equal to the import cards'). Static text: it names no page and reads no vault."""

from __future__ import annotations

from keepfold.i18n import t

LINE_MAX = 120


def _pair(enters: str, stays_out: str) -> dict[str, str]:
    return {"enters": enters, "stays_out": stays_out}


def dial() -> dict[str, dict[str, str]]:
    """{source: {enters, stays_out}} in the current language, for every import card."""
    return {
        "claude": _pair(
            t("Your own messages, and at most two AI sentences after each question."),
            t("The rest of every AI reply, code, and secrets (redacted)."),
        ),
        "chatgpt": _pair(
            t("Your own messages, and at most two AI sentences after each question."),
            t("The rest of every AI reply, code, and secrets (redacted)."),
        ),
        "gemini": _pair(
            t("Your own prompts from Google Takeout."),
            t("The rest of every AI reply, and secrets (redacted)."),
        ),
        "perplexity": _pair(
            t("Your own questions from each thread."),
            t("The rest of every AI answer, and secrets (redacted)."),
        ),
        "google-activity": _pair(
            t("The searches, videos and Chrome visits you export, with their dates."),
            t("Secrets (redacted), and every Takeout file you do not add."),
        ),
        "notes": _pair(
            t("Each .md or .txt note becomes a page."),
            t("Secrets (redacted). You choose who may read the pages."),
        ),
        "calendar": _pair(
            t("Event titles, times and places from your .ics file."),
            t("Attendees' email addresses, and secrets (redacted)."),
        ),
        "docs": _pair(
            t("The text of PDF, Word, slide, .md and .txt files in the folder you name."),
            t("Hidden folders, encrypted files, other file types, and images inside documents."),
        ),
        "repos": _pair(
            t("Per project: your commit messages, its languages and the start of its README."),
            t("Code, diffs, other people's commits and manifest files."),
        ),
        "highlights": _pair(
            t("Book or article titles, authors, your highlights, notes and dates."),
            t("Anything else on the Kindle, Readwise or Pocket."),
        ),
        "mail": _pair(
            t("Subject, date, recipients' names and your own words from sent mail."),
            t("Email addresses, mail you received, quoted text, drafts and attachments."),
        ),
        "selfchat": _pair(
            t("Your own messages to yourself, one line each."),
            t("Other people's chats, photos, voice notes and other files."),
        ),
        "location": _pair(
            t("One city per day from your Google Timeline."),
            t("Coordinates, street addresses, place names and movements."),
        ),
        "photos": _pair(
            t("How many photos per day, and your album (folder) names."),
            t("The images, thumbnails, GPS and every other EXIF field."),
        ),
        "spotify": _pair(
            t("Hours per year, and your top artists, tracks and podcasts."),
            t("Single plays, IP address, device, country and payments."),
        ),
        "voice-memos": _pair(
            t("A transcript of each recording, made on this computer."),
            t("The audio itself: it never leaves this computer."),
        ),
        "anki": _pair(
            t("Per deck: card and review counts, recall, and up to 10 leech cards."),
            t("Your other cards, your review history line by line, media and sync data."),
        ),
    }
