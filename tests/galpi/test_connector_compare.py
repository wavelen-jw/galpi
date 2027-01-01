"""Local comparison reads only approved, same-turn observations and aggregates."""
import pytest

from galpi.connector_compare import compare
from galpi.connector_table_analysis import analyze
from galpi.connector_table_regions import PROVINCE_GROUP


def table(body, group=PROVINCE_GROUP, numeric="수량"):
    raw = ("시도,수량,기준일\n"+body).encode()
    metrics = {}
    analyze(raw, "csv", dict(group_by=group, numeric_column=numeric), lambda: None, metrics=metrics)
    return "public-data", dict(analysis_metrics=metrics)


def population(*records):
    return "kosis-data", dict(statistics=dict(rows=[["KOSIS", indicator, area, date, value, unit, "1"]
                                                     for area, date, value, unit, indicator in records]))


FIRST = table("서울,1.1,2024-05-11\n서울시,2.2,2024-05-11\n부산,7,2024-05-11\n경남,0,2024-05-11")
SECOND = table("서울특별시,3,2024-05-11\n부산시,9,2024-05-11\n제주,2,2024-05-11")
SEOUL = ("서울특별시", "202412", "30000", "명", "계")
PARAMS = dict(left="S1", right="S2", measure="rows", scale=None)


def test_group_intersection_is_not_zero_filled_and_uses_exact_decimals():
    hits = {"S1":FIRST, "S2":SECOND}
    result = compare(hits, PARAMS)
    assert result["sources"] == ["S1", "S2"]
    assert result["rows"] == [["부산광역시", "1", "1", "0"], ["서울특별시", "2", "1", "1"]]
    assert compare(hits, dict(PARAMS, measure="sum"))["rows"][-1][1:] == ["3.3", "3", "0.3"]
    assert "2024-05-11" in str(result["notes"])
    with pytest.raises(ValueError):
        compare({"S1":FIRST, "S2":table("서울,1,2024-05-11", group=None)}, PARAMS)
    with pytest.raises(ValueError):
        compare({"S1":FIRST, "S2":table("서울,,2024-05-11")}, dict(PARAMS, measure="sum"))


def test_population_per_scale_and_mapping():
    hits = {"S1":FIRST, "S2":population(SEOUL, ("부산", "202412","3200","명","계"))}
    result = compare(hits, dict(PARAMS, scale=10000))
    assert result["rows"] == [["부산광역시","1","3200","3.125"], ["서울특별시","2","30000","0.6667"]]
    assert "202412" in result["notes"][1] and "10000" in result["formula"]


@pytest.mark.parametrize("region,period,value,unit,indicator", [
    ("서울", "202412","1","명","계"), ("서울 종로구","202412","1","명","계"),
    ("부산","202312","300","명","계"), ("부산","202412","0","명","계"),
    ("부산","202412","3","천명","계"), ("부산","202412","300","명","남자"),
    ("부산","202412","-1","명","계"),
])
def test_ambiguous_denominators_fail_closed(region, period, value, unit, indicator):
    with pytest.raises(ValueError):
        compare({"S1":FIRST, "S2":population(SEOUL, (region, period, value, unit, indicator))},
                dict(PARAMS, scale=10000))


@pytest.mark.parametrize("invalid", [
    {"scale":True}, {"scale":100000000}, {"left":"S2"}, {"measure":"expression"}, {"url":"https://example.org"},
])
def test_no_external_inputs_or_private_rows(invalid):
    with pytest.raises(ValueError):
        compare({"S1":FIRST, "S2":population(SEOUL)}, PARAMS | invalid)
    with pytest.raises(KeyError):
        compare({"S1":FIRST}, PARAMS)
