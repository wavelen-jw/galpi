"""IMAP through collection routes, request isolation, replay and additive PostgreSQL upgrades."""

import asyncio
from datetime import timedelta
import json
import os
from uuid import uuid4

import pytest

from galpi.collection_mail import Worker
from scripts.galpi_test_imap import IMAPLab
from tests.galpi.test_accounts import register, SECOND, LUNA
from tests.galpi.test_collection import JOBS, ROOT, start, manager, browsers, site
from tests.galpi.test_collection_messages import SENT, SUBJECT, REFERENCE, mail, table


def reply(key, body, *, sender="가람시 <garam@example.org>", subject=SUBJECT, hours=2):
    m = mail(subject, sender=sender, when=SENT + timedelta(hours=hours), parent=REFERENCE)
    m.replace_header("Message-ID", f"<{key}@example.org>")
    m.set_content("합성 검증용")
    m.add_attachment(body, maintype="application", subtype="hwpx", filename="실적.hwpx")
    return m


@pytest.fixture
def inbox(manager, monkeypatch):
    monkeypatch.delenv("GALPI_COLLECTION_IMAP_FILE", raising=False)
    user = manager.headers["X-Galpi-Workspace"]
    assert not manager.get(JOBS + "/mail").json()["enabled"]
    with IMAPLab() as lab:
        lab.configure(user)
        msg = mail(when=SENT, sender="총괄 <manager@example.org>")
        msg.replace_header("Message-ID", REFERENCE)
        msg["To"] = "가람시 <garam@example.org>, 누리군 <nuri@example.org>"
        msg.set_content("기한 2027-01-08")
        msg.add_attachment(table(2), maintype="application", subtype="hwpx", filename="교육.hwpx")
        lab.append("sent", msg)
        sent = manager.get(JOBS + "/mail/sent").json()[0]
        detail = manager.get(JOBS + "/mail/sent/" + sent["id"]).json()
        assert detail["title"] == SUBJECT and detail["deadline"] == "2027-01-08"
        link = dict(id=sent["id"], recipients=detail["recipients"])
        data = dict(
            title=SUBJECT,
            deadline=detail["deadline"],
            names=json.dumps(["가람시", "누리군"]),
            requestId="from-mail",
            mail=json.dumps(link),
            attachment=detail["files"][0]["id"],
        )

        def create():
            return manager.post(JOBS, files={k: (None, v) for k, v in data.items()})

        job = create().json()
        assert create().json() == job and not job["mail"]["last"]
        yield lab, user, JOBS + "/" + job["id"], link


def test_access_and_decisions_preserve_selected_version(manager, browsers, inbox):
    lab, user, path, link = inbox
    outsider = browsers()
    register(outsider, SECOND)
    assert not outsider.get(JOBS + "/mail").json()["enabled"]
    assert outsider.get(JOBS + "/mail/sent").status_code == 503
    assert outsider.post(path + "/check").status_code == 404
    assert outsider.post(path + "/mail", json=link).status_code == 404
    assert not any(folder == "inbox" for folder, _, _ in lab.fetches)
    first = table(2, "교육 20명")
    lab.append("inbox", reply("one", first))
    board = manager.post(path + "/check").json()
    t = board["targets"][0]
    assert board["applied"] == 1 and t["applied"] and t["history"][0]["channels"] == ["mail"]
    original = t["history"][0]["source"]
    url = "/files/" + original + "/download"
    assert manager.get(path + url).content == first
    # Transfer only after explicit selection. Both the link and issued original stay accessible.
    issued = manager.get(path + "/files/" + t["draft"] + "/download").content
    assert issued and issued != first
    transfer = path + "/" + t["id"] + "/draft"
    draft = dict(id=t["applied"], base=t["draft"], previous=t["applied"], stamp=t["stamp"])
    assert outsider.post(transfer, json=draft).status_code == 404
    assert manager.post(transfer, json=dict(draft, stamp="stale")).status_code == 409
    copy = manager.post(transfer, json=draft).json()["targets"][0]
    assert copy["draft"] != t["draft"] and copy["token"] == t["token"] and not copy["dirty"]
    assert manager.get(path + "/files/" + copy["draft"] + "/download").content == first
    assert manager.get(path + "/files/" + t["draft"] + "/download").content == issued
    assert outsider.get(path + url).status_code == 404
    other = start(manager, key="different").json()
    assert manager.get(JOBS + "/" + other["id"] + url).status_code == 404
    assert manager.delete(LUNA + "/files/" + original).status_code == 409
    # Stale manual choice and a cross-job target cannot change the applied version.
    lab.append("inbox", reply("other", table(2, "교육 25명"), hours=4))
    b = manager.post(path + "/check").json()
    c = b["candidates"][0]
    assert c["difference"]["changed"] and b["targets"][0]["applied"] == t["applied"]
    change = dict(id=c["id"], action="apply", target=t["id"], previous=t["applied"])
    assert outsider.post(path + "/decide", json=change).status_code == 404
    assert manager.post(path + "/decide", json=dict(change, previous=None)).status_code == 409
    assert (
        manager.post(path + "/decide", json=dict(change, target=other["targets"][0]["id"])).status_code
        == 404
    )
    chosen = manager.post(path + "/decide", json=change).json()
    assert manager.post(path + "/decide", json=change).json() == chosen
    assert not chosen["candidates"] and chosen["applied"] == 1
    assert chosen["targets"][0]["applied"] != t["applied"]
    assert manager.get(path + url).content == first
    draft = dict(id=t["applied"], base=t["draft"], previous=t["applied"])
    assert manager.post(path + "/" + t["id"] + "/draft", json=draft).status_code == 409
    lab.append("inbox", reply("old", table(2, "교육 21명"), subject=SUBJECT + " 정정", hours=3))
    late = manager.post(path + "/check").json()
    assert len(late["candidates"]) == 1
    latest = late["targets"][0]
    assert latest["applied"] == chosen["targets"][0]["applied"]
    assert latest["history"][0]["state"] == "candidate" and latest["history"][0]["id"] != latest["applied"]
    assert latest["history"][1:] == chosen["targets"][0]["history"]
    ignore = dict(change, id=late["candidates"][0]["id"], action="ignore")
    assert manager.post(path + "/decide", json=ignore).json()["candidates"] == []
    kept = manager.post(path + "/check").json()["targets"][0]
    assert kept["applied"] == latest["applied"] and kept["history"][0]["state"] == "ignored"
    assert kept["history"][1:] == latest["history"][1:]
    with manager.web.db() as db:
        assert db.execute("SELECT count(*) FROM collection_mail_items").fetchone()[0] == 3


