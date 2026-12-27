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
    state = dict(items=items, reports=reports or [], fields=["예산·회계"], orgs=["가상 기관"], approval=False)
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
        update(state, body)
        return route.fulfill(json=state)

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
                                    revision=0, field="예산·회계", tags=["예산", "자료"], scope="org",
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
