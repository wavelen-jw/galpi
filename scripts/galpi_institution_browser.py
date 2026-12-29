"""CHECK_INSTITUTION for galpi_browser_smoke. Only the trusted portal is simulated."""
from contextlib import closing
import json
import os
import time
from unittest.mock import patch

from fastapi.testclient import TestClient
from playwright.sync_api import expect

from galpi.institution import VerifiedIdentity
from galpi.website import Site
from scripts.galpi_eval_store import isolated_host
from tests.galpi.test_accounts import LUNA, NAME, SIDEBAR, register


class InstitutionCheck:
    def __init__(self, site, origin, invite_code, root):
        isolated_host()
        if origin != "https://galpi.test" or os.getenv("CHECK_EMAIL_PASSWORD"):
            raise ValueError("run CHECK_INSTITUTION alone on the isolated browser site")
        self.identity = None
        # Provision the member through the local account API, then discard that
        # client's cookies. The browser must establish its own institution session.
        with closing(TestClient(site, base_url=origin, headers={"Origin": origin})) as client:
            client.invite = invite_code
            register(client)
            self.uid = client.headers["X-Galpi-Workspace"]
            self.chat = client.post(LUNA + "/chats").json()["id"]
            version = client.get(SIDEBAR).json()["version"]
            assert client.post(SIDEBAR, json=dict(
                action="rename", id=self.chat, title="기관 전환 전 대화", version=version
            )).is_success
            self.file = client.post(
                LUNA + "/files", headers={"x-filename": "sample.txt"}, content=b"local fixture"
            ).json()["id"]

        links = (root / "institution-links.json").resolve()
        links.write_text(json.dumps(dict(
            issuer="office", links=[dict(subject="member-a", workspace=self.uid)]
        )), encoding="utf-8")
        with patch.dict(os.environ, GALPI_AUTH_MODE="institution", GALPI_INSTITUTION_LINKS=str(links)):
            self.app = Site.members(site.legacy, site.work, site.archive)

    async def __call__(self, scope, receive, send):
        await self.app({**scope, "galpi.verified_identity": self.identity}, receive, send)

    def check(self, page):
        entry = page.get_by_role("link", name="기관 로그인", exact=True)
        expect(entry).to_be_visible()
        expect(page.get_by_role("link", name="회원가입", exact=True)).to_have_count(0)
        entry.click()
        expect(page.get_by_role("heading", name="기관 계정으로 로그인")).to_be_visible()
        expect(page.locator(".account-entry input")).to_have_count(0)
        proceed = page.get_by_role("button", name="기관 계정으로 계속", exact=True)
        proceed.click()
        expect(page.locator(".account-entry [role=alert]")).to_have_text(
            "기관 로그인 상태와 계정 연결을 확인해 주세요."
        )
        self._check_locked(page)

        self.identity = VerifiedIdentity("office", "member-a", "portal-login-a", int(time.time()) + 300)
        proceed.click()
        member = page.locator("#chat-sidebar .identity")
        expect(member).to_contain_text(NAME)
        expect(page.get_by_label("메시지", exact=True)).to_be_enabled()
        expect(page.locator("#chat-sidebar")).to_contain_text("기관 전환 전 대화")
        assert page.evaluate("""async ({uid, chat, file}) => {
            const session = await (await fetch('/work/session')).json();
            if (!session.institutionLogin || session.workspace !== uid) return false;
            const headers = {'X-Galpi-Workspace': uid};
            const sidebar = await (await fetch('/work/sidebar', {headers})).json();
            const doc = await fetch('/work/luna/api/files/' + file + '/download', {headers});
            return sidebar.chats.some(row => row.id === chat && row.title === '기관 전환 전 대화')
                && doc.ok && await doc.text() === 'local fixture';
        }""", dict(uid=self.uid, chat=self.chat, file=self.file))

        member.click()
        with page.expect_response(
            lambda r: r.url.endswith("/work/session") and r.request.method == "DELETE"
        ) as logout:
            page.get_by_role("button", name="로그아웃", exact=True).click()
        assert logout.value.status == 204
        expect(entry).to_be_visible()
        expect(member).to_have_count(0)
        # A still-valid upstream identity must not silently log the browser back in.
        self._check_locked(page)
        print("PASS institution login refusal, retry, existing account/chat/file and logout", flush=True)

    def _check_locked(self, page):
        assert page.evaluate("""async uid => {
            const session = await (await fetch('/work/session')).json();
            const sidebar = await fetch('/work/sidebar', {headers: {'X-Galpi-Workspace': uid}});
            return session.institutionLogin && !session.workspace && sidebar.status === 401;
        }""", self.uid)
