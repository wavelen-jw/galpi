"""Exercise the marketplace controls with local fixtures in the real admin page."""
from contextlib import contextmanager

from galpi.connector_dashboard import CSP, dashboard
from tests.galpi.test_connector_dashboard import example, screen


def entry(**fields):
    row = dict(kind="connector", id="example", version="3", revision=0,
               name="기관 예산", author="관리자", description="<img src=missing>",
               field="", tags=[], example="", status="private", scope="all", org="",
               materials=[], permissions=["서버 인증"], conditions=["갈피 계정 필요"],
               uses=0, users=0, available=True, recommended=False)
    return dict(row, **fields)


@contextmanager
def market_screen(items, update, reports=None):
    data = example()
    data["items"][0].update(enabled=True, audience="all", revision=3)
    state = dict(items=items, reports=reports or [], fields=["예산·회계", "인사·복무"], orgs=["가상 기관"], approval=False)
    requests = []

    def serve(route):
        request = route.request
        if request.url != "https://admin.test/work/ops/connectors":
            return route.abort()
        if request.method == "GET":
            return route.fulfill(body=dashboard("1"*32, data), content_type="text/html; charset=utf-8",
                                 headers={"Content-Security-Policy": CSP})
        body = request.post_data_json
        requests.append(body)
        if body["action"] == "web.list":
            return route.fulfill(json=dict(items=[], options=dict(accounts={}, orgs=[], server_hosts=[])))
        reply = update(state, body)
        return route.fulfill(json=state if reply is None else reply)

    with screen(serve) as page:
        yield page, requests


def test_market_connector_requires_review_and_only_sends_selected_metadata():
    def update(state, body):
        if body["action"] == "market.publish":
            state["items"][0].update(status="public", revision=1, scope="org", org="가상 기관")
        if body["action"] == "market.stop":
            state["items"][0].update(status="stopped", revision=2)

    with market_screen([entry(), entry(id="other", name="인사", available=False)], update) as (page, requests):
        page.set_viewport_size(dict(width=390, height=844))
        page.click("#market-open")
        page.wait_for_selector("#market-title")
        assert page.text_content("#market-title") == "기관 예산"
        assert page.text_content("#market-description") == "<img src=missing>"
        assert not page.locator("#market-panel img").count()
        page.select_option("#market-scope", "org")
        page.select_option("#market-org", "가상 기관")
        page.select_option("#market-field", "예산·회계")
        page.get_by_role("group", name="추가 업무 분야").get_by_label("인사·복무").check()
        page.fill("#market-tags", "예산, 자료, 예산")
        page.check("#market-confirm")
        page.fill("#market-example", "기간별 내역 찾기")
        assert not page.is_checked("#market-confirm")
        page.click("#market-publish")
        assert requests == [dict(action="market.list")]
        page.check("#market-confirm")
        page.click("#market-publish")
        page.wait_for_selector("#market-stop")
        assert requests[-1] == dict(action="market.publish", id="example", kind="connector", version="3",
                                    revision=0, field="예산·회계", extraFields=["인사·복무"], tags=["예산", "자료"], scope="org",
                                    org="가상 기관", example="기간별 내역 찾기", confirm=True)
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.once("dialog", lambda dialog: dialog.accept())
        page.click("#market-stop")
        page.wait_for_selector("#market-stop", state="hidden")
        assert requests[-1] == dict(action="market.stop", id="example", kind="connector", version="3", revision=1)
        page.fill("#market-search", "인사")
        page.click("#market-list button")
        assert page.is_visible("#market-unavailable") and not page.is_visible("#market-publish")
        page.click("#web-tab")
        page.wait_for_selector("#web-name")
        assert not page.is_visible("#market-panel")
        page.click("#source-tab")
        assert page.is_visible("#market-open")


