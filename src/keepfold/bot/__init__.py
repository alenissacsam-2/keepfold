"""The Telegram bot (P1-01): capture, the due list, the daily review and reminders from a phone.

Off by default. Nothing in this package reaches the network unless `bot.enabled` is true in
~/.keepfold/config.yaml, and then only `client.py` does, and only to api.telegram.org (an entry in
keepfold.egress). It polls outward (long poll); no port is opened. The token lives in the
credential store; the one paired chat id, the poll offset and the pairing code live in
~/.keepfold/bot.json on this PC, never in the vault.
"""