def test_restart_and_uid_reuse_do_not_skip_or_double_count(manager, inbox):
    lab, user, path, link = inbox
    job = path.split("/")[-1]
    a = reply("first", table(2, "교육 20명"))
    b = reply("second", table(2, "교육 21명"), sender="누리군 <nuri@example.org>")
    lab.append("inbox", a)
    assert manager.get(JOBS).json()[0]["mailPending"] is True
    initial = manager.post(path + "/check").json()
    assert not manager.get(JOBS).json()[0].get("mailPending")
    assert initial["applied"] == 1 and initial["mail"]["last"]
    n = lab.append("inbox", b)
    lab.drop_next("inbox", n)
    failed = manager.post(path + "/check").json()
    assert failed["mail"]["pending"] == 1 and failed["mail"]["last"] == initial["mail"]["last"]
    assert failed["mail"]["unchecked"] == [SUBJECT] and failed["mail"]["error"]

    # A brand-new worker (no in-process cursor, queue or prior task) resumes automatically.
    async def recover():
        worker = Worker(manager.web.work.state.store)
        worker.interval = 0.1
        assert (user, job) in [tuple(r) for r in worker.due()]
        async with worker.attached():
            for _ in range(100):
                await asyncio.sleep(0.05)
                with worker.store.db() as db:
                    if (
                        db.execute(
                            "SELECT count(*) FROM hwpx_targets WHERE applied IS NOT NULL"
                        ).fetchone()[0]
                        == 2
                    ):
                        break
            else:
                pytest.fail("Background worker did not resume")

    asyncio.run(recover())
    recovered = manager.get(path).json()
    assert recovered["applied"] == 2 and not recovered["mail"]["error"]
    lab.reset("inbox")
    lab.append("inbox", b)
    lab.append("inbox", a)
    current = manager.post(path + "/check").json()
    assert current["targets"] == recovered["targets"]
    lab.reset("sent")
    assert manager.get(JOBS + "/mail/sent/" + link["id"]).status_code == 409
    with manager.web.db() as db:
        assert db.execute("SELECT count(*) FROM collection_mail_items").fetchone()[0] == 2
    lab.settings["username"] = "different@example.org"
    lab.configure(user)
    assert manager.post(path + "/check").json()["mail"]["error"]