def test_market_operator_reviews_pinned_version_and_report_separately(monkeypatch):
    monkeypatch.delenv("GALPI_TOOL_BUNDLES", raising=False)
    skill = entry(kind="skill", name="보고서 초안", status="pending", materials=["보고 양식"], id="guide",
                  scope="org", org="가상 기관", uses=6, users=3, repeaters=2, version="f"*64)
    plugin = entry(kind="plugin", name="일정 도우미", status="pending", id="helper", version="1",
                   permissions=["chat.read", "files.read"])
    report = dict(id="case", kind="skill", source=skill["id"], name=skill["name"], reason="<img src=bad>",
                  version="o"*64, created=1700000000, resolved=False)

    removed = dict(report, id="removed", source="missing", name="삭제되었거나 변경된 판본", reason="이전 자료")

    def update(state, body):
        action = body["action"]
        if action == "market.approval":
            state["approval"] = body["approval"]
        elif action == "market.approve":
            skill.update(status="public", revision=1)
        elif action == "market.recommend":
            skill.update(recommended=body["recommended"], revision=2)
        elif action == "market.reject":
            plugin.update(status="rejected", revision=1)
        elif action == "market.resolve":
            report["resolved"] = True

    with market_screen([skill, plugin], update, [report, removed]) as (page, requests):
        assert not page.locator('#market-kind option[value="bundle"]').count()
        assert "묶음" not in page.text_content("#market-nav")
        page.on("dialog", lambda dialog: dialog.accept())
        page.click("#market-tab")
        page.check("#market-approval")
        page.wait_for_selector("#market-approval:checked")
        page.wait_for_function("document.querySelector('#notice').textContent.includes('켰습니다')")
        assert requests[-1] == dict(action="market.approval", approval=True)
        assert "보고 양식" in page.text_content("#market-summary")
        assert "이용자 3명 · 이용 6회 · 이틀 이상 이용한 사람 2명" in page.text_content("#market-summary")
        assert not page.is_visible("#market-publish")
        page.click("#market-approve")
        page.wait_for_selector("#market-recommend")
        assert requests[-1] == dict(action="market.approve", kind="skill", id="guide", version="f"*64, revision=0)
        page.click("#market-recommend")
        page.wait_for_selector('#market-recommend[aria-pressed="true"]')
        assert requests[-1] == dict(action="market.recommend", kind="skill", id="guide", version="f"*64,
                                    revision=1, recommended=True)
        page.select_option("#market-filter", "pending")
        assert "대화 읽기" in page.text_content("#market-summary")
        page.fill("#market-reason", "관리자 메모")
        page.click("#market-reject")
        assert page.locator("#market-feedback").evaluate("field=>field===document.activeElement")
        assert requests[-1]["action"] != "market.reject"
        page.fill("#market-feedback", "  원문을 가린 뒤 다시 신청하세요.  ")
        page.click("#market-reject")
        page.wait_for_selector("#market-reject", state="hidden")
        assert requests[-1] == dict(action="market.reject", kind="plugin", id="helper", version="1", revision=0,
                                    reason="관리자 메모", feedback="원문을 가린 뒤 다시 신청하세요.")
        page.set_viewport_size(dict(width=390, height=844))
        page.click("#market-reports-tab")
        assert "버전이 다릅니다" in page.text_content("#market-report-note")
        assert page.text_content("#market-report-reason") == "<img src=bad>"
        assert not page.locator("#market-panel img").count()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.click("#market-review-current")
        assert page.text_content("#market-title") == skill["name"]
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.click("#market-reports-tab")
        page.click("#market-resolve")
        page.wait_for_selector("#market-resolve", state="hidden")
        assert requests[-1] == dict(action="market.resolve", report="case")
        assert skill["status"] == "public"
        page.select_option("#market-filter", "open")
        assert page.text_content("#market-report-reason") == removed["reason"]
        assert page.is_hidden("#market-review-current")
        assert page.is_visible("#market-resolve")


