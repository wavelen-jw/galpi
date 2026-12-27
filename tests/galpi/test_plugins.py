"""Exercise the member boundary with opaque preview and launch frames."""
import json

from tests.galpi.test_accounts import browsers, register, SECOND
from tests.galpi.test_website import site


URL = "/work/plugins"
FRAME = {"Sec-Fetch-Site": "same-origin", "Sec-Fetch-Dest": "iframe"}


def upload(c, action, *, body=b"<html><p>app</p></html>", kind="html", url="", permissions=()):
    return c.post(URL, data=dict(action=action, kind=kind, name="민원 처리", url=url,
                                 permissions=json.dumps(permissions)),
                  files={"file": ("app.html", body, "text/html")})


def test_ticket_is_not_an_account_or_a_top_level_page(browsers):
    author, colleague = browsers(), browsers()
    assert author.post(URL,json={"action":"list"}).status_code == 403
    register(author)
    register(colleague,SECOND)
    assert upload(author,"preview",kind="url",url="https://example.org/").status_code==400
    preview=upload(author,"preview")
    assert preview.status_code==200
    assert not author.post(URL,json={"action":"list"}).json()["items"]
    path=preview.json()["src"]
    assert author.get(path).status_code==403
    assert colleague.get(path,headers=FRAME).status_code==403
    assert author.get(path,headers={**FRAME,"Sec-Fetch-Site":"cross-site"}).status_code==403
    page=author.get(path,headers=FRAME)
    assert page.status_code==200 and "<p>app</p>" in page.text
    csp=page.headers["content-security-policy"]
    assert "sandbox allow-scripts;" in csp and "allow-same-origin" not in csp
    assert "form-action 'none'" in csp and "frame-src 'none'" in csp
    assert "no-store" in page.headers["cache-control"]
    assert "set-cookie" not in page.headers
    assert upload(author,"create",body=b"x",kind="zip").status_code==400


def test_executions_are_bound_to_current_install_and_session(browsers):
    author, colleague = browsers(), browsers()
    register(author)
    register(colleague,SECOND)
    item=upload(author,"create").json()
    command=dict(action="run", id=item["id"],version=1)
    assert colleague.post(URL,json=command).status_code==403
    assert author.post(URL,json=command,headers={"X-Galpi-Workspace":colleague.headers["X-Galpi-Workspace"]}).status_code==403
    assert author.post(URL,json=command,headers={"Origin":"https://other.invalid"}).status_code==403
    grant=author.post(URL,json=command).json()
    assert author.get(grant["src"],headers=FRAME).status_code==200
    assert author.post(URL,json=dict(command,action="delete")).status_code==200
    assert author.get(grant["src"],headers=FRAME).status_code==403
