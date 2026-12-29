"""The example is a normal market skill. Exercise real account routes with synthetic replies."""
import json
from pathlib import Path
from runpy import run_path

import pytest

import galpi
from galpi.backend.edit_guidance import COMMON_INSTRUCTIONS
from galpi.backend.runtime import Luna
from galpi.core.inkling import Inkling
from galpi.core.solar import _Provider as SolarProvider
from galpi.models import LUNA, SOLAR, Model
from galpi.website import private_models
from tests.core.test_app import Recorder
from tests.galpi import test_website
from tests.galpi.test_account_continuity import say
from tests.galpi.test_accounts import EMAIL, SECOND, browsers
from tests.galpi.test_application import action, result
from tests.galpi.test_gemma import editor
from tests.galpi.test_personal_skills import act, pin
from tests.galpi.test_skill_creation import completed, request
from tests.galpi.test_skill_selection import capture
from tests.galpi.test_studio_notebook import checkpoint, notebook
from tests.galpi.test_tool_market import find, four, market, publish
from tests.galpi.test_website import _thread, site, LUNA as API
from tests.galpi.test_writing import compose

EXAMPLES = Path(galpi.__file__).resolve().parents[1] / "examples"
QUESTION = "교육 참석자 명단을 3월 5일까지 제출해 달라는 협조 요청 공문을 써 줘."
ANSWER = "수신: 새봄구청장\n## 교육 참석자 명단 제출 요청\n\n교육 참석자 명단을 3월 5일까지 제출하여 주시기 바랍니다.  끝."


@pytest.fixture(autouse=True)
def recorders(monkeypatch):
    writers, edits = {}, []
    providers = {"luna": Luna, "solar": SolarProvider, "inkling": Inkling}
    stream = Recorder.stream

    async def check_limit(self, inputs, tools, final, cap):
        assert cap == 32_768
        async for event in stream(self, inputs, tools, final, cap):
            yield event

    monkeypatch.setattr(Recorder, "stream", check_limit)
    ink = Model("inkling", "Inkling", "OpenRouter", "fixture/inkling",
                scoped_writing=True, accounts=frozenset({EMAIL, SECOND}))

    def private(root, first, second):
        bindings = []
        for spec, model in zip((LUNA, SOLAR, ink), (first, second, Recorder())):
            model.key = spec.destination + ("fixture" if spec.destination.endswith("/") else "")
            model.instructions = COMMON_INSTRUCTIONS
            model.output_cap = providers[spec.id].capabilities.output
            writers[spec.id] = model
            bindings.append((spec, model))
        return private_models(root, bindings, editor=editor(edits))

    monkeypatch.setattr(test_website, "private", private)
    yield writers
    assert not edits


def form(c, example, *args):
    builder = run_path(str(example / "build_template.py"))
    raw = builder["build"](*args)
    source = c.post(API + "/files", content=raw, headers={"x-filename": example.name + ".hwpx"}).json()["id"]
    handle = call(c, "template-add", source=source, method="document", workspace="").json()["handle"]
    layout = dict(builder["mapping"](raw), handle=handle)
    scan = call(c, "template-scan", handle=handle).json()
    assert layout["sha256"] == scan["sha256"]
    assert layout["slots"].keys() <= {slot["id"] for slot in scan["items"]}
    return layout


def call(c, op, **values):
    return c.post(API + "/onedit/" + op, json=values)


def save(c, spec, layout):
    draft = dict(title=spec["title"], description=spec["description"], sources={},
                 rules=[dict(text=line, refs=[]) for line in spec["prompt"].splitlines()])
    fields = {k: spec[k] for k in ("outputType", "tags")}
    state = dict(model="luna", trialModel="luna", request="", turns=[], materials=[], skills=[],
                 draft=draft, market=fields, layoutMap=layout,
                 trial=dict(question=QUESTION, attachments=[], compare=False))
    revision = checkpoint(c, state)
    response = act(c, "save", studioRevision=revision, **spec)
    response.raise_for_status()
    item = response.json()
    saved = notebook(c, "load", key=item["key"]).json()["saved"]
    assert saved["layoutMap"] == layout
    assert call(c, "templates", workspace="").json()[0]["bindings"][item["key"]] == layout
    assert act(c, "get", key=item["key"]).json()["prompt"] == spec["prompt"]
    return item


