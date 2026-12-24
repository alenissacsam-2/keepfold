"""The importers' menu: `SOURCES` (a `--source` value -> the importer it forces), the labels of
the notes flavours and `GUIDES`, the steps the app shows to get each export.
"""

from __future__ import annotations

import sys

from keepfold import chats, memrec

__all__ = [
    "LABELS",
    "SOURCES",
    "GUIDES",
]


LABELS = {"obsidian": "Obsidian", "notion": "Notion", "notes": "Notes"}


# --source value -> the importer it forces
SOURCES = {
    **dict.fromkeys(chats.EXPORT_DIRS, "chats"),
    "google-activity": "takeout",
    **dict.fromkeys(LABELS, "notes"),
    "calendar": "calendar",
    "docs": "docs",
    "repos": "repos",
    "highlights": "highlights",
    "mail": "mail",
    "selfchat": "selfchat",
    "whatsapp": "whatsapp",
    "sheets": "sheets",
    "location": "location",
    "photos": "photos",
    "spotify": "spotify",
    "voice-memos": "voice-memos",
    "zotero": "zotero",
    "anki": "anki",
    "hermes": "hermes",
    **dict.fromkeys(memrec.ADAPTERS, "memory"),
}  # another memory tool's export


GUIDES = {
    "notes": {
        "name": "Notes (Obsidian, Notion or a folder)",
        "link": "https://www.notion.com/help/export-your-content",
        "steps": [
            "Obsidian: nothing to export; pick your vault folder (the one holding "
            ".obsidian). Hidden folders and attachments are skipped.",
            "Notion: open Settings, then General, and click Export all workspace content.",
            "Set Export format to Markdown & CSV, include everything, and click Export.",
            "Download the .zip from Notion's email (or the download that starts).",
            "Any other notes app: export or copy your notes as .md or .txt files into one folder.",
        ],
        "wait": "instant for a folder; minutes to hours for a large Notion workspace",
        "pick": "the Obsidian vault folder, the Notion .zip as it is, or the folder of notes; "
        "a note with private: true in its frontmatter stays private",
    },
    "calendar": {
        "name": "Calendar (Google, Outlook or Apple)",
        "link": "https://support.google.com/calendar/answer/37111",
        "steps": [
            "Google Calendar (on a computer): Settings (gear) > Settings > Import & "
            "export > Export; a .zip of .ics files downloads.",
            "Outlook (classic, Windows): open Calendar, File > Save Calendar, click More "
            "Options, set Date Range to Whole calendar and Detail to Full details, then "
            "save as iCalendar (.ics).",
            "Outlook.com: Settings > Calendar > Shared calendars > Publish a calendar, "
            "pick All details, Publish, then open the ICS link to download the file.",
            "Apple Calendar (Mac): select a calendar in the list, then File > Export > "
            "Export and save the .ics (one calendar at a time).",
        ],
        "wait": "instant",
        "pick": "the .ics file, or Google's .zip as it is; attendees' emails are left out",
    },
    "docs": {
        "name": "Documents (PDF, Word, text)",
        "link": "",
        "steps": [
            "Nothing to export: put the PDFs, Word (.docx), PowerPoint (.pptx), .md and .txt "
            "files you want Keepfold to know into one folder (subfolders are fine).",
            "Each document becomes one page: its title, its date and its first 1,500 "
            "characters. Encrypted and scanned (image only) PDFs are skipped.",
        ],
        "wait": "instant",
        "pick": "paste the full path of the folder",
    },
    "repos": {
        "name": "Your code projects (git)",
        "link": "",
        "steps": [
            "Nothing to export: pick the folder that holds your git projects, such as "
            "C:\\Users\\you\\Projects. Projects one or two folders down are found.",
            "Each project becomes one page: its README's start, its languages (from file "
            "names such as package.json), and your commit count, dates and last 20 commit "
            "messages. Code, diffs and other files are never read.",
        ],
        "wait": "seconds",
        "pick": "paste the full path of the folder of projects",
    },
    "highlights": {
        "name": "Reading highlights (Kindle, Readwise, Pocket)",
        "link": "https://readwise.io/export",
        "steps": [
            "Kindle: plug it in by USB and copy documents/My Clippings.txt.",
            "Readwise: open readwise.io/export and click Export to CSV.",
            "Pocket: the export .csv (or its .zip), if you saved one.",
        ],
        "wait": "instant",
        "pick": "My Clippings.txt, the Readwise .csv, or the Pocket .csv or .zip",
    },
    "mail": {
        "name": "Sent mail (Gmail or any .mbox)",
        "link": "https://takeout.google.com",
        "steps": [
            "Gmail: open takeout.google.com, click Deselect all, tick Mail, click All "
            "Mail data included, untick Include all messages in Mail, tick only Sent, "
            "then OK.",
            "Click Next step and Create export; download the .zip from Google's email "
            "and unzip it.",
            "Other mail apps (Thunderbird, Apple Mail): export the Sent folder as .mbox.",
            "Each month becomes one page of the mail you sent: the date, subject, the "
            "names you wrote to and your own words. Quoted replies, forwarded parts, "
            "signatures and e-mail addresses are left out.",
        ],
        "wait": "hours to a day for Takeout; instant for a file",
        "pick": "the .mbox file (unzipped) or a folder of them",
    },
    "selfchat": {
        "name": "Notes to self (WhatsApp, Telegram)",
        "link": "https://telegram.org/blog/export-and-more",
        "steps": [
            "WhatsApp (phone): open the chat with yourself (Message yourself), tap the "
            "menu (or the chat's name on an iPhone), then More > Export chat > Without "
            "media, and save the .zip or .txt.",
            "Telegram Desktop: Settings > Advanced > Export Telegram data; tick Personal "
            "chats, choose Machine-readable JSON, Export, then use result.json.",
            "Only your own messages are kept, one line each; photos and other media "
            "become [photo] and the like, and are never copied. Forwarded messages are "
            "left out.",
        ],
        "wait": "instant on WhatsApp; minutes for a Telegram export",
        "pick": "the WhatsApp .txt or .zip, or Telegram's result.json",
    },
    "whatsapp": {
        "name": "WhatsApp chat with other people",
        "link": "https://faq.whatsapp.com/1180414079177245",
        "steps": [
            "WhatsApp (phone): open the chat, tap its name, then Export chat > Without "
            "media, and save the .txt (or the .zip).",
            "Run the import with --me and your own name as the chat shows it. Only your "
            "messages are kept, one line each on a private page; what other people wrote "
            "is never read into a page.",
            "Sentences where you speak about yourself (I am, my...) wait in Review for "
            "your click; nothing is saved as a fact before it.",
        ],
        "wait": "instant",
        "pick": "the WhatsApp .txt or .zip, and your name",
    },
    "sheets": {
        "name": "Spreadsheets (.csv, .tsv, .xlsx)",
        "link": "https://support.google.com/docs/answer/181352",
        "steps": [
            "Google Sheets: File > Download > Microsoft Excel (.xlsx) or Comma-separated "
            "values (.csv). Excel: Save As .xlsx or .csv.",
            "Each sheet becomes one private page: the header row and up to 500 rows. A row "
            "with more cells than the header is left out, and hidden sheets are skipped.",
        ],
        "wait": "instant",
        "pick": "the file, or a folder of them",
    },
    "location": {
        "name": "Location (Google Timeline)",
        "link": "https://takeout.google.com",
        "steps": [
            "Older exports: open takeout.google.com, click Deselect all, tick Location "
            "History (Timeline), then Next step and Create export; download the .zip.",
            "Timeline kept on your phone: on Android open Settings > Location > Location "
            "services > Timeline > Export Timeline data (on an iPhone, Google Maps' "
            "Timeline settings offer the same export), and save Timeline.json or "
            "location-history.json.",
            "Each day keeps one city, from the addresses in the export. Coordinates, "
            "street addresses and raw location points never reach a page; a day with no "
            "address is left out (phone exports often have none).",
        ],
        "wait": "hours to a day for Takeout; instant on the phone",
        "pick": "the Takeout .zip as it is, or Timeline.json",
    },
    "photos": {
        "name": "Photo dates and albums",
        "link": "",
        "steps": [
            "Nothing to export: pick the folder that holds your photos, such as "
            "C:\\Users\\you\\Pictures. Subfolders count as albums.",
            "Each month becomes one page: per day, how many photos you took and in which "
            "albums (folder names). The date comes from the photo's EXIF capture date, "
            "else the file's date. Images, thumbnails, GPS and other EXIF data are never "
            "kept.",
        ],
        "wait": "seconds to minutes",
        "pick": "paste the full path of the photo folder",
    },
    "spotify": {
        "name": "Spotify listening",
        "link": "https://www.spotify.com/account/privacy/",
        "steps": [
            "Open spotify.com/account/privacy (signed in) and request your Account data "
            "(about 5 days, the last year) or your Extended streaming history (up to 30 "
            "days, every year).",
            "Download the .zip from Spotify's email.",
            "Each year becomes one page: total hours, your top 20 artists and top 20 "
            "tracks by time, and your top podcasts. Nothing per play is kept. The "
            "account data's liked songs (YourLibrary.json) become one page.",
        ],
        "wait": "about 5 days for account data; up to 30 days for the extended history",
        "pick": "Spotify's .zip as it is, or its folder",
    },
    "voice-memos": {
        "name": "Voice memos",
        "link": "",
        "steps": [
            "Copy your recordings into one folder on this computer: your phone's voice "
            "recorder files, or WhatsApp voice notes (Android: WhatsApp/Media/WhatsApp "
            "Voice Notes). .m4a, .mp3, .wav, .ogg, .opus and .aac files are read, "
            "subfolders too; a recording over 2 hours is skipped.",
            "Each recording becomes one private page of what you said, transcribed on "
            "this computer by a local speech model (about 150 MB, installed once when "
            "you click Install). The audio is never copied into Keepfold and never leaves "
            "this computer; silence and noise are left out.",
        ],
        "wait": "the transcribing runs on this computer: seconds to a minute per minute of audio",
        "pick": "paste the full path of the folder of recordings",
    },
    "anki": {
        "name": "Anki decks",
        "link": "https://docs.ankiweb.net/exporting.html",
        "steps": [
            "In Anki: File > Export, Anki Deck Package or Collection Package, tick Support "
            "older Anki versions, then pick the file here.",
            "Or pick your Anki profile folder ("
            + {
                "win32": "%APPDATA%\\Anki2\\<profile>",
                "darwin": "~/Library/Application Support/Anki2/<profile>",
            }.get(sys.platform, "~/.local/share/Anki2/<profile>")
            + "): Keepfold reads a copy and never changes Anki.",
        ],
        "wait": "instant",
        "pick": "the .apkg or .colpkg file, or paste the full path of your Anki profile folder",
    },
}
