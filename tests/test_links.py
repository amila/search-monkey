"""Which web addresses an answer may have."""

import pytest

from search_monkey.links import LEFT_OUT, clean

PAGE = "Apply at https://portal.example/leave?form=23 or write to mailto:hr@x.example. See https://x.example/a_(b)\nand www.x.example/very-\nlong."


@pytest.mark.parametrize("text, shown", [
    ("Rate is $45 [Policy, p. 1]. a/b: c & d", None),
    ("Apply at https://portal.example/leave?form=23.", None),
    ("See **https://x.example/a_(b)**, (www.x.example/very-long)", None),
    ("[the portal](https://portal.example/leave?form=23)", "the portal (https://portal.example/leave?form=23)"),
    ("[write](mailto:hr@x.example)", "write (mailto:hr@x.example)"),
    ("![chart](https://other.example/p.png?d=45) Yes", "chart Yes"),
    ("[Policy, p. 1](https://other.example) says", "[Policy, p. 1] says"),
    ('[here](<https://other.example/a> "t")', "here"),
    ("See https://other.example/?d=45, or www.other.example.", f"See {LEFT_OUT}, or {LEFT_OUT}."),
    ("Yes <img src=//other.example/x> or <b>no</b>", "Yes  or <b>no</b>"),
    ("5 < 6 and a > b, x <a", None), ("[x] and [Policy, p. 2] (unverified)", None), ("[x](see above)", "[x](see above)"),
])
def test_addresses(text, shown):
    assert clean(text, lambda: [PAGE]) == (text if shown is None else shown)


@pytest.mark.parametrize("text", [
    "![a][1]\n\n[1]: https://o.example/x", "![a][1]\n\n[1]: https&#58;//o.example/x", "![a][1]\n[1]: //o.example/x", "!![a](https://o.example/x)",
    "[a](https:\\/\\/o.example/x)", "[a[b]](//o.example/x)", "[a](\nhttps&colon;//o.example/x)", "<IMG\nalt='<>' SRC='//o.example/x'>", "HTTPS://o.example/x",
    "[a](//o.example/x)", "![a](<//o.example/x>)", "https://portal.example/leave?form=23&o.example",
])
def test_nothing_gets_around_it(text):
    found = clean(text, lambda: [PAGE])
    assert "o.example" not in found.replace("portal.example", "") and "![" not in found
