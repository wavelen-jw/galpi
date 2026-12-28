"""Synthetic cases shared with chat rendering. No model or stored turns."""
import json
from pathlib import Path

import pytest

from galpi.core.context import _cited_numbers


fixture = json.loads(Path(__file__).with_name("citation_cases.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("text,expected", fixture["cases"])
def test_cited_prose(text, expected):
    assert _cited_numbers(text, fixture["refs"]) == set(expected)


def test_descriptions_need_real_refs():
    assert _cited_numbers("[초안, S6] [S2]", 6) == {2}
    assert _cited_numbers("[초안, S1] [S2]", [None, {}]) == set()
