"""Synthetic member-owned notes. These tests neither log in nor contact a provider."""
from copy import deepcopy

import pytest

from galpi.connector_adapter import MAX_BODY, MAX_RESULTS
from galpi.connector_clovanote import (
    NoTranscript, TranscriptTooLarge, identifier, parse_list, parse_note,
)

USER, WORKSPACE, NOTE = "member-07", "tenantA", "note-15"
META = dict(userId=USER, workspaceId=WORKSPACE, noteId=NOTE, title="합성 진행 회의",
            createdTime="2026-03-02T12:34:00+09:00", updatedTime="2026-03-02T12:34:02+09:00",
            audioDuration=3_612_011)
TEXT = "  발언  원문\t\n- 첫째 항목\r\n🔉  "
BLOCK = dict(blockId="block-a", attendeeId="private-speaker-id", attendeeName="발표자 가",
             startOffset=3_600_007, endOffset=3_612_011, text=TEXT)
UNNAMED = dict(blockId="block-b", attendeeId=None, attendeeName=None, startOffset=3_609_010,
               endOffset=3_610_202, text="겹쳐 말한 발언")
DETAIL = dict(META, scripts=[BLOCK, UNNAMED], attendees=[{"attendeeName": "초대만 받은 사람"}],
              summaries=[{"content": "요약 노출 금지"}], password="비밀", url="https://invalid.test")


def preview(data):
    return parse_note(data, USER, WORKSPACE, NOTE)


def test_list_and_search_expose_only_metadata():
    row, = parse_list({"notes": [DETAIL], "responseMetaData": {"nextCursor": "secret"}}, USER, WORKSPACE)
    assert set(row) == {"title", "body", "version", "updated", "locator"}
    assert row["title"] == META["title"] and row["locator"] == NOTE
    assert row["body"] == "노트 생성 2026-03-02 12:34:00+09:00 · 녹음 길이 01:00:12.011"
    assert row == parse_list({"notes": [META]}, USER, WORKSPACE)[0]
    assert parse_list({"notes": []}, USER, WORKSPACE) == []


def test_preview_preserves_exact_transcript_without_unselected_content():
    original = deepcopy(DETAIL)
    row = preview(DETAIL)
    assert DETAIL == original
    assert set(row) == {"title", "body", "version", "updated", "locator"}
    assert row["body"] == (f"[01:00:00.007–01:00:12.011] 발표자 가  {TEXT}\n"
                           "[01:00:09.010–01:00:10.202] 화자 미상  겹쳐 말한 발언")
    assert row == preview(dict(DETAIL, attendees=[], summaries=[]))
    for change in ({"text": TEXT+" "}, {"attendeeName": "새 발표자"}, {"endOffset": 3_612_010},
                   {"attendeeId": "reassigned"}, {"blockId": "new-block"}):
        revised = preview(dict(DETAIL, scripts=[dict(BLOCK, **change), UNNAMED]))
        assert row["version"] != revised["version"]
    assert row["version"] != preview(dict(DETAIL, updatedTime="2026-03-02T12:34:02.001+09:00"))["version"]


@pytest.mark.parametrize("value", ["", ".", "..", ".secret", "../x", "a/b", "x%2Fy", "a?b", "a#b",
                                   "x\x00", "a\nb", "foo:bar", None, 1, True, "x"*257])
def test_opaque_identifier_is_one_component(value):
    with pytest.raises(ValueError, match="remote_format"):
        identifier(value)


@pytest.mark.parametrize("change", [
    {"workspaceId": "tenantB"}, {"userId": "other"}, {"noteId": "../notes"},
    {"createdTime": "2026-03-02"}, {"updatedTime": "2026-03-02T12:34:09"},
    {"updatedTime": "2026-03-02T12:33:59+09:00"}, {"createdTime": "2026-13-02T12:34:00Z"},
    {"audioDuration": -1}, {"audioDuration": True}, {"title": "가\n나"},
])
def test_reject_entire_mixed_page_and_detail(change):
    with pytest.raises(ValueError, match="remote_format"):
        parse_list({"notes": [dict(META, noteId="other"), dict(META, **change)]}, USER, WORKSPACE)
    with pytest.raises(ValueError, match="remote_format"):
        preview(dict(DETAIL, **change))


def test_reject_wrong_note_or_duplicate_or_oversized_page():
    with pytest.raises(ValueError):
        preview(dict(DETAIL, noteId="another-note"))
    page = [dict(META, noteId=str(i)) for i in range(MAX_RESULTS + 1)]
    assert len(parse_list({"notes": page[:-1]}, USER, WORKSPACE)) == MAX_RESULTS
    for data in (None, {}, {"notes": [META, META]}, {"notes": page}, {"notes": {}}):
        with pytest.raises(ValueError):
            parse_list(data, USER, WORKSPACE)


@pytest.mark.parametrize("bad", [
    {"blockId": "block-b"}, {"startOffset": 3.4}, {"startOffset": False}, {"endOffset": -1},
    {"endOffset": 3_600_006}, {"endOffset": 3_612_012}, {"attendeeName": "가\n나"},
    {"attendeeId": 45}, {"text": None}, {"text": " "}, {"text": "x\0"}, {"text": "x\ud800"},
])
def test_no_partial_transcript_on_bad_block(bad):
    with pytest.raises(ValueError, match="remote_format"):
        preview(dict(DETAIL, scripts=[UNNAMED, dict(BLOCK, **bad)]))


def test_no_substitution_for_missing_or_empty_scripts():
    for data in (META, dict(DETAIL, scripts={}), dict(DETAIL, scripts=[None])):
        with pytest.raises(ValueError, match="remote_format"):
            preview(data)
    with pytest.raises(NoTranscript):
        preview(dict(DETAIL, scripts=[]))


def test_length_limit_includes_headers_and_newlines_never_truncates():
    extra = "가" * (MAX_BODY - len(preview(DETAIL)["body"]))
    data = dict(DETAIL, scripts=[BLOCK, dict(UNNAMED, text=UNNAMED["text"] + extra)])
    assert len(preview(data)["body"]) == MAX_BODY
    data["scripts"][1]["text"] += "가"
    with pytest.raises(TranscriptTooLarge):
        preview(data)
