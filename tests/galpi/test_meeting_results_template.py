"""Meeting records use the ordinary skill editor and editable template regions."""
from io import BytesIO
import json
from pathlib import Path
from runpy import run_path
from zipfile import ZipFile

import lxml.etree as ET
import pytest

from galpi.onedit.template_fill import render


EXAMPLE = Path(__file__).parents[2] / "examples" / "meeting-results"


def test_meeting_form_has_only_reusable_content():
    builder = run_path(str(EXAMPLE / "build_template.py"))
    skill = json.loads((EXAMPLE / "skill.json").read_text(encoding="utf-8"))
    data = builder["build"]()
    assert data == builder["build"]()
    layout = builder["mapping"](data)
    assert list(layout["slots"].values()) == ["제목", "회의 개요", "논의 결과", "후속 조치"]
    for name in list(layout["slots"].values())[1:]:
        assert "### " + name in skill["prompt"]
    with ZipFile(BytesIO(data)) as doc:
        assert "Preview/PrvImage.png" not in doc.namelist()
        assert not doc.read("Preview/PrvText.txt")
        section = ET.fromstring(doc.read("Contents/section0.xml"))
    assert [v for v in section.itertext() if v.strip()] == [
        "{{제목}}", "1. 회의 개요", "{{회의 개요}}", "2. 논의 결과", "{{논의 결과}}",
        "3. 후속 조치", "{{후속 조치}}",
    ]


@pytest.mark.parametrize("count", [0, 1, 4, 17])
def test_variable_minutes_and_follow_up_table(count):
    builder = run_path(str(EXAMPLE / "build_template.py"))
    data = builder["build"]()
    layout = builder["mapping"](data)
    answer = (
        "## 시설 운영협의 결과\n\n### 회의 개요\n- 3월 4일 14:00, 회의실\n\n"
        "### 논의 결과\n○ **(대상)** 체육관만 개방 [S1]\n"
        "○ (보류) 강당은 보수 후 재논의\n\n### 후속 조치\n"
    )
    rows = [["조치사항", "담당", "기한"]] + [[f"{i}층 점검", "관리팀", "미정"] for i in range(1, count+1)]
    if count:
        answer += "|조치사항|담당|기한|\n|---|---|---|\n" + "\n".join(
            "|" + "|".join(row) + "|" for row in rows[1:]
        )
    else:
        answer += "별도 후속 조치 없음"
    doc, receipt = render(data, answer, slots=layout["slots"], properties=layout["properties"])
    assert not receipt["pending"]
    with ZipFile(BytesIO(doc)) as package:
        section = ET.fromstring(package.read("Contents/section0.xml"))
    text = "".join(section.itertext())
    assert "3월 4일 14:00" in text and "○ (대상) 체육관만 개방" in text and "강당은 보수 후 재논의" in text
    assert all(mark not in text for mark in ("{{", "##", "**", "[S1]", "|"))
    if not count:
        assert section.find(".//{*}tbl") is None and text.endswith("별도 후속 조치 없음")
        return
    table, = section.iter("{*}tbl")
    assert table.get("repeatHeader") == "1"
    assert [["".join(c.itertext()) for c in r.findall("{*}tc")] for r in table.findall("{*}tr")] == rows
