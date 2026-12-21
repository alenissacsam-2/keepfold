# Plan
A learning path is the journey a student follows: one or more `track` pages (its phases) that share a `path` key. `keepfold paths` (CLI) and the Study page show them.
- **Make or extend a path.** `keepfold_find(kind="track")` first (rows carry `path`). New path: `keepfold_add(kind="track", title, fields={path: <short-key>, subject?, deadline?, summary})`. Next phase of the same journey: a new track with the same `path`. Change it later with `keepfold_patch(op="set_field", target="path", text=<key>)`. A placement sprint needs no `path`; Keepfold files it under Placement prep, and the add's `next` says so.
- **Add steps.** `- [ ] ` lines under `## Steps` with `append_to_section`; a heading per block (`## Week 2`) with `target` set to it. Tick with `check_item` only when the student did it.
- **Link concepts.** `fields.subject` takes domain or concept names (a list); a step may name a concept as `[[concept-id]]`. Find the id first with `keepfold_find(kind="concept")`; never invent one.
- **An outside syllabus** (a course page, a PDF, a pasted list): the student gives it to you in this chat; you read it and append its lessons as steps, in order. Keepfold never fetches it; do not ask for a URL to be fetched.
- Plans have no dates. Only tests (`assessment`) and a track's `deadline` do. Say in one line what you saved.
