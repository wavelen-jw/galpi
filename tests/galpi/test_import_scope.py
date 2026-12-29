"""Imported memories use the member's own workspaces and the real context builder."""
from tests.galpi.test_account_continuity import say
from tests.galpi.test_accounts import SECOND, browsers, register
from tests.galpi.test_application import action, result
from tests.galpi.test_website import LUNA, SOLAR, _thread, site


def _space(client, title):
    response = client.post(LUNA + "/workspaces", json={"title": title})
    assert response.is_success
    return response.json()["name"]


def _import(client, *items):
    return client.post(LUNA + "/memories/import", json={"source": "Gemini", "items": items})


def _edit(client, record, **changes):
    data = {k: record[k] for k in ("scope", "body", "kind")}
    return client.put(SOLAR + "/memories/" + record["id"], json={
        **data, "active": bool(record["active"]), "confirmed": True, **changes,
    })


def test_workspace_validation_is_atomic_and_account_bound(browsers, site):
    user, other = browsers(), browsers()
    register(user)
    register(other, SECOND)
    mine = _space(user, "가상 교육")
    theirs = _space(other, "가상 기획")
    first = dict(section=5, body="결론을 먼저 표시", workspace=mine)
    for option, code in [
        ({"workspace": theirs}, 404),
        ({"workspace": "global"}, 422),
        ({"usage": "always"}, 422),
    ]:
        response = _import(user, first, dict(section=1, body="가상 정보", **option))
        assert response.status_code == code
        assert user.get(SOLAR + "/memories").json() == []
    assert _import(user, first).is_success
    record, = user.get(SOLAR + "/memories").json()
    assert _edit(user, record, scope=theirs).status_code == 404
    assert user.get(SOLAR + "/memories").json() == [record]
    assert other.get(LUNA + "/memories").json() == []
    assert not any(model.inputs for model in site.models)


def test_duplicates_use_normalized_text_and_scope_even_when_disabled(browsers):
    c = browsers()
    register(c)
    name = _space(c, "번역 업무")
    item = dict(section=2, body="Café 안내")
    same = dict(section=5, body="CAFE\u0301    안내")
    items = [item, dict(same, workspace=""), dict(same, workspace=name), dict(item, workspace=name)]
    response = _import(c, *items)
    assert response.is_success
    assert response.json()["added"] == 2 and response.json()["skipped"] == 2
    rows = {m["scope"]: m for m in c.get(SOLAR + "/memories").json()}
    assert rows["global"]["imported"] == dict(source="Gemini", section=2, usage="related", edited=False)
    assert rows[name]["imported"] == dict(source="Gemini", section=5, usage="default", edited=False)
    assert _edit(c, rows[name], active=False).is_success
    assert _edit(c, rows["global"], scope=name).status_code == 409
    assert _import(c, *items).json()["skipped"] == 4
    records = c.get(LUNA + "/memories").json()
    assert len(records) == 2 and rows["global"] in records
    assert not next(m for m in records if m["scope"] == name)["active"]


def test_import_origin_survives_workspace_and_usage_changes(browsers, site):
    c = browsers()
    register(c)
    name = _space(c, "홍보")
    text = "보도 시점을 첫 줄에 표기합니다."
    assert _import(c, dict(section=5, body=text, usage="related")).is_success
    prior, = c.get(LUNA + "/memories").json()
    assert prior["imported"]["usage"] == "related"
    assert _edit(c, prior, scope=name, kind="preference").is_success
    scoped, = c.get(LUNA + "/memories").json()
    assert scoped["id"] != prior["id"] and scoped["scope"] == name
    assert scoped["imported"] == dict(source="Gemini", section=5, usage="default", edited=False)
    revised = "발표 시점을 마지막에 표기합니다."
    assert _edit(c, scoped, body=revised).is_success
    current, = c.get(LUNA + "/memories").json()
    assert current["imported"] == dict(scoped["imported"], edited=True)
    say(c, _thread(c), "luna", "안내문 초안 작성", workspace=name)
    assert revised in str(site.models[0].inputs[-1]) and text not in str(site.models[0].inputs[-1])
    say(c, _thread(c), "luna", "안내문 초안 작성")
    assert revised not in str(site.models[0].inputs[-1])


def test_recall_matches_topic_and_workspace_key_after_rename(browsers, site):
    c = browsers()
    register(c)
    name = _space(c, "과학 교실")
    style = "요점은 마름모 기호로 표시"
    local = "미리내 천문대 견학 준비 중"
    common = "별자리 관측을 즐기는 가상 사용자"
    request = "천체망원경 설명에는 사양을 표로 작성해 주세요"
    assert _import(c, dict(section=2, body=style, workspace=name, usage="default"),
                   dict(section=4, body=local, workspace=name),
                   dict(section=2, body=common),
                   dict(section=5, body=request, usage="related")).is_success
    renamed = c.put(LUNA + "/workspaces", json={"workspace": name, "title": "과학 행사"})
    assert renamed.json()["name"] == name
    other = _space(c, "과학 교실")
    assert other != name
    luna, solar = site.models
    say(c, _thread(c), "luna", "도자기 공방 홍보문을 작성해 주세요", workspace=name)
    unrelated = str(luna.inputs[-1])
    assert style in unrelated
    assert all(value not in unrelated for value in (local, common, request))
    question = "미리내 별자리 천체망원경을 점검하려면?"
    say(c, _thread(c, SOLAR), "solar", question, workspace=name)
    assert all(value in str(solar.inputs[-1]) for value in (style, local, common, request))
    luna.replies = [action("search_in", "lookup", collection="memory", source=None, query="미리내"), "끝"]
    say(c, _thread(c), "luna", question, workspace=other)
    different = str(luna.inputs[-1])
    assert common in different and request in different
    assert local not in different and style not in different
    assert local not in str(result(luna, "lookup"))
