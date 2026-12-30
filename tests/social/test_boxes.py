"""sealed boxes (core/social/boxes.py): only the friend opens one, and only the
one that was meant"""

from __future__ import annotations

import base64

import pytest

from core.social import boxes as B

ALICE, BOB, EVE = "sp_alice", "sp_bob", "sp_eve"
ID = "0b6f0a52-6f0e-4b0c-9a35-0c1f3f0a7d11"


@pytest.fixture
def keys():
    return {who: B.new_keypair() for who in (ALICE, BOB, EVE)}


def _seal(keys, text="hey, heard this?", *, who=ALICE, to=BOB, message_id=ID, **more):
    return B.seal(keys[who][0], keys[to][1], message_id=message_id, sender=who, recipient=to,
                  inside={"type": "text", "text": text, "at": 1798650000, **more})


def _open(keys, box, *, who=BOB, sender=ALICE, message_id=ID):
    return B.open_box(keys[who][0], box["ciphertext"], box["nonce"], message_id=message_id,
                      sender=sender, recipient=who)


def test_a_friend_reads_it_and_nobody_else(keys):
    box = _seal(keys)
    assert _open(keys, box)["text"] == "hey, heard this?"
    assert B.sender_key(box["ciphertext"]) == keys[ALICE][1]
    with pytest.raises(B.Unreadable):
        B.open_box(keys[EVE][0], box["ciphertext"], box["nonce"], message_id=ID, sender=ALICE, recipient=BOB)


def test_nothing_readable_leaves(keys):
    box = _seal(keys, text="the surprise party is on friday")
    raw = base64.b64decode(box["ciphertext"])
    for word in (b"surprise", b"text", ID.encode(), ALICE.encode(), BOB.encode()):
        assert word not in raw


def test_every_changed_byte_is_noticed(keys):
    box = _seal(keys, text="x")
    raw = bytearray(base64.b64decode(box["ciphertext"]))
    for at in (0, 1, 32, 33, 48, 49, len(raw) - 1):
        bent = bytearray(raw)
        bent[at] ^= 1
        with pytest.raises(B.Unreadable):
            _open(keys, {**box, "ciphertext": base64.b64encode(bytes(bent)).decode()})
    with pytest.raises(B.Unreadable):
        _open(keys, {**box, "nonce": base64.b64encode(b"\0" * 24).decode()})


def test_metasync_cannot_hand_a_box_back_or_on_or_twice(keys):
    box = _seal(keys)
    # to alice herself, as if bob had written it: the shared secret is the same both ways
    with pytest.raises(B.Unreadable):
        B.open_box(keys[ALICE][0], B.seal(keys[BOB][0], keys[ALICE][1], message_id=ID, sender=ALICE,
                                          recipient=BOB, inside={})["ciphertext"],
                   box["nonce"], message_id=ID, sender=BOB, recipient=ALICE)
    raw = base64.b64decode(box["ciphertext"])
    turned = base64.b64encode(raw[:1] + B.public_bytes(keys[BOB][1]) + raw[33:]).decode()
    with pytest.raises(B.Unreadable, match="somewhere else"):
        B.open_box(keys[ALICE][0], turned, box["nonce"], message_id=ID, sender=BOB, recipient=ALICE)
    # the same one again, under another id
    with pytest.raises(B.Unreadable, match="somewhere else"):
        _open(keys, box, message_id="11111111-1111-4111-8111-111111111111")


def test_a_read_looks_like_a_short_message(keys):
    def size(**inside):
        return len(B.seal(keys[ALICE][0], keys[BOB][1], message_id=ID, sender=ALICE, recipient=BOB,
                          inside=inside)["ciphertext"])

    assert size(type="receipt", read=ID, at=1) == size(type="text", text="ok", at=1)


@pytest.mark.parametrize("letter", ["a", "é", "漢", "🎧", "\n", '"', "\\"])
def test_the_longest_text_always_fits(keys, letter):
    box = _seal(keys, text=letter * B.TEXT_MAX, more="x" * 40)
    assert len(base64.b64decode(box["ciphertext"])) <= B.BOX_MAX
    assert _open(keys, box)["text"] == letter * B.TEXT_MAX


def test_more_than_that_is_refused_before_it_is_sealed(keys):
    with pytest.raises(ValueError, match="too long"):
        _seal(keys, text="🎧" * 5000)


@pytest.mark.parametrize("junk", [None, 7, "", "###", "AAAA", "A" * 30000, base64.b64encode(b"\2" + b"a" * 90).decode()])
def test_junk_is_only_unreadable(keys, junk):
    with pytest.raises(B.Unreadable):
        _open(keys, {"ciphertext": junk, "nonce": base64.b64encode(b"n" * 24).decode()})
    with pytest.raises(B.Unreadable):
        _open(keys, {**_seal(keys), "nonce": junk})


@pytest.mark.parametrize("junk", [None, 1, "", "short", "A" * 44, "!" * 43, "A" * 42 + "B"])
def test_what_is_no_key(junk):
    assert B.public_bytes(junk) is None


def test_both_see_the_same_safety_code_until_a_key_changes(keys):
    code = B.safety_code(keys[ALICE][1], keys[BOB][1])
    assert code == B.safety_code(keys[BOB][1], keys[ALICE][1])
    assert len(code) == 12 * 5 + 11
    assert code != B.safety_code(keys[EVE][1], keys[BOB][1])
    assert B.safety_code("", keys[BOB][1]) == ""
