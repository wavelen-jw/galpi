"""Only synthetic member data and a recording model."""
import json

from tests.galpi.test_account_continuity import say, upload
from tests.galpi.test_accounts import browsers, register
from tests.galpi.test_website import site, _thread, LUNA

TEXT = """[00:00:00.123–00:00:02.345] 김진행  전체 확대는 보류합니다.
[00:00:02.500–00:00:06.789] 이검토  두 부서만  검토해 주세요.
금요일까지 보고합니다.
[00:00:07.000–00:00:08.123] 화자 미상  네, 확인했습니다."""


def test_multiline_speech(browsers, site):
    c = browsers()
    register(c)
    doc = upload(c, LUNA, TEXT)
    model = site.models[0]
    model.replies = ["확인 [S3][S4]"]
    path = _thread(c)
    turn = say(c, path, "luna", "누가 금요일까지 보고하나요?", files=[doc])
    record, = json.loads(model.inputs[0][0]["content"][0]["text"].split("\n", 1)[1])
    lines = record["passages"]
    assert [x["body"] for x in lines] == TEXT.splitlines()
    assert lines[1]["utterance"] == lines[2]["utterance"] == {"speaker": "이검토", "start_line": 2}
    for i, line in enumerate(lines, 1):
        ref = int(line["ref"][1:])
        source = c.get(LUNA + f"/turns/{turn}/references/{ref}")
        assert source.is_success and line["body"] in source.text and f"line {i}" in source.text


def test_utterance_boundaries():
    from galpi.backend.materials import _speech_lines
    texts = TEXT.splitlines() + ["다음 단락", "일반 문장", "[00:10] 중단", "일반 텍스트"]
    rows = [dict(loc=f"line {i}", body=v) for i, v in zip([1, 2, 3, 4, 6, 7, 8, 9], texts)]
    _speech_lines(rows)
    assert rows[3]["utterance"]["speaker"] == "화자 미상"
    assert all("utterance" not in r for r in rows[4:])
    ordinary = [dict(loc="line 1", body="[2026-12-29] 공지  내용"), dict(loc="line 2", body="보고")]
    _speech_lines(ordinary)
    assert all("utterance" not in r for r in ordinary)
