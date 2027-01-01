"""Live operations routes, isolated member database, no model or remote requests."""
from html import unescape
import os
from pathlib import Path
import re

import pytest

from galpi.instruction_settings import URL, load
from galpi.writing import directory, stages, starters
from tests.galpi.test_tool_market import act, browsers, four, market, pin, publications, site
from tests.galpi.test_website import HOST, _thread, LUNA
from tests.galpi.test_gemma import editor, action, DRAFT, FINAL, send
from tests.galpi.test_writing import compose


def fields(html):
    values = {k: unescape(v) for k, v in re.findall(r'<textarea [^>]*name="([^"]+)"[^>]*>(.*?)</textarea>', html, re.S)}
    values["delivery"] = re.search('<option value="(single|two)" selected', html)[1]
    return dict(values, revision=re.search('name="revision" value="([^"]*)"', html)[1], step="draft")


def test_publication_admin_roundtrip(four):
    a, b, _, admin = four
    admin.web.ops.enabled = True
    store = admin.web.work.state.store
    before = load(store)
    assert admin.get(URL + "?skill=unrelated").status_code == 404
    assert admin.get(URL + "?skill=policy-report&skill=press-release").status_code == 400
    for item in directory.entries():
        url = URL + "?skill=" + item["key"]
        card = publications(a)[item["title"]]
        key = card["id"]
        old = act(a, "get", key=key).json()
        copy = act(a, "copy", **pin(old)).json()
        market(b, "skillRegistration", card, enabled=False)
        assert a.get(url).status_code == 403
        page = admin.get(url)
        assert page.status_code == 200 and 'data-locked="0"' in page.text
        data = fields(page.text)
        assert data["revision"] and data["purpose"] == card["description"]
        assert (data["delivery"] == "single") == item["singlePass"]
        assert a.post(url, data=data).status_code == 403
        assert admin.post(url, data=dict(data, delivery="other")).status_code == 400
        assert admin.post(url, data=data, headers={"Origin": "https://other.invalid"}).status_code == 403
        assert admin.post(url, data=dict(data, content="")).status_code == 400
        assert admin.post(url, data=dict(data, shape="z"*4000)).status_code == 400
        assert admin.post(url, data=dict(data, content="작업\n## 출력 서식\n형식")).status_code == 400
        updated = dict(data, shape=data["shape"]+"\n</textarea><script>추가</script>", purpose="새 선택 용도")
        result = admin.post(url + "&item=shape", data=updated)
        assert result.is_success and "저장했습니다" in result.text and "&lt;script&gt;" in result.text
        assert result.url.params["skill"] == item["key"]
        assert admin.post(url, data=data).status_code == 409
        live = act(a, "get", key=key).json()
        assert live["prompt"] == old["prompt"]+"\n</textarea><script>추가</script>"
        assert live["description"] == updated["purpose"]
        assert act(a, "get", key=copy["key"]).json()["prompt"] == old["prompt"]
        assert not publications(b)[item["title"]]["installed"]
        assert publications(a)[item["title"]]["automatic"]
        assert starters.selection(store)[1][key] == live["sha256"]
        assert stages.from_prompt(live["prompt"], item["style"]).single_pass == item["singlePass"]
        reset = dict(fields(result.text), reset_shape="1", reset_purpose="1")
        assert admin.post(url, data=reset).is_success
        assert act(a, "get", key=key).json()["sha256"] == old["sha256"]
        assert admin.post(url, data=data).status_code == 409  # Even after reset.
        market(admin, "stop", publications(admin)[item["title"]], ops=True)
        assert 'data-locked="1"' in admin.get(url).text
        assert admin.post(url, data=reset).status_code == 409
    assert load(store) == before
    with store.db() as db:
        assert db.execute("SELECT count(*) FROM galpi_market_events WHERE action='공개 지침 수정' AND actor=?",
                          (admin.headers["X-Galpi-Workspace"],)).fetchone()[0] == 6


