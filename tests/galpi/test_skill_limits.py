"""Expanded skill materials and account lists in isolated test stores."""

from galpi.backend.runtime import limits
from galpi.backend.store import dump
from galpi.writing import personal
from tests.galpi.test_accounts import SECOND, browsers, register, site
from tests.galpi.test_onedit import api, isolated, post
from tests.galpi.test_personal_skills import SKILL, act, pin
from tests.galpi.test_writing import doc


def test_many_materials_share_one_guide_budget(api):
    labels = [f"개막식 {i:02d}번" for i in range(personal.MAX_MATERIALS)]
    assert len(labels) > 6
    files = [doc(api, f"file-{i}.txt", label + " 자료" * 200) for i, label in enumerate(labels)]
    assets = [dict(role="knowledge", source=s) for s in files]
    fields = dict(title="개막식", prompt="가" * 4000)
    item = post(api, "personal-save", **fields, attachments=assets).json()
    assert [a["original"] for a in item["attachments"]] == files
    with api.app.state.store.db() as db:
        owner = db.execute("SELECT id FROM users WHERE org='one'").fetchone()[0]
        guide, _ = personal.bind(db, owner, pin(item), "개막식", "manual")
        assert all(label in guide for label in labels)
        assert fields["prompt"] in guide
        assert limits(dump(guide)) <= item["reserve"] == personal.GUIDE_LIMIT
    extra = dict(role="example", source=doc(api, "extra.txt", "추가 자료"))
    assert post(api, "personal-save", **fields, **pin(item), attachments=assets + [extra]).status_code == 422
    assert post(api, "personal-get", key=item["key"]).json() == item


def test_many_recipients_validated_together_and_never_disclosed(browsers, site):
    a, b = browsers(), browsers()
    register(a)
    register(b, SECOND)
    accounts = [(f"user-{i}@example.org", f"{i:032x}") for i in range(24)]
    with site.web.db() as db:
        db.executemany("""INSERT INTO galpi_accounts(email,workspace,verifier,created,signup_browser,first_login)
            VALUES(?,?,'test',1,'test',1)""", accounts)
    emails = [email for email, _ in accounts] + [SECOND]
    saved = act(a, "save", **SKILL, audience="people", emails=emails + [SECOND.upper()]).json()
    assert saved["emails"] == sorted(emails)
    assert act(b, "get", key=saved["key"]).json()["emails"] == []
    update = dict(**SKILL, **pin(saved), audience="people")
    with site.web.db() as db:
        db.execute("INSERT INTO settings(name,value) VALUES(?,'1')", ("work.suspended." + accounts[-1][1],))
    assert act(a, "save", **update, emails=emails[:-1]).status_code == 422
    assert act(a, "save", **update, emails=[SECOND] * 5000).status_code == 413
    assert act(a, "get", key=saved["key"]).json() == saved
    assert act(a, "save", **update, emails=emails[:-2]).is_success
    assert act(b, "get", key=saved["key"]).status_code == 403
