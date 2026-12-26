# Setting up Keepfold

Moved to [INSTALL.md](INSTALL.md). The section on running many AI apps at once is now [INSTALL.md](INSTALL.md#many-ai-apps-at-once).

The night check that flags statements that disagree runs on its rules alone. Its optional model is not used yet (no language passed its gate), so `keepfold model download nli` refuses unless you add `--force` (about 360 MB, 450 MB for the Business edition) into `~/.keepfold/models`.
