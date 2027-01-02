"""A comparison is scoped to two market grants, not a private storage diff."""
from galpi import market_diff
from tests.galpi.test_accounts import browsers
from tests.galpi.test_personal_skills import act, pin, upload
from tests.galpi.test_plugin_versions import publish as release
from tests.galpi.test_plugins import upload as app_upload
from tests.galpi.test_tool_market import SKILL, find, four, market, publish
from tests.galpi.test_website import site


def test_changed_plugin_static_code_is_compared_only_on_review(four):
    a, b, _, admin = four
    app = app_upload(a, "create", body=b"<html>V1 public</html>", permissions=["chat.read"]).json()
    key = app["id"]
    publish(a, find(a, key), example="이전 사용 예")
    market(admin, "approval", approval=True, ops=True)
    second = release(a, app, confirm="true").json()
    publish(a, find(a, key))
    assert release(a, second, name="PRIVATE_UPDATE", confirm="true").is_success
    request = find(admin, key, ops=True)
    assert request["live"]["permissions"] == ["chat.read"]
    assert request["permissions"] == ["ai", "storage"]
    assert "V1 public" not in str(market(admin, ops=True)) and "PRIVATE_UPDATE" not in str(request)
    market(b, "inspect", request, ops=True, status=403)
    inspected = market(admin, "inspect", request, ops=True)
    assert any(f["before"] == "이전 사용 예" for f in inspected["comparison"]["fields"])
    file, = inspected["comparison"]["files"]
    assert "PRIVATE_UPDATE" not in str(inspected)
    assert file["name"] == "index.html" and file["action"] == "변경" and file["index"] == 0
    assert "V1 public" in file["before"] and "<p>v2</p>" in file["after"]
    current = next(e for e in market(admin, ops=True)["editions"] if e["version"] == "1")
    market(admin, "block", current, reason="검토 중", ops=True)
    updated = find(admin, key, ops=True)
    held = market(admin, "inspect", updated, ops=True)
    assert "차단" in held["comparison"]["note"] and "V1 public" not in str(held)


def test_skill_change_pins_public_prompt_and_only_selected_replacements(four):
    a, b, _, admin = four
    intro = "공통 내용입니다.\n" * 1700
    public = upload(a, "budget.txt", intro + "FIRST RELEASE")
    private = upload(a, "hidden.txt", "THIS IS PRIVATE")
    v1 = act(a, "save", **SKILL, attachments=[
        dict(source=private, role="example"), dict(source=public, role="knowledge")]).json()
    key = v1["key"]
    publish(a, find(a, key), assets=[v1["attachments"][1]["id"]])
    market(admin, "approval", approval=True, ops=True)
    new = upload(a, "budget.txt", intro + "SECOND RELEASE")
    v2 = act(a, "save", **pin(v1), title=SKILL["title"], prompt="표에 출처를 표시하세요.",
             outputType="검토 보고서", attachments=[
                 dict(id=v1["attachments"][0]["id"], role="example"), dict(source=new, role="template")]).json()
    publish(a, find(a, key), extraFields=["인사·복무"], assets=[v2["attachments"][1]["id"]])
    assert act(a, "save", **pin(v2), title="PRIVATE TITLE", prompt="PRIVATE DRAFT").is_success
    pending = find(admin, key, ops=True)
    assert find(b, key)["version"] == v1["sha256"]
    result = market(admin, "inspect", pending, ops=True)
    assert result["instructions"] == "표에 출처를 표시하세요."
    for text in ("PRIVATE", "hidden.txt", public, new):
        assert text not in str(result)
    diff = result["comparison"]
    changes = {f["label"]: f for f in diff["fields"]}
    assert changes["지침"]["before"] == SKILL["prompt"] and changes["지침"]["after"] == result["instructions"]
    assert changes["업무 분야"]["after"] == "예산·회계 / 인사·복무"
    assert find(b, key)["fields"] == ["예산·회계"]
    assert changes["출력 형식"]["after"] == "검토 보고서"
    replacement, = diff["files"]
    assert replacement["name"] == "budget.txt" and replacement["action"] == "교체"
    assert "지식 자료" in replacement["oldRole"] and "출력 서식" in replacement["newRole"]
    assert "FIRST RELEASE" in replacement["before"] and "SECOND RELEASE" in replacement["after"]
    assert replacement["offset"] > 0
    page = market(admin, "inspect", pending, ops=True, reviewToken=result["reviewToken"],
                  file=replacement["index"], offset=replacement["offset"])
    assert "SECOND RELEASE" in page["text"] and "FIRST RELEASE" not in page["text"]
    assert "FIRST RELEASE" not in str(market(admin, ops=True))
    market(admin, "approve", pending, ops=True)
    assert find(b, key)["fields"] == ["예산·회계", "인사·복무"]


def test_changes_to_selected_skill_materials_can_reuse_the_same_pin(four):
    a, _, _, admin = four
    skill = act(a, "save", **SKILL, attachments=[
        dict(source=upload(a, name, "문서 " + name), role="knowledge")
        for name in ("one.txt", "two.txt", "private.txt")]).json()
    key = skill["key"]
    publish(a, find(a, key), assets=[skill["attachments"][0]["id"]])
    market(admin, "approval", approval=True, ops=True)
    publish(a, find(a, key), assets=[skill["attachments"][1]["id"]])
    delta = market(admin, "inspect", find(admin, key, ops=True), ops=True)["comparison"]
    assert {f["name"]: f["action"] for f in delta["files"]} == {"one.txt": "삭제", "two.txt": "추가"}
    assert "private.txt" not in str(delta)


def test_code_summary_includes_binary_changes_and_finds_long_file_tail_within_budget():
    result = dict(files=[])
    start = b"const x = 1;\n" * 42000
    old = {"keep.html": b"old", "gone.png": b"binary-one", "end.js": start+b"one", "data.png": b"binary-two"}
    new = {"keep.html": b"old", "new.css": b"body {}", "end.js": start+b"two", "data.png": b"binary-three"}
    market_diff._code(result, old, new)
    assert result["unchanged"] == 1
    files = {f["name"]: f for f in result["files"]}
    assert files["gone.png"]["action"] == "삭제" and "before" not in files["gone.png"]
    assert files["new.css"]["action"] == "추가" and files["new.css"]["index"] == 3
    assert files["data.png"]["action"] == "변경" and "binary" not in str(result)
    assert files["end.js"]["partial"] and files["end.js"]["line"] == 42001
    assert files["end.js"]["before"].endswith("one") and files["end.js"]["after"].endswith("two")
    assert len(str(result)) < 10000
