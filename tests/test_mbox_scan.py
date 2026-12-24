"""importers.mbox reads an .mbox as the standard library's mailbox.mbox does (the same
messages, the same bytes) and keeps only three headers of each."""

import mailbox

import pytest

from keepfold.importers.mbox import MboxScan

TEXT = (
    b"junk before the first message\n"
    b"From a@x.org Mon Nov  2 09:00:00 2026\n"
    b"From: Asha <A@X.org>\nX-Gmail-Labels: Sent,\n Important\nMessage-ID: <1@x>\n"
    b"Subject: one\n\nbody one\n\n"
    b"From b@x.org Mon Nov  2 09:00:00 2026\n"
    b"from: b@x.org\nmessage-id: <1@x>\n\r\nbody two\r\n\r\n"
    b"From c@x.org Mon Nov  2 09:00:00 2026\n"
    b"Subject: headers only, no blank line, no end of line"
)


@pytest.mark.parametrize(
    "text",
    [TEXT, TEXT + b"\n", TEXT.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"), b"", b"x\ny\n"],
)
def test_the_same_messages_as_the_standard_library(tmp_path, text):
    f = tmp_path / "a.mbox"
    f.write_bytes(text)
    box, scan = mailbox.mbox(f, create=False), MboxScan(f)
    try:
        assert len(scan) == len(box)
        for i, key in enumerate(box.iterkeys()):
            # the standard library trims the separator's blank line by this platform's line
            # ending only; the scan trims either, so compare without the trailing blank lines
            ours, theirs = scan.raw(i), box.get_bytes(key)
            assert ours.replace(b"\r\n", b"\n").rstrip(b"\n") == theirs.replace(
                b"\r\n", b"\n"
            ).rstrip(b"\n")
    finally:
        box.close()
        scan.close()


def test_it_keeps_from_labels_and_message_id(tmp_path):
    f = tmp_path / "a.mbox"
    f.write_bytes(TEXT)
    scan = MboxScan(f)
    assert [scan.sender(i) for i in range(3)] == ["Asha <A@X.org>", "b@x.org", ""]
    assert scan.labels(0) == "Sent, Important" and scan.labels(1) == ""
    assert scan.mid(0) == scan.mid(1) != 0 and scan.mid(2) == 0  # equal ids, equal numbers
    scan.close()
