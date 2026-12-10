# Setting up Keepfold

Moved to [INSTALL.md](INSTALL.md).

## Many AI apps at once

If you start many MCP clients (several chat windows, an editor, a terminal agent and the app, say), you do not need to set anything. They all share one brain per notes folder, so the notes load once and each new client starts in a fraction of a second. To make every client run its own copy instead, set `KEEPFOLD_NO_BRAIN=1` in that client's environment. `keepfold brain` runs the brain by hand; see [GUIDE.md](GUIDE.md#4-terminal-commands-worth-knowing).
