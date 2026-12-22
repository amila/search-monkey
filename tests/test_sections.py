from search_monkey.sections import split_sections


def test_short_text_is_one_part():
    assert split_sections("# Title\n\ntext") == ["# Title\n\ntext"]
    assert split_sections("  \n\n ") == []


def test_parts_stay_within_the_size_and_lose_nothing():
    text = "\n\n".join(f"paragraph {n} " + "word " * 20 for n in range(30))
    parts = split_sections(text, size=500)
    assert len(parts) > 1
    assert all(len(part) <= 500 for part in parts)
    assert " ".join(" ".join(parts).split()) == " ".join(text.split())


def test_a_heading_starts_a_new_part_once_the_current_one_is_half_full():
    parts = split_sections("a" * 60 + "\n\n# Next\n\nbody", size=100)
    assert parts == ["a" * 60, "# Next\n\nbody"]


def test_a_long_table_repeats_its_header():
    table = "\n".join(["| year | revenue |", "|---|---|", *(f"| {n} | 10 |" for n in range(40))])
    parts = split_sections(table, size=120)
    assert len(parts) > 1
    assert all(part.startswith("| year | revenue |\n|---|---|\n") for part in parts)
    assert sum(part.count("| 10 |") for part in parts) == 40


def test_a_line_longer_than_a_part_is_cut():
    assert split_sections("x" * 250, size=100) == ["x" * 100, "x" * 100, "x" * 50]
