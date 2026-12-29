"""Hosted usage. Only synthetic accounts, models and the disposable PG cluster."""
import asyncio
from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from decimal import Decimal
import json
from types import SimpleNamespace

import pytest

from galpi import model_usage as usage
from galpi.models import Model
from galpi.ops_log import DASHBOARD_CSP
from tests.galpi import test_daily as daily
from tests.galpi.test_account_continuity import say, upload
from tests.galpi.test_accounts import browsers, register, SECOND, EMAIL
from tests.galpi.test_application import action
from tests.galpi.test_website import site, _thread, LUNA

PAGE = "/work/ops/usage"
DATA = PAGE + "/data"
LUNA_USAGE = dict(input_tokens=1000, output_tokens=250, total_tokens=1250,
                  input_tokens_details=dict(cached_tokens=200, cache_write_tokens=400,
                                            cache_write_tokens_details=dict(ttl_12h_tokens=100, ttl_30m_tokens=300)),
                  output_tokens_details=dict(reasoning_tokens=60))
SOLAR_USAGE = dict(input_tokens=1000, output_tokens=100, total_tokens=1100,
                   input_tokens_details=dict(cached_tokens=500), cost_source="list_price_estimate", cost_usd=0.00014)


def attach(adapter, usage):
    stream = adapter.stream

    async def measured(*args):
        async for kind, data in stream(*args):
            if kind == "response":
                data.update(usage=usage)
            yield kind, data

    adapter.stream = measured


def admin(c, monkeypatch):
    register(c)
    uid = c.headers["X-Galpi-Workspace"]
    monkeypatch.setenv("GALPI_OPS_ADMINS", uid)
    return uid


def test_usage_restricts_admin_and_counts_followups_switch_and_cached_cost(browsers, site, monkeypatch):
    a, b = browsers(), browsers()
    for path in (PAGE, DATA):
        assert a.get(path).status_code == 403
    uid = admin(a, monkeypatch)
    register(b, SECOND)
    second = b.headers["X-Galpi-Workspace"]
    for path in (PAGE, DATA):
        assert b.get(path).status_code == 403
        assert a.post(path).status_code == 403
    assert a.get(DATA).json()["total"]["cost_usd"] is None
    assert a.get(DATA + "?month=2026-00").status_code == 400
    assert a.get(DATA + "?user=foo").status_code == 400
    assert a.get(DATA + "?model=unknown").status_code == 400
    assert a.get(DATA + "?org=something").status_code == 400
    a.web.usage.settings.orgs = {uid: "도시청", second: "교통연구원"}
    one, two = site.models
    attach(one, LUNA_USAGE)
    attach(two, SOLAR_USAGE)
    doc = upload(a, LUNA, "PRIVATE_ATTACHMENT")
    one.replies = [action("read", "doc", source=doc, start=1, count=1), "PRIVATE_REPLY"]
    path = _thread(a)
    say(a, path, "luna", "PRIVATE_INPUT", files=[doc])
    say(a, path, "solar", "다른 모델")
    say(b, _thread(b), "solar", "독립 계정")
    assert len(one.inputs) == len(two.inputs) == 2
    result = a.get(DATA)
    assert result.status_code == 200
    data = result.json()
    total = data["total"]
    assert total["calls"] == 4 and total["reported"] == total["unpriced"] == 0
    assert (total["input_tokens"], total["output_tokens"], total["total_tokens"]) == (4000, 700, 4700)
    assert (total["cached_tokens"], total["cache_write_tokens"], total["reasoning_tokens"]) == (1400, 800, 120)
    assert Decimal(total["cost_usd"]) == 2 * (Decimal("0.0002295") + Decimal("0.000095"))
    assert {r["org"]:r["calls"] for r in data["by_org"]} == {"도시청":3, "교통연구원":1}
    assert {r["user"]:r["calls"] for r in data["by_user"]} == {uid:3, second:1}
    assert len(data["details"]) == 3
    selected = a.get(DATA, params=dict(user=uid, model="solar", org="도시청")).json()
    assert set(selected["users"]) == {uid} and selected["orgs"] == ["도시청"]
    assert second not in str(selected) and "교통연구원" not in str(selected)
    assert selected["total"]["calls"] == 1 and Decimal(selected["total"]["cost_usd"]) == Decimal("0.000095")
    assert a.get(DATA, params=dict(user=uid, org="교통연구원")).json()["total"]["calls"] == 0
    page = a.get(PAGE)
    assert page.status_code == 200 and page.headers["content-security-policy"] == DASHBOARD_CSP
    assert "no-store" in page.headers["cache-control"] and "no-store" in result.headers["cache-control"]
    assert "모델 사용량" in page.text and "교통연구원" in page.text
    assert PAGE in a.get("/work/ops").text
    for secret in ("PRIVATE_", EMAIL, SECOND, one.key, two.key):
        assert secret not in page.text + result.text
    with a.web.db() as db:
        db.execute("DELETE FROM turns WHERE owner=?", ("@account-"+uid,))
    assert a.get(DATA).json()["total"] == total
    monkeypatch.delenv("GALPI_OPS_ADMINS")
    assert a.get(DATA).status_code == 403


