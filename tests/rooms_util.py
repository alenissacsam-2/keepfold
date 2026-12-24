"""Test helper: a vault moved into the room folders by hand (what `keepfold layout rooms` does)."""

from keepfold import vault_format
from keepfold.vault import CHAT_ARCHIVE, Vault


def move_to_rooms(v: Vault) -> None:
    """Rename every kind's folder (and the chat archive) to its room folder, then stamp rooms-1."""
    for kind, room in Vault.ROOM_DIRS.items():
        old = v.root / Vault.KIND_DIRS[kind]
        if old.is_dir():
            (v.root / room).parent.mkdir(parents=True, exist_ok=True)
            old.rename(v.root / room)
    chats = v.root / CHAT_ARCHIVE
    if chats.is_dir():
        (v.root / Vault.ROOM_CHATS).parent.mkdir(parents=True, exist_ok=True)
        chats.rename(v.root / Vault.ROOM_CHATS)
    with v.lock():
        vault_format.save(v, vault_format.with_layout(vault_format.state(v.root).stamp, "rooms-1"))
