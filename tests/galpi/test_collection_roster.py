import json

from galpi.collection_roster import suggest
from tests.galpi.test_collection import JOBS, manager, browsers, site, start
from tests.galpi.test_collection_review import form
from tests.galpi.test_accounts import register, SECOND
from tests.galpi.test_collection_plan import prepare, fields


def test_document_and_table():
    names = ["기관" + str(i) for i in range(47)]
    rows = [("번호", "기관명", "담당자", "이메일")] + [
        (str(i), name, "담당", f"a{i}@example.org") for i, name in enumerate(names)]
    result = suggest(form(rows=rows))
    assert [r["name"] for r in result] == names
    assert result == suggest("\r\n".join("\t".join(row) for row in rows))
    assert result[-1]["email"] == "a46@example.org"
    assert suggest(form(title="수신자 참조", rows=[("이름", "건수"), ("담당", "2")])) == []
    assert [r["name"] for r in suggest(form(title="수 신 : 가람시, 누리군", rows=[("교육", "2")]))] == ["가람시","누리군"]


def test_repeat(manager, browsers):
    other = browsers()
    register(other, SECOND)
    board = start(manager).json()
    job = board["id"]
    path = JOBS + "/" + job + "/roster"
    assert other.get(path).status_code == 404
    names = manager.get(path).json()["names"]
    assert names == ["가람시", "누리군", "다온구"]
    contacts = {"가람시":["a@example.org"]}
    data = dict(previous=job, names=json.dumps(names), title="다음 회차", deadline="2028-01-01",
                requestId="next", contacts=json.dumps(contacts))
    assert other.post(JOBS, data=data).status_code == 404
    new = manager.post(JOBS, data=data).json()
    assert new["id"] != job and new["applied"] == 0
    assert manager.post(JOBS, data=data).json()["id"] == new["id"]
    assert manager.get(JOBS+"/"+new["id"]+"/roster").json()["contacts"] == contacts
    for before, after in zip(board["targets"], new["targets"], strict=True):
        assert before["doc"] != after["doc"] and before["token"] != after["token"]
    assert manager.get(JOBS+"/"+job).json() == board
    assert manager.post(JOBS+"/roster",files={"file":("bad.hwpx", b"bad")}).status_code==422


def test_roster_handoff():
    row = dict(question="지난 취합에서 가람시 제외", attachments="[]", created=1, id="t")
    prior = prepare(fields(roster_source="previous", names=["가람시"], roster_change="remove"), row, None, None)
    assert prior["excluded"] == ["가람시"] and not prior["names"]
    follow = prepare(fields(continue_plan=True, roster_change="add", names=["나군"]),
                     dict(row,question="나군 추가"), prior, None)
    assert follow["rosterSource"] == "previous" and follow["names"] == ["나군"]


def test_commas_and_contact_columns():
    assert [r["name"] for r in suggest("가람시, 누리군; 다온구")] == ["가람시", "누리군", "다온구"]
    assert suggest("부서명\t담당자\t기관명\t메일\n담당팀\t홍길동\t가람시\tcity@example.org") == [
        {"name":"가람시","email":"city@example.org"}]
    assert suggest(form()) == []