def test_daily_invalid_output_and_interrupted_provider_attempts(browsers, site, monkeypatch):
    c = browsers()
    admin(c, monkeypatch)
    daily.enable(c)
    daily.pair(c)
    attach(site.models[1], SOLAR_USAGE)
    site.models[1].replies = ["invalid-json"]
    assert daily.run(c) == 1
    result = c.get(DATA).json()
    assert result["total"]["calls"] == 3 and result["total"]["missing_usage"] == 2
    assert result["total"]["total_tokens"] == 1100 and result["total"]["unpriced"] == 2
    assert result["by_org"][0]["org"] == "미지정"
    assert c.get(DATA + "?model=luna").json()["total"]["cost_usd"] is None

    async def interrupted(*args):
        yield "delta", "private"
        raise asyncio.CancelledError

    site.models[0].stream = interrupted
    response = c.post(_thread(c) + "/send", json=dict(text="중단", approve=True, parent=None, model="luna"))
    assert response.is_success and "cancelled" in response.text
    total = c.get(DATA).json()["total"]
    assert total["missing_usage"] == total["unpriced"] == 3 and total["calls"] == 4


def test_generation_rates_are_per_call_and_custom_prices_preserve_reported_costs(
    browsers, site, monkeypatch, tmp_path
):
    c = browsers()
    uid = admin(c, monkeypatch)
    meter = c.web.usage
    owner = "@account-"+uid
    model = site.models[0]
    meter.record(owner, model, dict(input_tokens=272000, output_tokens=1))
    meter.record(owner, model, dict(input_tokens=272001, output_tokens=1))
    assert Decimal(c.get(DATA).json()["total"]["cost_usd"]) == Decimal("0.08160145")
    assert "luna" in c.get(DATA).json()["long_rates"]
    ink = SimpleNamespace(key="comparison/inkling/binding")
    meter.profiles = (*meter.profiles, Model("inkling", "Inkling", "service", ink.key, accounts=frozenset()))
    meter.record(owner, ink, dict(input_tokens=2, output_tokens=1, cost_source="provider_reported", cost_usd=0.125))
    meter.record(owner, ink, dict(input_tokens=3, output_tokens=1, cost_source="list_price_estimate", cost_usd=0.0002))
    meter.record(owner, ink, dict(input_tokens=3, output_tokens=1, cost_source="provider_reported", cost_usd=0))
    assert Decimal(c.get(DATA+"?model=inkling").json()["total"]["cost_usd"]) == Decimal("0.1252")
    config = tmp_path / "pricing.json"
    config.write_text(json.dumps({"organizations": {uid: "공공기관"}, "prices": {
        "inkling":{"2020-01":{"input":1,"output":2}, "2999-02":{"input":50,"output":100}},
        "luna":{"2020-01":{"input":1, "output":1, "long":{"input":2,"output":2}}}}}))
    monkeypatch.setenv("GALPI_USAGE_CONFIG", str(config))
    meter.settings = usage.Settings()
    assert Decimal(c.get(DATA + "?model=luna").json()["total"]["cost_usd"]) == Decimal("0.816005")
    total = c.get(DATA+"?model=inkling").json()["total"]
    assert total["reported"] == 2 and Decimal(total["cost_usd"]) == Decimal("0.125005")
    meter.record(owner, model, dict(input_tokens=2, output_tokens=2))
    assert len(c.get(DATA).json()["by_org"]) == 2  # never move past usage with a transfer


