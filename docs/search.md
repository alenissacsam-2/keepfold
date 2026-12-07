# Search index

## Page text in memory, and the lazy-bodies threshold

Each process keeps one row per open page in memory: its kind, title and front matter, and, up to a
point, its text. In a vault of more than `index.lazy_bodies_above` pages (default 200,000) the
rows hold no text; a tool that needs a page's text reads it from `.keepfold/index.db` when it asks
(one page for a find, a read or a prime), and a job that goes over many pages, such as a night job,
a harvest or a rebuild of the semantic index, streams the text a few hundred pages at a time. The
answers are the same either way; only the memory and the order of the reads differ. A vault at or
below the threshold keeps every text in memory, as before. To change it, add to
`~/.keepfold/config.yaml`:

```yaml
index:
  lazy_bodies_above: 200000   # a whole number, 0 or more; anything else is the default
```
