# Installing Keepfold in China (and other places that cannot reach huggingface.co)

This page is for you if the search model download stops with "Could not reach huggingface.co" or "Your network blocked huggingface.co". Everything else in [INSTALL.md](INSTALL.md) applies as written. This page only adds the one setting that lets the model download use a mirror, and points to the other downloads that may need one.

You can skip all of this for now: without the model, search uses keywords only and new notes are not filed under topics.

## 1. What is blocked, and what is not

| Download | Where it goes | What to do |
|---|---|---|
| The search model (about 65 MB for Fast, about 200 MB for Best for meaning) | huggingface.co | Use the model mirror below |
| Keepfold itself and its Python packages | pypi.org, files.pythonhosted.org, github.com (through uv) | Use a PyPI mirror for uv (section 4) |
| The Keepfold installer and updates | github.com | Download from the [Releases page](https://github.com/alenissacsam-2/keepfold/releases/latest) by any route you can reach. The automatic update check is off until you turn it on |

## 2. Set the model mirror (off until you do)

A mirror is a website that serves the same model files from a host you can reach, for example `https://hf-mirror.com`. Choose one you trust: you are asking its operator to serve you the files (section 5 says what it can see).

Open `~/.keepfold/config.yaml` (on Windows, `C:\Users\<you>\.keepfold\config.yaml`) in a text editor and add:

```yaml
models:
  mirror: https://hf-mirror.com
```

Save it, then download the model again:

```
keepfold model download
```

It says which host it uses before it starts: `downloading through your mirror hf-mirror.com instead of huggingface.co`. The **Download** button in the app's **Setup** runs the same command, so it uses the mirror too.

Instead of the file, you can set the environment variable `KEEPFOLD_MODEL_MIRROR` to the address. It wins over the file. For a quick one-off in PowerShell:

```
$env:KEEPFOLD_MODEL_MIRROR = "https://hf-mirror.com"
keepfold model download
```

To go back to huggingface.co, delete the `mirror` line (and unset the variable).

### What Keepfold accepts

- An `https://` address only. `http://` is refused.
- A host name, with an optional port and path. An IP number, a user name or password in the address, a query (`?x=y`) or a `#` part is refused, and Keepfold stops before it downloads anything.
- One host. Keepfold uses no other site for the model.

### The mirror cannot swap the model

Keepfold pins the model by revision and by the SHA-256 of every file. After the download it hashes each file. If one differs, it deletes the file, writes no "downloaded" marker and stops with "The downloaded search model did not match the expected file". A mirror that serves a different or damaged model gets nowhere, and you lose only the time of one download. Run `keepfold model download` again, or remove the mirror line to use huggingface.co.

The setting covers the search model and the optional disagreement checker (`keepfold model download nli`). It does not cover the voice memo model (`keepfold model download --voice`), which keeps using huggingface.co.

If you already set `HF_ENDPOINT` for other tools, the download library reads it too. Prefer `models.mirror`: Keepfold checks that address, says the host aloud and hashes the files.

## 3. Check that it worked

```
keepfold model status
```

It should say the model is ready. Then `keepfold doctor` for the full check.

## 4. Mirrors for uv (Keepfold itself)

The Windows installer, `uv tool install` and `uv sync` all use uv, and uv reads its own settings. These two are uv's, not Keepfold's, and the address after each `=` is yours to choose:

```
UV_DEFAULT_INDEX=https://pypi.tuna.tsinghua.edu.cn/simple
UV_PYTHON_INSTALL_MIRROR=<a mirror of python-build-standalone you can reach>
```

Set them as environment variables for your user before you start the installer or the command. See uv's documentation for the details of each.

## 5. What the mirror host sees

The mirror's operator can see your IP address and which model files you ask for (the name and revision of the pinned model). Keepfold sends nothing about you, no notes and no account. The files you get are checked against Keepfold's own pinned hashes, so what you use is the same model as from huggingface.co. The full list of hosts Keepfold can contact, with this one marked opt-in, is in [NETWORK.md](NETWORK.md).