def test_concurrent_custom_adapter_no_price_then_schedule(browsers, monkeypatch, tmp_path):
    c = browsers()
    uid = admin(c, monkeypatch)
    meter = c.web.usage
    adapter = SimpleNamespace(key="custom/fingerprint")
    meter.profiles = (*meter.profiles, Model("custom", "새 모델", "service", adapter.key))
    args = ("custom-"+uid, adapter, dict(input_tokens=10, output_tokens=5))
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(lambda _: meter.record(*args), range(24)))
    total = c.get(DATA).json()["total"]
    assert total["calls"] == total["unpriced"] == 24 and total["cost_usd"] is None
    assert total["total_tokens"] == 360
    config = tmp_path / "rates.json"
    config.write_text('{"prices":{"custom":{"2020-01":{"input":2,"output":4}}}}')
    monkeypatch.setenv("GALPI_USAGE_CONFIG", str(config))
    meter.settings = usage.Settings()
    assert Decimal(c.get(DATA).json()["total"]["cost_usd"]) == Decimal("0.00096")


def test_offline_upgrade_imports_only_members_once_and_uses_korean_month(browsers, site, monkeypatch):
    c = browsers()
    uid = admin(c, monkeypatch)
    root = c.web.work.state.store.root
    stamp = int(datetime(2027, 1, 1, tzinfo=usage.KST).timestamp())
    with c.web.db() as db:
        db.execute("DROP TABLE galpi_model_usage")
        for i, (account, provider, time) in enumerate([
            ("@account-"+uid, site.models[0].key, stamp-1),
            ("solar-"+uid, site.models[1].key, stamp),
            ("@account-"+"b"*32, site.models[1].key, stamp),
        ]):
            receipts = json.dumps([dict(operation="count", input_tokens=10000), dict(usage=LUNA_USAGE),
                                   dict(operation="policy_format", output_cap=512),
                                   dict(operation="stream_interrupted")])
            db.execute("""INSERT INTO turns(id, owner, provider, created, receipts)
                          VALUES(?,?,?,?,?)""", (str(i), account, provider+"/history=1/web=0", time, receipts))
    assert usage.upgrade(root) == 4
    assert usage.upgrade(root) == 0
    data = c.get(DATA + "?month=2027-01").json()
    assert [(r["month"], r["calls"]) for r in data["by_month"]] == [("2027-01", 2),("2026-12", 2)]
    assert data["total"]["total_tokens"] == 1250 and data["by_model"][0]["model"] == "solar"
    assert c.get(DATA + "?month=2026-12").json()["by_model"][0]["model"] == "luna"


def test_config_issuer_and_invalid_rates(monkeypatch, tmp_path):
    uid = "0"*32
    identity = SimpleNamespace(issuer="기관 A", links={"private-subject":uid})
    assert usage.Settings(identity).orgs == {uid: "기관 A"}
    path = tmp_path / "config"
    monkeypatch.setenv("GALPI_USAGE_CONFIG", str(path))
    for data in ({"organizations":{"not-a-user":"잘못된 계정"}}, {"prices":{"luna":{"2026-11":{"input":False,"output":1}}}},
                 {"prices":{"solar":{"2026-11":{"input":-1,"output":1}}}}, {"unexpected":1}):
        path.write_text(json.dumps(data))
        with pytest.raises(ValueError, match="invalid_GALPI_USAGE_CONFIG"):
            usage.Settings()


