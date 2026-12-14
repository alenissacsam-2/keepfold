# Move your Memobase memories into Keepfold

Memobase keeps a profile, events, gists and blobs for each of your users, on a server you run. Memobase has no export, so you save what its HTTP API returns to a file, then let Keepfold read that file.

Keepfold reads files only. It never talks to Memobase and never sees your project key.

## How well this is tested

This import is tested on hand-written files only. We wrote them from Memobase's docs and source code, not from a real export, because its server will not start without an AI model key. A real export may carry fields this guide does not name, so check the Review list after you import. If an import misses something, open an issue that describes what was missed; never attach your real export. Details: [migration benchmark](../benchmarks/migration.md#tested-on-a-real-export).

## What moves over

| In Memobase | In Keepfold |
|---|---|
| A profile line with the topic `basic_info`, `contact_info`, `education`, `demographics`, `work` or `life_event` | A line that waits in Review, for your Profile page. |
| A profile line with the topic `interest` or `psychological` | A line that waits in Review, for your Preferences page. |
| A profile line with any other topic, or none | A line that waits in Review, for your Profile page. |
| An older text of a profile line (from an event's `profile_delta`) | A line that waits in Review. It does not go under `## Past`. |
| A gist, or an event's `event_tip` | A line that waits in Review, for your Profile page. |
| A chat blob | A chat page with only your own messages. |
| A doc blob | A page. |
| A summary blob | A page. |
| A code blob | Not imported. |
| An image, transcript or any other blob type | Not imported. |
| Embeddings, similarity scores, the buffer | Not imported. |

More detail:

- Every Memobase line waits in Review, because Keepfold treats each one as a guess. You confirm the ones that are true. A line that waits in Review has no `(since DAY)` date.
- A profile line reads `sub_topic: content`, or just the content when there is no sub-topic.
- An older text: for each topic and sub-topic, the texts in the events' `profile_delta` lists are read oldest first. A text that differs from the live profile line is an older text. A text that comes back after a change (A, then B, then A again) is read once, at its first turn.
- Only the text of a line is kept. The user id, the project, the topic and sub-topic as tags, and other attributes are not.
- A line already in your vault, or one you marked Not me or asked to forget, is skipped. A secret in a line (a key, a token) is saved as `[redacted]`.
- A chat keeps only the messages with the role `user`. Each message is dated by its `created_at`, else by the blob's `created_at`, else by the day of the import.
- A page takes its title from the blob's `fields` (`title`, else `name`), and its date from the blob's `created_at`.
- A blob with an `id` is recognised on a later run. A blob without one is named by its place in the file, so give each blob an `id`.

## Make the export

Keepfold does not ship a Memobase export script. Write a small one of your own: loop over your user, call your server's HTTP API, and save what comes back as one JSON file. Dump only your own user, because Keepfold lands every user in the file in your vault.

The routes and rows, as the open Memobase server defines them:

- Profile: `GET /users/profile/{id}`. Each row has `id`, `content`, `created_at`, `updated_at` and `attributes` with `topic` and `sub_topic`.
- Events: `GET /users/event/{id}?topk=N`. Each row has `id`, `created_at` and `event_data` with `profile_delta` (a list of `content` and `attributes`), `event_tip` and `event_tags`.
- Gists: in the same response, or from `/users/event_gist/search/{id}`. Each row has `gist_data.content`.
- Blobs: each row has `blob_type`, `blob_data`, `fields` and `created_at`. Keepfold reads the types `chat` (`blob_data.messages`, each with `role`, `content` and `created_at`), `doc` (`blob_data.content`) and `summary` (`blob_data.summary`).

Save them in this shape:

```json
{"project": "p1", "users": [
  {"user_id": "u1", "profiles": [], "events": [], "gists": [], "blobs": []}
]}
```

These variations work too:

- `users` as a bare list, or one user unit on its own;
- JSON Lines, one user unit per line;
- each of `profiles`, `events`, `gists` and `blobs` as a list of rows, or as the API's own response (`{"data": {"profiles": [...]}}`).

A user unit needs at least one of `profiles`, `events`, `gists` or `blobs`.

## Run the import

First look at what would land. This is a dry run and writes nothing:

```bash
keepfold import --source memobase memobase-dump.json
```

When the report looks right, add `--yes` to write:

```bash
keepfold import --source memobase memobase-dump.json --yes
```

Running the same file again adds only items that are new or whose text changed. Each run prints a batch id. To remove everything one import added, lines, pages and chats, run:

```bash
keepfold import undo <batch>
```

Something you changed since the import stays, and the undo message counts it. An item you undid stays out of later runs.

## Limits

- Not confirmed: the project key header, and whether Memobase Cloud serves the same routes. Only the open server's code was read. The dump shape above is Keepfold's own, and its tests use hand-written files.
- One run reads one file.
- In JSON Lines, a bad line is skipped and the report gives its line number; the rest still imports. A line over 8 MB is skipped.
- `NaN` and `Infinity` are not valid JSON. A file holding one is read line by line as JSON Lines, so a pretty-printed dump with one imports nothing.
- A file over 2 GB is not read at all.
- A user unit with none of the four lists, or one that is not an object, is skipped and listed in the report.
- Code, image and transcript blobs are not imported.

## What is tested

- Profile topics and sub-topics come through as claims, with the topic kept.
- Profile delta history makes older values past claims, and a delta that equals the live line is not counted as past.
- Gists and tips come through as episodes, and chat blobs keep only the user's turns.
- Oversize files are not read, and bad lines or units are skipped and counted.

These tests run on small hand-made files shaped like Memobase's export format (`tests/fixtures/memimport/memobase/`), not on a real export from Memobase. If your export differs, tell us.
