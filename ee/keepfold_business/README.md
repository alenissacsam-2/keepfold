# Keepfold Business

The team server for Keepfold: one office machine runs `keepfold business serve`, and each member's
AI apps connect to it with a personal token. It adds spaces, roles, grants, a steward queue, an
audit chain and an offline license check on top of the MIT core.

- **Licence:** the Keepfold Business License (draft, see `LICENSE`). The core (`keepfold`) stays MIT.
- **Boundary:** the core never imports this package. This package registers into the core's seams
  through the entry points `keepfold.business` (the access filter) and `keepfold.cli`
  (`keepfold business ...`). A vault marked as a business vault with no working filter serves nothing.
- **Status:** skeleton. Commands owned by later tasks print "not built yet".

Run its tests: `uv run --package keepfold-business pytest ee/keepfold_business/tests`.
