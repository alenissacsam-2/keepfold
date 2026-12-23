"""Sync between a person's own devices through a "relay folder": any folder a sync tool carries
(OneDrive, Dropbox, Google Drive, Syncthing, a USB stick). No server, no account, no port.

The relay holds public keys and age-encrypted, signed files only, never a page, an event or a
key's private half. Layout (`relay`): `devices.json` (the signed device list, public),
`pending/<kid>.json` (a new device's public entry while it waits for approval),
`<kid>/snapshot.age` and `snapshot.sig` (the first copy of the vault for device `kid`, sealed to it
alone). `pairing` is the flow that adds a device; the incremental bundles in `<kid>/` come next.

Rules: the relay is never inside the vault and never holds it; a file from the relay is size
capped and checked (signer, then signature) before it is decrypted; a copy of the device list
is adopted only when it extends ours (`devicekeys.adopt_list`).
"""