def test_imap_weekly_attachment_needs_the_right_round(manager, inbox, monkeypatch):
    from galpi import collection, collection_weekly

    monkeypatch.setattr(collection_weekly, "today", collection.today)
    lab, _, path, _ = inbox
    job = path.split("/")[-1]
    weekly = JOBS.removesuffix("/collections") + "/weekly"
    assert manager.post(weekly, json=dict(job=job, time="16:00")).is_success
    # Even a reply chained to the original request cannot override a different number.
    lab.append("inbox", reply("foreign", table(2, "다음 주"), subject=SUBJECT + " [취합-abcdef0123456789]"))
    unlinked = reply("ambiguous", table(2, "주차 미상"))
    del unlinked["In-Reply-To"]
    lab.append("inbox", unlinked)
    board = manager.post(path + "/check").json()
    assert not board["applied"] and board["mail"]["ignored"] == 1
    candidate, = board["candidates"]
    assert "해당 주" in candidate["reason"]

    original = table(2, "교육 20명")
    lab.append("inbox", reply("first", original, hours=4))
    current = manager.post(path + "/check").json()
    assert current["applied"] == 1
    source = next(h["source"] for h in current["targets"][0]["history"] if h["state"] == "applied")
    assert manager.get(path + "/files/" + source + "/download").content == original


@pytest.mark.skipif(os.getenv("GALPI_TEST_PG") != "1", reason="requires disposable PostgreSQL")
def test_upgrade_existing_postgres_with_active_phase_one_collection():
    from galpi.pg_primary import SCHEMA_FILE
    from galpi.pg_transfer import postgres, statement

    tables = SCHEMA_FILE.read_text(encoding="utf-8")
    upgrades = []
    # Reconstruct the pre-collection schema without later tables that
    # reference a receipt. Apply those only after the original upgrade.
    for name in ("galpi_collections_upgrade.sql", "galpi_collection_mail_upgrade.sql",
                 "galpi_collection_works_upgrade.sql", "galpi_collection_review_upgrade.sql",
                 "galpi_collection_report_upgrade.sql", "galpi_collection_contacts_upgrade.sql",
                 "galpi_collection_dispatch_upgrade.sql", "galpi_weekly_deliveries_upgrade.sql"):
        sql = (ROOT / "scripts" / name).read_text()
        ddl = sql.partition("BEGIN;\n")[2].partition("\nCOMMIT;")[0]
        assert ddl in tables and ddl
        tables = tables.replace(ddl, "")
        upgrades.append(sql)
    ns = "galpi_mail_" + uuid4().hex
    with postgres() as pg:
        pg.autocommit = True
        pg.execute(statement("CREATE SCHEMA {}", ns))
        try:
            pg.execute(statement("SET search_path TO {},pg_temp", ns))
            pg.execute(tables)
            pg.execute(upgrades[0])
            pg.execute(
                "INSERT INTO hwpx_collections VALUES('job','owner','test','2027-01-08','file','key','hash')"
            )
            pg.execute(
                "INSERT INTO hwpx_targets VALUES('target','job',1,'가람시','team','doc','seed','s',0)"
            )
            pg.execute(
                "INSERT INTO hwpx_submissions VALUES('s','target','coauthor','key','source',2,42,NULL,NULL,NULL,NULL)"
            )
            pg.execute(upgrades[1])
            pg.execute("INSERT INTO collection_mail(job,spec) VALUES('job','{}')")
            pg.execute(upgrades[2])
            pg.execute("INSERT INTO collection_works_queue VALUES('job','9223372036854775807','test',9,1,0)")
            pg.execute(upgrades[3])
            pg.execute("INSERT INTO collection_runs(job,generation,requested,state) VALUES('job',1,42,'ready')")
            pg.execute(upgrades[4])
            pg.execute(upgrades[5])
            pg.execute(upgrades[6])
            pg.execute(upgrades[7])
            assert pg.execute("SELECT count(*) FROM weekly_deliveries").fetchone() == (0,)
            assert pg.execute("SELECT count(*) FROM collection_contacts").fetchone()==(0,)
            assert pg.execute("SELECT generation,requested FROM collection_runs").fetchall() == [(1,42)]
            assert pg.execute("SELECT count(*) FROM collection_reports").fetchone()[0] == 0
            assert pg.execute("SELECT done FROM collection_works_queue").fetchall()==[(0,)]
            assert pg.execute("SELECT count(*) FROM collection_results").fetchone()[0]==0
            assert (
                pg.execute("""SELECT link_seed,h.source,h.number,m.cursor_uid FROM hwpx_targets t
                   JOIN hwpx_submissions h ON t.applied=h.id JOIN collection_mail m ON m.job=t.collection""").fetchall()
                == [("seed", "source", 2, 0)]
            )
            assert pg.execute("SELECT count(*) FROM collection_mail_queue").fetchone()[0] == 0
        finally:
            pg.rollback()
            pg.execute(statement("DROP SCHEMA {} CASCADE", ns))
