"""Admin approval and closed-network export of aggregate-only field choices."""
import json
from pathlib import Path

import pytest

from galpi.connector_config import Configuration
from galpi.connector_dashboard import CSP, dashboard
from galpi.connector_network import NetworkPolicy
from galpi.connector_operations import InvalidInput, validate
from tests.galpi.test_connector_dashboard import example, screen

ENDPOINT = "https://stats.example.org/observations"
STATS = dict(subject="office.name", period="year", value="count", total="meta.total",
             page="pageNo", page_size="limit", source="@.meta.agency", fixed_unit="건")


def config(mcp=False):
    place = "argument" if mcp else "query"
    inputs = [{"name":"pageNo", "in":place, "type":"integer", "required":False},
              {"name":"limit", "in":place, "type":"integer", "required":False, "default":100}]
    search = dict(name="lookup", endpoint=ENDPOINT, method="MCP" if mcp else "GET", inputs=inputs,
                  fields={"list":"rows", "body":"count"}, statistics=dict(STATS))
    if mcp:
        search["tool"] = "lookup"
    return dict(kind="mcp" if mcp else "openapi", name="기관 통계", endpoint=ENDPOINT,
                auth="none", audience="all", models=["luna"], read_only=True, operations=dict(search=search))


@pytest.mark.parametrize("mcp", [True, False])
def test_closed_manifest(mcp, tmp_path, monkeypatch):
    item = dict(config(mcp), key="reports")
    item["operations"]["search"]["statistics"].update(total="@.meta.total", value="$.count")
    path = tmp_path / "sources.json"
    path.write_text(json.dumps(dict(allow_public=False, routes=[dict(endpoint=ENDPOINT, ip="10.0.0.7")],
                                    connectors=[item])))
    path.chmod(0o600)
    monkeypatch.setenv("GALPI_CONNECTORS_MODE", "closed")
    monkeypatch.setenv("GALPI_CONNECTORS_FILE", str(path))
    settings = Configuration()
    settings.prepare(dict(models=["luna"], orgs=[], accounts=[]))
    saved, = settings.declarations.values()
    assert saved.item["operations"]["search"]["statistics"] == STATS


@pytest.mark.parametrize("change", [
    lambda op: op["fields"].pop("list"),
    lambda op: op["fields"].update(list="credentials.rows"),
    lambda op: op["statistics"].pop("total"),
    lambda op: op["statistics"].update(page="undeclared"),
    lambda op: op["statistics"].update(page_size="pageNo"),
    lambda op: op["statistics"].update(value="$.year"),
    lambda op: op["statistics"].update(unit="auth.token"),
    lambda op: op["statistics"].update(extra="forbidden"),
    lambda op: op["statistics"].update(fixed_unit={}),
    lambda op: op["inputs"][0].update(type="string"),
    lambda op: op["inputs"][0].update(choices=[1,2]),
    lambda op: op["inputs"][1].pop("default"),
    lambda op: op["inputs"][1].update(default=0),
])
def test_invalid_statistics(change):
    data = config()
    change(data["operations"]["search"])
    with pytest.raises(InvalidInput):
        validate(data, data, NetworkPolicy([], True, Path(".")))


def test_only_search_accepts_statistics():
    data = config()
    ops = data["operations"]
    ops["read"] = dict(ops["search"], id_input="pageNo")
    with pytest.raises(InvalidInput, match="검색 기능"):
        validate(data, data, NetworkPolicy([], True, Path(".")))


def test_operator_chooses_fields_from_sample_then_disables_aggregation():
    item = dict(config(), id="abc", revision=1)
    item["operations"]["search"].pop("statistics")
    data = dict(example(), items=[item])
    sample = dict(rows=[dict(office=dict(name="모범시"), year=2024, count=0)], meta=dict(total=1, agency="가상청"))

    def serve(route):
        if route.request.url != "https://admin.test/work/ops/connectors":
            return route.abort()
        if route.request.method == "GET":
            return route.fulfill(body=dashboard("1"*32, data), content_type="text/html; charset=utf-8",
                                 headers={"Content-Security-Policy":CSP})
        body = route.request.post_data_json
        if body["action"] == "test":
            return route.fulfill(json=dict(data, result=dict(id=item["id"], sample=sample)))
        item.update(body["config"], revision=item["revision"]+1)
        return route.fulfill(json=dict(data, result=dict(id=item["id"])))

    with screen(serve) as page:
        page.set_viewport_size(dict(width=390, height=840))
        page.click("#tester button[type=submit]")
        page.click("#edit-sample-search")
        page.check("#search-statistics")
        for key, path in [("subject","office.name"), ("period","year"), ("value","count"),
                          ("total","@.meta.total"), ("source","@.meta.agency")]:
            page.select_option("#search-destination", "stat-"+key)
            page.click(f'#search-candidates [data-path="{path}"] button')
        for key in ("page", "page_size", "fixed_unit"):
            page.fill("#stat-"+key, STATS[key])
        assert "모범시" in page.text_content("#search-preview")
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.click("#editor button[type=submit]")
        page.wait_for_selector("#modify")
        exported = json.loads(page.text_content("#exportSettings pre"))
        assert exported["operations"]["search"]["statistics"] == STATS
        assert "모범시" not in page.text_content("#exportSettings")
        assert "전체 집계" in page.text_content("#summary")
        item["supports_statistics"] = True
        page.reload()
        page.click("#modify")
        assert page.is_checked("#search-statistics") and page.input_value("#stat-total") == "meta.total"
        page.uncheck("#search-statistics")
        page.click("#editor button[type=submit]")
        page.wait_for_selector("#modify")
        assert "statistics" not in item["operations"]["search"]
        assert "전체 집계" not in page.text_content("#summary")
