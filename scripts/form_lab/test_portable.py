from io import BytesIO
import json
import os
import subprocess
import sys
from zipfile import ZipFile

from fastapi import HTTPException
import pytest

from . import bundle
from galpi import form_portable as portable
from galpi import form_writer as drafting
from .fixtures import line, package


def test_worker_only_round_trip(tmp_path):
    # Run the same trimmed modules as the browser. Server imports can hide missing dependencies.
    with ZipFile(BytesIO(bundle.archive())) as z:
        z.extractall(tmp_path)
    (tmp_path/"test.hwpx").write_bytes(package(line("원문제목",1)+line("지울 내용입니다.")))
    subprocess.run([sys.executable,"-c", """
import json, base64
from pathlib import Path
from scripts.form_lab import local_document as job
from galpi import form_portable as portable

handle=json.loads(job.open_source(Path("test.hwpx").read_bytes()))["handle"]
stamp=job._source[2]
mapping=dict(handle=handle,sha256=stamp,slots={"P0_0":"제목","P0_1":"비우기"},labTrim=True)
review=job._run("export",json.dumps(dict(mapping=mapping,title="나의 문서",press=False)))
assert not review["fixed"]
assert handle not in review["file"] and stamp not in review["file"]
new=job._import(review["file"].encode())
assert new["handle"]!=handle and new["mapping"]["labTrim"]
raw=job._source[1]
assert "원문제목" not in portable.reference(raw)["text"]
assert "지울 내용" not in portable.reference(raw)["text"]
result=job._run("fill",json.dumps(dict(mapping=new["mapping"],text="## 새 제목",inputs={"제목":"새 제목"})))
assert "새 제목" in portable.reference(base64.b64decode(result["file"]))["text"]
"""],cwd=tmp_path,env={**os.environ,"PYTHONPATH":str(tmp_path)},check=True)


def test_reject_foreign_settings_and_contacts():
    data=dict(format=portable.FORMAT,title="빈 서식",press=True,layout={"handle":"other"},document="")
    with pytest.raises(HTTPException):
        portable.unpack(json.dumps(data).encode())
    with pytest.raises(HTTPException) as err:
        portable.prepare(b"",{},"연락처 test@example.com",False)
    assert err.value.detail=="editor_shared_form_private"


@pytest.mark.parametrize("change",[
    {"consent":False},{"fields":["예산"]*2},{"request":"test@example.com"},
    {"source":"가"*12001},{"model":"other"},{"fields":[]},
])
def test_draft_limits(change):
    packet=dict(request="계획안",fields=["예산"],source="",consent=True)
    with pytest.raises(HTTPException):
        drafting.validate({**packet,**change})


def test_grounded_quotes_and_indices():
    packet=drafting.validate(dict(request="",fields=["기간","장소"],source="3일간 진행합니다.",consent=True))
    good=dict(name="기간",value="3일",lines=[1])
    assert drafting.grounded(packet,dict(fields=[good,good,{**good,"name":"임의"},
        {**good,"name":"장소","lines":[1,2]}]))==dict(fields=[dict(index=0,value="3일",lines=[1],quote="3일간 진행합니다.")])


def test_multiple_evidence_lines_are_exact_and_blank_lines_keep_offsets():
    packet=dict(fields=["기간"],source="시작 3일\n\n마감 6일")
    rows=[dict(name="기간",value="3~6일",lines=[3,1,3])]
    assert drafting.grounded(packet,{"fields":rows})["fields"][0]["lines"]==[1,3]
    for invalid in ([],[2],[0],[True],[1,4]):
        rows[0]["lines"]=invalid
        assert drafting.grounded(packet,{"fields":rows})=={"fields":[]}

def test_omitted_or_reordered_fields_never_shift_other_cells():
    packet=dict(fields=["성과목표", "현황 1행", "변경 1행", "소요예산", "추진일정"],source="3월\n1억 원")
    rows=[dict(name="추진일정",lines=[1],value="3월"),
          dict(name="현황",lines=[2],value="행 번호 누락"),
          dict(name="소요예산",lines=[2],value="1억 원")]
    assert [(r["index"],r["value"]) for r in drafting.grounded(packet,{"fields":rows})["fields"]]==[(4,"3월"),(3,"1억 원")]