@pytest.mark.parametrize("example_name,args,question,answer", [
    ("official-letter", ("해  솔  시", "해 솔 시 장"), QUESTION, ANSWER),
    ("assembly-qa", (), "국회 예산심사 예상질의와 답변을 작성해 줘.",
     "| 질문요지 | 답변요지 |\n|---|---|\n| 증액 사유는? | ▪ 신청 증가에 따른 것입니다. |"),
    ("meeting-results", (), "회의자료와 녹취록으로 회의결과를 정리해 줘.",
     "## 운영회의 결과\n### 회의 개요\n3월 5일\n### 논의 결과\n개방 보류\n### 후속 조치\n별도 후속 조치 없음"),
], ids=["official-letter", "assembly-qa", "meeting-results"])
def test_market_skill_lifecycle_and_profile_isolation(four, recorders, example_name, args, question, answer):
    example = EXAMPLES / example_name
    owner, reader, outside, _ = four
    spec = json.loads((example / "skill.json").read_text())
    assert all(x["title"] != spec["title"] for x in act(owner, "list").json()["items"])
    existing = act(reader, "save", title=spec["title"], prompt="기존 개인 문안은 그대로").json()
    layout = form(owner, example, *args)
    payload = request(text=question)
    payload["onedit"] = compose(studio="test", prompt=spec["prompt"])
    recorders["luna"].replies = [answer]
    trial = completed(owner, payload)
    assert trial["answer"] == answer and sum("usage" in r for r in trial["receipts"]) == 1
    assert len(recorders["luna"].inputs) == 1
    item = save(owner, spec, layout)
    key = item["key"]
    assert item["audience"] == "private" and not find(reader, key)
    publish(owner, find(owner, key), field="보고서·문서작성", tags=spec["tags"], example=question)
    assert not find(outside, key) and not find(reader, key)["installed"]
    market(reader, "skillRegistration", find(reader, key), enabled=True)
    assert find(reader, key)["installed"]
    market(reader, "skillAutomatic", find(reader, key), enabled=True)
    installed = act(reader, "get", key=key).json()
    assert installed["prompt"] == spec["prompt"] and installed["automatic"]
    assert layout["handle"] not in str(installed)
    assert notebook(reader, "load", key=key).status_code == 403
    assert call(reader, "template-scan", handle=layout["handle"]).status_code == 409
    assert call(reader, "templates", workspace="").json() == []
    assert act(reader, "get", key=existing["key"]).json()["prompt"] == existing["prompt"]

    for name, writer in recorders.items():
        menus = capture(writer)
        for mode in ("manual", "auto", "ordinary"):
            counts = {k: len(model.inputs) for k, model in recorders.items()}
            path = _thread(reader, "/work/" + name + "/api")
            message = "1시간은 몇 분이야?" if mode == "ordinary" else question
            opts = dict(onedit=compose(**pin(installed))) if mode == "manual" else dict(writing_mode="auto")
            expected = "60분입니다." if mode == "ordinary" else answer
            writer.replies = ([action("writing_method", "pick", method=key)] if mode == "auto" else []) + [expected]
            say(reader, path, name, message, **opts)
            current = reader.get(path).json()["turns"][-1]
            calls = 2 if mode == "auto" else 1
            assert current["answer"] == expected and current["model"] == name
            assert sum("usage" in r for r in current["receipts"]) == calls and not current.get("initialDraft")
            assert all(len(model.inputs) == counts[k] + (calls if k == name else 0) for k, model in recorders.items())
            proof = current["receipts"][-1].get("writingSkill", {})
            if mode == "ordinary":
                assert not proof and spec["prompt"].splitlines()[0] not in str(writer.inputs[-1])
            else:
                assert proof["selection"] == mode and proof["key"] == key
                if mode == "auto":
                    assert key in menus[-2]["parameters"]["properties"]["method"]["enum"]
                    guide = result(writer, "pick")["guidance"]
                else:
                    guide = writer.inputs[-1][-1]["content"][-2]["text"]
                assert spec["prompt"] in guide and "해솔시" not in guide and "기존 개인 문안" not in guide
            print(name, mode, "provider calls", calls, "writer calls", int(mode != "ordinary"), "editor calls 0")

    market(reader, "skillAutomatic", find(reader, key), enabled=False)
    assert find(reader, key)["installed"] and not find(reader, key)["automatic"]
    market(reader, "skillRegistration", find(reader, key), enabled=False)
    assert not find(reader, key)["installed"] and find(owner, key)["installed"]
    market(reader, "skillRegistration", find(reader, key), enabled=True)
    assert find(reader, key)["installed"] and not find(reader, key)["automatic"]
    assert act(reader, "get", key=existing["key"]).json()["sha256"] == existing["sha256"]
    assert notebook(owner, "load", key=key).json()["saved"]["layoutMap"] == layout
