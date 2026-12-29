"""The naming audit gives every name exactly one style, and the style by which the name was built.

The names are generated from words, so the test holds the definition of each style and not a list of cases.
"""

from __future__ import annotations

import itertools
import logging

import pytest

from cja_auto_sdr.org.analyzer import OrgComponentAnalyzer
from cja_auto_sdr.org.models import ComponentInfo, OrgReportConfig
from tests.cja_mock import make_cja_mock

WORDS = ("page", "view", "orders", "a", "url2")
PHRASES = [words for count in (1, 2, 3) for words in itertools.permutations(WORDS, count)]

STYLES = {
    "snake_case": lambda words: "_".join(words) if len(words) > 1 else None,
    "camelCase": lambda words: words[0] + "".join(word.title() for word in words[1:]) if len(words) > 1 else None,
    # One capitalized word, e.g. the standard name "Sessions", is PascalCase too.
    "PascalCase": lambda words: "".join(word.title() for word in words) if len("".join(words)) > 1 else None,
    # All capitals is an abbreviation (URL, AM/PM) or a constant, and none of the three styles.
    "other": lambda words: "/".join(words).upper(),
}


@pytest.mark.parametrize("style", STYLES)
def test_a_name_gets_the_style_by_which_it_was_built(style):
    analyzer = OrgComponentAnalyzer(make_cja_mock(), OrgReportConfig(quiet=True), logging.getLogger("naming"))
    names = [name for words in PHRASES if (name := STYLES[style](words)) is not None]
    wrong = []
    for name in names:
        index = {name: ComponentInfo(component_id=name, component_type="metric", name=name)}
        counts = analyzer._audit_naming_conventions(index)["case_styles"]
        if counts != {**dict.fromkeys(counts, 0), style: 1}:
            wrong.append(f"{name} is {style}, the audit says {counts}")
    assert len(names) > 50
    assert not wrong, "\n".join(wrong[:10])
