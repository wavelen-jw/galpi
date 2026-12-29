"""Imports use isolated members, synthetic memories and recording providers."""
from tests.galpi.test_account_continuity import say
from tests.galpi.test_accounts import SECOND, browsers, register
from tests.galpi.test_website import LUNA, SOLAR, _thread, site


def test_import_is_account_bound_and_only_requests_become_defaults(browsers, site):
    user, other = browsers(), browsers()
    items = [
        {"section": 1, "body": "별칭은 가람입니다."},
        {"section": 2, "body": "들꽃 사진을 찍습니다."},
        {"section": 3, "body": "동료는 가상 인물 누리입니다."},
        {"section": 4, "body": "가람 책방 개관 준비 중입니다."},
        {"section": 5, "body": "결론은 두 문장으로 정리해 주세요."},
    ]
    payload = {"source": "ChatGPT", "items": items}
    assert user.post(LUNA + "/memories/import", json=payload).status_code == 401
    register(user)
    register(other, SECOND)
    result = user.post(LUNA + "/memories/import", json=payload)
    assert result.is_success and result.json()["added"] == 5
    assert not any(model.inputs for model in site.models)
    rows = user.get(SOLAR + "/memories").json()
    assert len(rows) == 5
    assert all("ChatGPT" in m["source"] and m["scope"] == "global"
               and m["confirmed"] and m["active"] for m in rows)
    assert {m["body"]: m["kind"] for m in rows} == {
        item["body"]: kind for item, kind in zip(items, ["fact"] * 3 + ["progress", "preference"])
    }
    assert other.get(LUNA + "/memories").json() == []
    assert other.delete(SOLAR + "/memories/" + rows[0]["id"]).status_code == 404


def test_import_cannot_reactivate_or_duplicate_existing_memory(browsers):
    c = browsers()
    register(c)
    disabled = dict(body="ABC 순서", scope="global", confirmed=True, active=False)
    assert c.put(LUNA + "/memories/new", json=disabled).is_success
    original, = c.get(LUNA + "/memories").json()
    payload = {"source": "Gemini", "items": [
        {"section": 1, "body": " abc  순서 "},
        {"section": 2, "body": "도서관 견학"},
        {"section": 5, "body": "도서관  견학"},
    ]}
    for home, expected in [(SOLAR, (1, 2)), (LUNA, (0, 3))]:
        response = c.post(home + "/memories/import", json=payload)
        assert response.is_success
        assert (response.json()["added"], response.json()["skipped"]) == expected
    rows = c.get(LUNA + "/memories").json()
    assert len(rows) == 2 and original in rows
    assert next(m for m in rows if m["active"])["kind"] == "fact"


def test_invalid_import_never_saves_a_partial_batch(browsers):
    c = browsers()
    register(c)
    item = {"section": 1, "body": "가상 독서 모임 회원"}
    payload = {"source": "Claude", "items": [item]}
    invalid_batches = [
        dict(payload, owner="someone-else"), dict(payload, items=[]),
        dict(payload, source="T123456"),
    ]
    for bad in [
        {"body": "  "}, {"section": 6}, {"scope": "global"},
        {"evidence": "검토 화면 전용 인용문"}, {"kind": "preference"},
    ]:
        invalid_batches.append(dict(payload, items=[item, dict(item, **bad)]))
    for invalid in invalid_batches:
        assert c.post(LUNA + "/memories/import", json=invalid).status_code == 422
    assert c.get(LUNA + "/memories").json() == []


def test_import_respects_personalization_and_normal_edit_delete(browsers, site):
    c = browsers()
    register(c)
    assert c.put(SOLAR + "/personalize", json={"enabled": False}).is_success
    value = "문서 끝에 가상표식-72를 붙입니다."
    request = {"source": "Grok", "items": [{"section": 5, "body": value}]}
    assert c.post(LUNA + "/memories/import", json=request).is_success
    assert not c.get(SOLAR + "/me").json()["personalize"]
    m, = c.get(SOLAR + "/memories").json()
    say(c, _thread(c, SOLAR), "solar", "회의 일정을 정리해 주세요.")
    assert value not in str(site.models[1].inputs[-1])
    assert c.put(LUNA + "/personalize", json={"enabled": True}).is_success
    say(c, _thread(c, LUNA), "luna", "회의 안내문을 적어 주세요.")
    assert value in str(site.models[0].inputs[-1])
    updated = dict(body="제목은 짧게 씁니다.", scope="global", kind="preference", confirmed=True)
    assert c.put(LUNA + "/memories/" + m["id"], json=updated).is_success
    revised, = c.get(SOLAR + "/memories").json()
    assert revised["body"] == updated["body"] and revised["id"] != m["id"]
    assert c.delete(SOLAR + "/memories/" + revised["id"]).is_success
    assert c.get(LUNA + "/memories").json() == []