@pytest.mark.skipif(not os.getenv("OPS_UI_EVIDENCE"), reason="opt-in Chromium admin test")
def test_editor_gui(four):
    from playwright.sync_api import sync_playwright, expect
    client = four[-1]
    client.web.ops.enabled = True
    client.web.work.state.store.document_editor = editor([])
    evidence = Path(os.environ["OPS_UI_EVIDENCE"])
    evidence.mkdir(parents=True, exist_ok=True)
    issues = []

    def serve(route):
        req = route.request
        if not req.url.startswith(HOST + URL):
            route.abort()
            return
        response = client.request(req.method, req.url, content=req.post_data_buffer, follow_redirects=False,
                                  headers={k: v for k, v in req.headers.items() if k in ("content-type", "origin")})
        headers = {k: v for k, v in response.headers.items() if k not in ("content-length", "content-encoding")}
        route.fulfill(status=response.status_code, headers=headers, body=response.content)

    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=os.getenv("OPS_CHROME"), headless=True, args=["--disable-dev-shm-usage"])
        page = browser.new_page(viewport={"width": 1440, "height": 1040}, locale="ko-KR")
        page.route("**/*", serve)
        page.on("pageerror", lambda error: issues.append(str(error)))
        page.set_default_timeout(4000)
        page.goto(HOST + URL)
        expect(page.locator("#base")).to_be_visible()
        assert not issues
        expect(page.locator("article:visible")).to_have_count(1)
        page.screenshot(path=evidence/"general.png", full_page=False)
        page.locator("#paths").click()
        expect(page.locator(".paths a").filter(has_text="보고서")).to_contain_text("Gemma 4")
        page.screenshot(path=evidence/"routes.png")
        page.keyboard.press("Escape")
        page.locator(".search input").fill("메모 일괄")
        page.locator(".search input").press("Enter")
        expect(page.locator("#memo")).to_be_visible()
        page.get_by_role("link", name="보고서", exact=True).click()
        expect(page.locator("#content")).to_be_editable()
        page.locator('[data-mode=direct]').click()
        page.screenshot(path=evidence/"direct.png")
        expect(page.locator('[data-node=first]')).to_be_hidden()
        page.locator('[data-mode=auto]').click()
        page.locator('[data-node=layout]').click()
        page.locator('[data-key=shape]').click()
        expect(page.locator("#shape")).to_be_visible()
        page.screenshot(path=evidence/"report.png", full_page=False)
        page.locator("#review").click()
        expect(page.locator("#overview")).to_be_visible()
        page.screenshot(path=evidence/"overview.png")
        page.keyboard.press("Escape")
        page.locator("article:visible .compare").click()
        page.locator("article:visible .expand").click()
        expect(page.locator("dialog[open] pre")).to_be_visible()
        page.keyboard.press("Escape")
        original = page.locator("#shape").input_value()
        page.locator('[data-key=purpose]').click()
        page.locator("#purpose").fill("주요 정책 현황과 추진방안을 보고서로 정리할 때 사용합니다.")
        page.locator(".actions button").click()
        page.screenshot(path=evidence/"save.png")
        page.locator("#commit").click()
        expect(page.locator(".notice")).to_be_visible()
        expect(page.locator("#purpose")).to_have_value("주요 정책 현황과 추진방안을 보고서로 정리할 때 사용합니다.")
        assert page.locator("#shape").input_value() == original
        page.locator("article:visible .restore-default").click()
        page.locator("[value=restore]").click()
        page.locator(".actions button").click()
        page.locator("#commit").click()
        expect(page.locator("article:visible .badge")).to_have_text("기본값")
        page.get_by_role("link", name="보도자료", exact=True).click()
        expect(page.locator("[data-node=layout]")).to_be_hidden()
        page.locator("[name=delivery]").select_option("two")
        expect(page.locator("[data-node=layout]")).to_be_visible()
        page.locator(".actions button").click()
        expect(page.locator("#publish")).to_contain_text("Gemma 4")
        page.locator("#commit").click()
        expect(page.locator("[name=delivery]")).to_have_value("two")
        page.locator("#paths").click()
        expect(page.locator(".paths a").filter(has_text="보도자료")).to_contain_text("Gemma 4")
        page.keyboard.press("Escape")
        page.locator("[name=delivery]").select_option("single")
        page.locator(".actions button").click()
        page.locator("#commit").click()
        expect(page.locator("[data-node=layout]")).to_be_hidden()
        page.locator('[data-key=shape]').click()
        page.screenshot(path=evidence/"press.png", full_page=False)
        page.get_by_role("link", name="말씀자료", exact=True).click()
        page.screenshot(path=evidence/"speech.png")
        page.set_viewport_size({"width": 390, "height": 844})
        for tab in ["말씀자료", "공통·도구", "보고서"]:
            page.get_by_role("link", name=tab, exact=True).click()
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.locator("#toggle").click()
        page.locator('[data-key=shape]').click()
        expect(page.locator("#shape")).to_be_visible()
        page.screenshot(path=evidence/"mobile.png")
        assert not issues
        browser.close()


def test_changed_structure_direct_and_auto(four, site):
    user, _, _, admin = four
    admin.web.ops.enabled = True
    posts = []
    store = admin.web.work.state.store
    model = site.models[0]
    for item in directory.entries():
        url = URL + "?skill=" + item["key"]
        data = fields(admin.get(url).text)
        two = item["singlePass"]
        data.update(delivery="two" if two else "single", editing="편집 전용 확인 문구", shape="공개 서식 확인 문구")
        store.document_editor = False
        if two:
            assert admin.post(url, data=data).status_code == 400
        store.document_editor = editor(posts)
        response = admin.post(url, data=data)
        assert response.is_success and fields(response.text)["delivery"] == data["delivery"]
        key = publications(user)[item["title"]]["id"]
        skill = act(user, "get", key=key).json()
        for auto in (False, True):
            before = len(posts)
            model.replies = ([action("writing_method", "pick", method=key)] if auto else []) + [DRAFT]
            path = _thread(user, LUNA)
            opts = dict(writing_mode="auto") if auto else dict(onedit=compose(**pin(skill)))
            question = "도서관 운영 개선 " + item["title"] + " 작성해 줘."
            send(user, path, question, model="luna", auto_tools=True, **opts)
            t = user.get(path).json()["turns"][-1]
            assert t["answer"] == (FINAL if two else DRAFT)
            assert len(posts) - before == int(two)
            assert ("공개 서식 확인 문구" in str(model.inputs[-1])) == (not two)
            if two:
                assert t["initialDraft"] == DRAFT
                assert "편집 전용 확인 문구" in str(posts[-1]) and "공개 서식 확인 문구" in str(posts[-1])
                assert "tools" not in posts[-1]
                assert [m["role"] for m in posts[-1]["messages"]] == ["system", "user", "assistant", "user"]
                assert [m["content"] for m in posts[-1]["messages"][1:3]] == [question, DRAFT]
                model.replies = ["수정 완료"]
                send(user, path, "첫 문단만 수정해 줘", model="luna", auto_tools=True, onedit=compose(**pin(skill)))
                assert len(posts) == before + 1
