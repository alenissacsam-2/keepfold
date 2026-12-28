
## X4.5: zip-slip and 100:1 bomb through every archive reader

Result: PASS after one fix. Test `tests/test_archive_safety.py` (probe `tests/archive_probe.py`).
Each archive runs through every reader in a fresh process; peak working set is read from the OS.

| Archive | Escapes | Peak RAM (all readers) | Outcome |
|---|---|---|---|
| zip-slip (8 hostile names, a symlink) | 0 | 47 MB | restore refuses; in-memory readers write nothing |
| 1 GiB zeros under each reader's file name | 0 | 61 MB | chats, takeout, calendar, restore refuse; the rest skip the member with a reason |
| 1 GiB `inner.zip` | 0 | 97 MB | refused (was "File is not a zip file" after decompressing all of it) |
| .docx / .pptx 190 MB XML, .xlsx 45 MB | 0 | 247 MB | read within caps |
| 1 GiB `collection.anki21` in an .apkg | 0 | 245 MB | refused (was: 1 GiB written to a temp file first) |

Bar: 0 escapes, 0 readers over the cap (cap used: 1 GiB; idea bar 2 GB). Max measured 247 MB.

Fix: `importers.files.zip_bomb` (members over 1 MB unpacking to over 100x, the bar restore already
used) now guards the shared reader (read time; a nested zip at listing time, since opening it
decompresses it), Anki's .apkg, and the Ollama zip unpack. Not covered by a bomb test: the
.tar.zst Ollama unpack and the Linux update tarball (Linux only; both use tarfile's "data"
filter, so escapes are refused, but there is no size cap); COGX stops at its own total cap and
reports "truncated" rather than refusing.
