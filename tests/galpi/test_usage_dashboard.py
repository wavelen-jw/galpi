from html import escape
from urllib.parse import urlencode

from galpi.ops_log import STYLE
from galpi.usage_dashboard import dashboard


USER = "a" * 32
ORG = '기관 A & B "본부"'
MONTH = "2026-12"


def report(**changes):
    total = dict(calls=3, input_tokens=1234, cached_tokens=300, output_tokens=30,
                 reasoning_tokens=2, total_tokens=1264, missing_usage=1, unpriced=1,
                 reported=1, cost_usd="0.000012300")
    total.update(changes)
    return dict(month=MONTH, months=[MONTH, "2026-11"], user=USER, users={USER: "</option><script>test</script>"},
                org=ORG, orgs=[ORG], model="luna", models={"luna": "GPT-6 Luna"}, total=total,
                by_month=[dict(total, month="2026-11")], by_model=[dict(total, model="luna")],
                by_org=[dict(total, org=ORG)], by_user=[dict(total, user=USER, org=ORG)],
                details=[dict(total, user=USER, org=ORG, model="luna")])


def test_usage_filters_links_and_escaping():
    page = dashboard(report())
    assert f"<style>{STYLE}</style>" in page
    assert "<script>" not in page and "&lt;script&gt;" in page
    assert f'<option value="{escape(ORG)}" selected>' in page
    url = escape(urlencode(dict(month=MONTH, org=ORG, user=USER, model="luna")))
    assert f'href="/work/ops/usage/data?{url}"' in page
    prior = url.replace(MONTH, "2026-11")
    assert f'href="?{prior}"' in page
    for title in ("모델별 사용량", "기관별 사용량", "사용자별 사용량", "사용자별 모델 상세", "월별 사용량"):
        assert title in page
    for text in ("1,234", "1,264", "캐시 읽기 300", "추론 2", "토큰 미보고 1건", "미산정 1건",
                 "공급자 보고액 1건", "단가로 추정한 금액 1건", "&lt;$0.0001"):
        assert text in page


def test_exchange_is_display_only_and_preserved_when_filtering(monkeypatch):
    monkeypatch.delenv("GALPI_USD_KRW", raising=False)
    monkeypatch.delenv("GALPI_USD_KRW_DATE", raising=False)
    data = report(cost_usd="1.04806662")
    assert "원화 환산 기준 미설정" in dashboard(data)
    params = dict(rate="1400", rate_date="2026-12-29")
    page = dashboard(data, params)
    assert "2026-12-29 기준 1달러당 1,400원" in page
    assert page.count("약 1,467원") == 6 and "$1.0481" in page
    assert "rate=1400&amp;rate_date=2026-12-29" in page
    assert "rate" not in page.split("usage/data?")[1].split('"')[0]
    assert data["total"]["cost_usd"] == "1.04806662"
    monkeypatch.setenv("GALPI_USD_KRW", "1280.5")
    monkeypatch.setenv("GALPI_USD_KRW_DATE", "2026-12-28")
    assert "1원 미만" in dashboard(report())
    for bad in (dict(rate="nan"), dict(rate="1e-99999999"), dict(rate='"><script>'),
                dict(rate_date="invalid"), dict(rate="-1")):
        page = dashboard(data, params | bad)
        assert "모두 확인해 주세요" in page and "<script>" not in page and "약 1," not in page


def test_no_usage_versus_unpriced_versus_zero_cost():
    data = report(calls=0, cost_usd=None)
    for key in ("by_user", "by_org", "by_model", "by_month", "details"):
        data[key] = []
    assert "조회된 모델 호출이 없습니다" in dashboard(data)
    page = dashboard(report(unpriced=3, reported=0, cost_usd=None))
    assert "미산정" in page and "$0" not in page
    assert "$0.00" in dashboard(report(cost_usd="0"))
    assert "&lt;$0.0001" in dashboard(report(cost_usd="0.000000001"))
    assert "&lt;$0.0001" in dashboard(report(cost_usd="0.000012999999999999"))


def test_configured_monthly_rates_and_cost_sources():
    data = report()
    data["models"].update(solar="Solar", other="다른 모델")
    data["rates"] = {"solar": {"input": "0.1", "cached_input": "0.035", "output": "1"}}
    page = dashboard(data)
    assert "요금 기준 · 100만 토큰당 USD" in page
    assert "공급자 보고액 · 모델 기본 단가 추정액" in page
    assert '<td>Solar</td><td data-label="일반 입력">$0.10</td>' in page
    assert 'data-label="캐시 읽기">$0.035' in page and 'data-label="출력">$1.00' in page
    assert "장문 단가" not in page and "캐시 쓰기 12시간" not in page
    assert "단가 미설정" in page


def test_long_rates_and_cache_writes_are_input_details():
    data = report(cache_write_tokens=180)
    data["rates"] = {"luna": dict(input="2", cached_input="0.2", output="8", write_30m="2.5", write_12h="4")}
    data["long_rates"] = {"luna": dict(input="4", cached_input="0.4", output="12", write_30m="5", write_12h="8")}
    page = dashboard(data)
    assert "캐시를 포함한 입력이 272,000토큰을 넘으면" in page
    assert "해당 호출의 모든 입력과 출력에 장문 단가" in page
    normal, long = page.split("GPT-6 Luna<small>장문</small>")
    assert 'GPT-6 Luna<small>기본</small>' in normal
    assert 'data-label="캐시 쓰기 30분">$2.50' in normal and 'data-label="캐시 쓰기 12시간">$4.00' in normal
    assert 'data-label="캐시 쓰기 30분">$5.00' in long and 'data-label="캐시 쓰기 12시간">$8.00' in long
    assert "입력 토큰<strong>1,234</strong>캐시 읽기 300<br>캐시 쓰기 180" in page
    assert '<td data-label="입력 토큰">1,234<small>캐시 읽기 300<br>캐시 쓰기 180</small>' in page
