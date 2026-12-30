import pytest
from defusedxml.common import DTDForbidden

from scripts.galpi_weekly_model import WeeklyTrialModel
from scripts.galpi_weekly_ui import rendered_text


def test_weekly_trial_requires_isolated_host(tmp_path, monkeypatch):
    assert not WeeklyTrialModel(tmp_path, live=False).live
    monkeypatch.setenv("PGHOSTADDR", "127.0.0.1")
    with pytest.raises(RuntimeError, match="isolated_postgres"):
        WeeklyTrialModel(tmp_path, live=False)


def test_weekly_rendered_text():
    pages = ['<svg xmlns="http://www.w3.org/2000/svg"><text>갈피</text></svg>',
             '<svg><text> 주간</text><text>보고</text></svg>']
    assert rendered_text(pages) == "갈피 주간보고"
    with pytest.raises(DTDForbidden):
        rendered_text(['<!DOCTYPE svg><svg/>'])
