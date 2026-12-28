"""Sync between a person's own devices through a "relay folder": any folder a sync tool carries
(OneDrive, Dropbox, Google Drive, Syncthing, a USB stick). No server, no account, no port.

The relay holds public keys and age-encrypted, signed files only, never a page, an event or a
key's private half. Layout (`relay`): `devices.json` (the signed device list, public),
`pending/<kid>.json` (a new device's public entry while it waits for approval),
`<kid>/snapshot.age` and `snapshot.sig` (the first copy of the vault for device `kid`, sealed to it
alone), `<kid>/<seq>.bundle` (what that device wrote since: events, changed pages and forget
keys, sealed to every live device and signed; `bundle` is the format), `<kid>/acks.json` (how far
that device applied each other's bundles, so they can be deleted). `pairing` adds a device;
`engine` is the round that keeps them in step (`keepfold sync now`); `apply`, `pages`, `state`
and `crashpoint` are its parts.

Rules: the relay is never inside the vault and never holds it; a file from the relay is size
capped and checked (signer, then signature) before it is decrypted; a copy of the device list
is adopted when it extends ours, and a copy that grew apart from ours is merged
(`devicekeys.adopt_list`).
"""
