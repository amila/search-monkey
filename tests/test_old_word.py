import struct

import pytest

from search_monkey.extract import check_start, extract
from search_monkey.old_word import blocks, decode


def streams(text: str, flags: int = 0x0200, version: int = 0xC1):
    """The two streams of a .doc file that holds this text in one piece."""
    word = bytearray(0x400)
    struct.pack_into("<HH", word, 0, 0xA5EC, version)
    struct.pack_into("<H", word, 0x0A, flags)
    struct.pack_into("<II", word, 0x4C, len(text), 0)
    piece = struct.pack("<II", 0, len(text)) + struct.pack("<HIH", 0, len(word), 0)
    listed = b"\x02" + struct.pack("<I", len(piece)) + piece
    struct.pack_into("<II", word, 0x1A2, 0, len(listed))
    return bytes(word) + text.encode("utf-16-le"), lambda name: {"1Table": listed}[name]


def test_the_text_without_the_codes_of_fields():
    word, stream = streams("See \x13 HYPERLINK \"x\" \x14the rules\x15.\rCafé\x0bnext\x01\r")
    assert decode(word, stream) == "See the rules.\rCafé\nnext\r"


def test_rows_of_a_table():
    found = blocks("Before\rCountry\x07Days\x07\x07Canada\x0720\x07\x07After\r")
    assert [one.text for one in found if one.text] == ["Before", "Country  |  Days", "Canada  |  20", "After"]


@pytest.mark.parametrize("flags, version, why", [(0x0300, 0xC1, "password"), (0x0200, 0x65, "before Word 97")])
def test_what_cannot_be_read_says_why(flags, version, why):
    with pytest.raises(ValueError, match=why):
        decode(*streams("x", flags, version))


def test_a_file_that_is_not_word(tmp_path):
    path = tmp_path / "a.doc"
    path.write_text("hello")
    with pytest.raises(ValueError, match="not a Word file"):
        extract(path)
    with pytest.raises(ValueError, match="not a Word file"):
        check_start("a.doc", b"hello")
