# Keepfold Teams

The team server for Keepfold (this package is `keepfold-business`; the code, the commands and the config keys keep the name `business`): one office machine runs `keepfold business serve`, and each member's
AI apps connect to it with a personal token. It adds spaces, roles, grants, a steward queue, an
audit chain and an offline license check on top of the MIT core.

Keepfold Teams has two plans. **Teams** is for small groups: shared spaces and a team server on a laptop or a VPS. **Enterprise** adds single sign-on and SCIM, key management, audit export, retention rules and an admin console.

- **The boundary, in two lines:** the Keepfold core (`keepfold`, everything under `src/keepfold/`)
  is MIT and never imports this package; this package (`ee/keepfold_business/`) is source-available
  under its own license (the Keepfold Teams license). Reading, evaluation and development are free; production
  use by a business needs a paid subscription for its active users.
- **Licence:** see `LICENSE`. It is a draft for lawyer review and not yet in force.
- **How it plugs in:** through the core's entry points `keepfold.business` (the access filter) and
  `keepfold.cli` (`keepfold business ...`). A vault marked as a Keepfold Teams vault with no working
  filter serves nothing.

## Evaluation

A new team root runs in evaluation mode: **30 days and up to 5 users**, with no key and no network
call. When the 30 days end, shared spaces stop being served until a key is installed. The state, the
days left and the team id show in `keepfold business license status`, on every team page and in
the server log.

## Install a license key

1. Ask for a key for your team id (shown by `keepfold business license status`).
2. Put the key text in the `license install` command, or give it a file holding the key:

```
keepfold business license install KFB1....
keepfold business license install path/to/key.txt
keepfold business license status
keepfold business license remove
```

The key is checked offline, at server start and once a day, against the public keys shipped in
`keys.json`. It is bound to one team root, names a number of seats, and has an expiry date. After it
expires there are 14 days of grace with a banner. Activating more users than the seats is refused;
nobody who is already active is cut off.

## Your data is never held back

In every license state, including expired:

- every user can export their own personal space, and admins and stewards can export shared
  spaces;
- sign-in and every user's personal space keep working;
- every vault is plain Markdown and JSONL on your disk, and `keepfold vault release <path>` turns
  a team vault back into a plain vault that the free core opens with no key and no Business package.

## Run the tests

`uv run --all-packages pytest ee/keepfold_business/tests`

Signing keys are made on the owner's machine with `ee/tools/issue_key.py`; the private key never
enters the repo (a core test fails if a tracked file holds one).
