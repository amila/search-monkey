import pytest
from conftest import make_pdf

from search_monkey.extract import extract


def test_pages_keep_their_pdf_positions(tmp_path):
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


def test_text_is_not_escaped(tmp_path):
    pdf = tmp_path / "symbols.pdf"
    pdf.write_bytes(make_pdf([["Spending on R&D under code NET_SALES rose <5% this year."]]))

    assert "R&D under code NET_SALES rose <5%" in extract(pdf)[0]


def test_corrupt_pdf_raises(tmp_path):
    pdf = tmp_path / "bad.pdf"
    pdf.write_bytes(b"this is not a pdf")

    with pytest.raises(Exception):
        extract(pdf)


def test_line_ends_and_broken_words(tmp_path):
    pdf = tmp_path / "lines.pdf"
    pdf.write_bytes(make_pdf([["Total assets 19,845", "Goodwill 9,764"]]))

    assert extract(pdf) == ["Total assets 19,845\nGoodwill 9,764"]


def test_other_formats_are_refused(tmp_path):
    with pytest.raises(ValueError, match=".docx files are not supported"):
        extract(tmp_path / "a.docx")


def _table(tmp_path, lines):
    pdf = tmp_path / "table.pdf"
    pdf.write_bytes(make_pdf([lines]))
    return extract(pdf)[0].split("\n")


def test_a_figure_stays_under_its_heading_when_a_cell_is_empty(tmp_path):
    head, full, gap = _table(
        tmp_path,
        [
            [(72, "Station"), (250, "2022"), (350, "2021"), (450, "2020")],
            [(72, "North"), (250, "4.44"), (350, "2.21"), (450, "5.14")],
            [(72, "South"), (450, "4.46")],
        ],
    )

    assert head.split() == ["Station", "2022", "2021", "2020"]
    assert head.index("2020") == full.index("5.14") == gap.index("4.46")
    assert head.index("2021") == full.index("2.21")


def test_a_heading_stands_above_the_columns_it_covers(tmp_path):
    top, years, _ = _table(
        tmp_path,
        [
            [(230, "Depreciation"), (430, "Spending")],
            [(72, "Millions"), (200, "2022"), (300, "2021"), (400, "2022"), (500, "2021")],
            [(72, "Total"), (200, "1,831"), (300, "1,915"), (400, "1,749"), (500, "1,603")],
        ],
    )

    second_group = years.index("2022", years.index("2021"))
    assert top.index("Depreciation") < second_group
    assert second_group <= top.index("Spending") < years.rindex("2021")


def test_a_currency_sign_joins_its_own_figure(tmp_path):
    row = _table(tmp_path, [[(72, "Total"), (200, "$"), (260, "19,845"), (300, "$"), (360, "17,012")]])[0]

    assert "$ 19,845  $ 17,012" in row


def test_wide_gaps_are_cut(tmp_path):
    lines = _table(tmp_path, [[(72, "Assets"), (500, "19")], [(72, "Goodwill"), (500, "97")]])

    assert lines == ["Assets    19", "Goodwill  97"]


def test_ordinary_text_is_not_spaced(tmp_path):
    lines = ["The travel allowance is paid monthly, in arrears.", "Claims are lodged by 31 March."]

    assert _table(tmp_path, lines) == lines


def test_cells_stored_out_of_order_are_put_left_to_right(tmp_path):
    row = _table(tmp_path, [[(72, "Worldwide"), (200, "7.5"), (400, "1.4"), (300, "8.9")]])[0]

    assert row.split() == ["Worldwide", "7.5", "8.9", "1.4"]


def test_headings_stacked_over_many_lines_stay_above_their_column(tmp_path):
    lines = _table(
        tmp_path,
        [
            *[[(400, word)] for word in ("Changes", "in", "the", "fair", "value")],
            [(72, "Interest"), (250, "4,467"), (400, "79")],
        ],
    )

    assert abs(lines[0].index("Changes") - lines[-1].index("79")) <= 3
