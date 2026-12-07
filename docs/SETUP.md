# Setting up Keepfold

Moved to [INSTALL.md](INSTALL.md).

## Local model only

Set this in `~/.keepfold/config.yaml` to keep everything on this PC:

```yaml
privacy:
  local_model_only: true
```

With it on, an AI app that is not a local model (LM Studio and similar) gets only the pinned core over MCP, no cloud model is called, and every automatic outside call (update check, cloud processing, web fetch) is off. `keepfold doctor --privacy` and the app's Status page show one line saying it is on. Only you can set it: no MCP tool can write it.
