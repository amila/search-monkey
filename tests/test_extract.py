"""Runs the real converter. Skip with: pytest -m "not slow"."""

import pytest
from conftest import make_pdf

pytestmark = pytest.mark.slow


@pytest.fixture(scope="module")
def extract():
    from search_monkey.extract import DoclingExtractor

    return DoclingExtractor()


def test_pages_keep_their_pdf_positions(extract, tmp_path):
    pdf = tmp_path / "three.pdf"
    pdf.write_bytes(
        make_pdf(
            [
                ["The travel allowance is paid monthly under section 147(5)."],
                [],
                ["Form T4-A must be lodged before the end of March."],
            ]
        )
    )

    pages = extract(pdf)

    assert len(pages) == 3
    assert "147(5)" in pages[0]
    assert pages[1] == ""
    assert "T4-A" in pages[2]


def test_text_is_not_escaped(extract, tmp_path):
    pdf = tmp_path / "symbols.pdf"
    pdf.write_bytes(make_pdf([["Spending on R&D under code NET_SALES rose <5% this year."]]))

    assert "R&D under code NET_SALES rose <5%" in extract(pdf)[0]


def test_corrupt_pdf_raises(extract, tmp_path):
    pdf = tmp_path / "bad.pdf"
    pdf.write_bytes(b"this is not a pdf")

    with pytest.raises(Exception):
        extract(pdf)