def test_studio_and_restricted_adapter_use_the_same_account(browsers, site, monkeypatch, tmp_path):
    from galpi.models import LUNA as luna, SOLAR as solar
    from galpi.website import Site, private_models
    from tests.galpi.test_models import wire
    from tests.galpi.test_skill_creation import completed, request

    monkeypatch.delenv("CHATNEXT_PREVIEW_EXAMPLES")
    ink = Model("inkling", "Inkling 2 Small", "OpenRouter", "fixture/inkling", accounts=frozenset({EMAIL}))
    extra = wire(ink.destination)
    attach(extra, dict(input_tokens=10, output_tokens=5, cost_source="provider_reported", cost_usd=0.00005))
    first, second = site.models
    attach(first, LUNA_USAGE)
    work = private_models(tmp_path / "multi", [(luna, first), (solar, second), (ink, extra)])
    c = browsers(Site.members(site.web.legacy, work, site.web.archive))
    uid = admin(c, monkeypatch)
    completed(c, request(text="검토 절차를 만드는 합성 입력입니다."))
    say(c, _thread(c), "inkling", "허가한 모델 사용")
    data = c.get(DATA).json()
    assert {item["model"] for item in data["details"]} == {"luna", "inkling"}
    assert set(data["users"]) == {uid}
    assert data["total"]["reported"] == 1 and data["total"]["calls"] == 2
    assert Decimal(data["total"]["cost_usd"]) == Decimal("0.0002795")
    assert "합성 입력" not in str(data)


def test_statistics_failure_does_not_resend_or_discard_an_answer(browsers, site, monkeypatch):
    c = browsers()
    admin(c, monkeypatch)
    with c.web.db() as db:
        db.execute("DROP TABLE galpi_model_usage")
    say(c, _thread(c), "luna", "합성 질문")
    assert len(site.models[0].inputs) == 1
    assert c.get(DATA).status_code == 503
    assert any(row[2] == "model.usage.write" and row[3] == 503 for row in c.web.ops.q.queue)


def test_checkout_outage_defers_only_unattempted_usage(browsers, site, monkeypatch):
    from galpi.backend.postgres import StorageUnavailable

    c = browsers()
    uid = admin(c, monkeypatch)
    meter = usage.ModelUsage(c.web.usage.store)
    owner = "@account-"+uid
    month = "2024-12"
    stamp = datetime(2024, 12, 31, 23, tzinfo=usage.KST).timestamp()
    original = meter.store.db

    @contextmanager
    def disconnected():
        raise StorageUnavailable("postgres_unavailable")
        yield

    @contextmanager
    def ambiguous():
        with original() as db:
            yield db
        raise StorageUnavailable("postgres_unavailable")

    def total():
        return c.get(DATA, params={"month":month}).json()["total"]["calls"]

    with monkeypatch.context() as m:
        m.setattr(meter.store, "db", disconnected)
        meter.record(owner, site.models[0], LUNA_USAGE, None, stamp=stamp)
        meter.flush_pending()
    assert total() == 0
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(lambda _: meter.flush_pending(), range(8)))
    assert total() == 2
    with monkeypatch.context() as m:
        m.setattr(meter.store, "db", ambiguous)
        meter.record(owner, site.models[0], LUNA_USAGE, stamp=stamp)
    meter.flush_pending()
    assert total() == 3
    with monkeypatch.context() as m:
        m.setattr(meter.store, "db", disconnected)
        meter.record(owner, site.models[0], LUNA_USAGE, stamp=stamp)
        m.setattr(meter.store, "db", ambiguous)
        meter.flush_pending()
    meter.flush_pending()
    assert total() == 4
    assert not site.models[0].inputs

    # A full buffer is observable and does not replace an earlier batch.
    from queue import Queue
    meter._pending = Queue(maxsize=1)
    with monkeypatch.context() as m:
        m.setattr(meter.store, "db", disconnected)
        meter.record(owner, site.models[0], LUNA_USAGE, stamp=stamp)
        failures = sum(row[2:4] == ("model.usage.write", 503) for row in c.web.ops.q.queue)
        meter.record(owner, site.models[0], None, None, stamp=stamp)
    meter.flush_pending()
    assert total() == 5
    assert sum(row[2:4] == ("model.usage.write", 503) for row in c.web.ops.q.queue) == failures+1


def test_disabled_operations_collect_nothing(browsers, site, monkeypatch):
    from galpi.website import Site

    monkeypatch.setenv("GALPI_OPS", "0")
    app = Site.members(site.web.legacy, site.web.work, site.web.archive)
    c = browsers(app)
    admin(c, monkeypatch)
    say(c, _thread(c), "luna", "합성 질문")
    assert c.get(DATA).status_code == 403
    with app.db() as db:
        assert not db.execute("SELECT 1 FROM galpi_model_usage").fetchone()