def test_plugin_update_review_keeps_current_scope_and_stop_visible():
    live = dict(version="1", name="지출 관리", scope="org", org="가상 기관", permissions=["storage"])
    plugin = entry(kind="plugin", id="app", version="2", revision=4, name="회계 지원", status="pending",
                   published=True, live=live, permissions=["storage", "chat.read"])
    report = dict(id="case", kind="plugin", source=plugin["id"], name=live["name"], reason="확인 요청",
                  version="1", created=1700000000, resolved=False)

    def update(state, body):
        if body["action"] == "market.reject":
            plugin.update(status="rejected", revision=5)
        if body["action"] == "market.stop":
            plugin.pop("live")
            plugin.update(live, status="stopped", published=False, revision=7)

    with market_screen([plugin], update, [report]) as (page, requests):
        prompts = []

        def accept(dialog):
            prompts.append(dialog.message)
            dialog.accept()

        page.on("dialog", accept)
        page.click("#market-tab")
        page.wait_for_selector("#market-approve")
        page.fill("#market-search", live["name"])
        page.select_option("#market-filter", "public")
        summary = page.inner_text("#market-summary")
        assert "v1 · 지출 관리 · 가상 기관" in summary and "개인 저장소" in summary
        assert "v2 · 승인 대기" in summary and "온AI 전체" in summary
        assert page.inner_text("#market-summary dt:text-is('추가 권한') + dd") == "대화 읽기"
        assert page.is_visible("#market-stop") and page.is_hidden("#market-recommend")
        page.click("#market-reports-tab")
        assert "v1이 현재 게시 중" in page.text_content("#market-report-note")
        page.click("#market-review-current")
        page.select_option("#market-filter", "pending")
        page.fill("#market-feedback", "권한 축소 요청")
        page.click("#market-reject")
        page.wait_for_selector("#market-approve", state="hidden")
        assert requests[-1] == dict(action="market.reject", kind="plugin", id="app", version="2", revision=4,
                                    feedback="권한 축소 요청")
        assert "v1" in prompts[-1] and "유지" in prompts[-1]
        page.select_option("#market-filter", "public")
        assert "v2 · 반려" in page.inner_text("#market-summary")
        assert page.is_visible("#market-stop") and page.is_hidden("#market-approve")
        plugin.update(status="pending", revision=6)
        page.click("#market-refresh")
        page.wait_for_selector("#market-approve")
        page.click("#market-stop")
        page.wait_for_selector("#market-stop", state="hidden")
        assert "v1" in prompts[-1] and "v2" in prompts[-1] and "취소" in prompts[-1]
        assert requests[-1] == dict(action="market.stop", kind="plugin", id="app", version="2", revision=6)
        assert not page.locator("#market-list button").count()


def test_review_diff_display_is_text_only_and_does_not_leak_between_items():
    live = dict(version="a"*64, name="결산 자료", scope="org", org="가상 기관", permissions=["작성 지침"])
    pending = entry(kind="skill", name="결산 지원", status="pending", version="b"*64, live=live,
                    permissions=["작성 지침"], inspectable=True)
    other = entry(kind="plugin", id="second", name="직원 일정", status="pending", version="2")

    def update(state, body):
        if body["action"] == "market.inspect":
            if "file" in body:
                assert body["reviewToken"] == "ticket"
                return dict(text="새 자료", next=None)
            return dict(reviewToken="ticket", warnings=[], summary="기존 지침과 비교", instructions="새 지침",
                        files=[dict(role="서식", name="변경.txt", text=True, size=5)], canPreview=False,
                        comparison=dict(fields=[dict(label="지침", before="이전 지침", after="새 지침")],
                                        unchanged=1, files=[dict(name="변경.txt", action="교체", line=800, offset=13000, step=12000,
                                        oldRole="지식 자료", newRole="서식", index=0, before="<img src=bad>",
                                        after="새 자료")]))
        return None

    with market_screen([pending, other], update) as (page, requests):
        page.set_viewport_size(dict(width=390, height=844))
        page.click("#market-tab")
        page.wait_for_selector("#market-inspect")
        assert page.is_disabled("#market-approve")
        page.click("#market-inspect")
        page.wait_for_selector("#market-review-text")
        assert "이전 지침" in page.text_content("#market-compare-fields")
        assert "<img src=bad>" in page.text_content("#market-compare-detail")
        assert not page.locator("#market-panel img").count()
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.click("#market-compare-original")
        page.wait_for_selector("#market-review-text")
        assert requests[-1]["file"] == 0 and requests[-1]["reviewToken"] == "ticket"
        assert requests[-1]["offset"] == 13000
        page.click("#market-review-previous")
        page.wait_for_selector("#market-review-text")
        assert requests[-1]["offset"] == 1000
        page.check("#market-review-confirm")
        assert page.is_enabled("#market-approve")
        page.locator("#market-list button").last.click()
        assert page.is_hidden("#market-comparison") and "이전 지침" not in page.text_content("#market-panel")


def test_market_review_link_lands_on_pending_only():
    with market_screen([entry(), entry(id="queued", name="검수용", status="pending")],
                       lambda state, body: None) as (page, requests):
        page.evaluate("location.hash='market-review'")
        page.reload()
        page.wait_for_selector("#market-list button")
        assert page.input_value("#market-filter") == "pending"
        assert page.locator("#market-list button").count() == 1
        assert "검수용" in page.inner_text("#market-list")
        assert requests[-1]["action"] == "market.list"
