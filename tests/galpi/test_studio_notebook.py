"""Private skill authoring via the authenticated routes. Synthetic data only."""
from galpi.backend.store import dump
from tests.galpi.test_account_continuity import say
from tests.galpi.test_accounts import SECOND, browsers, login, register
from tests.galpi.test_personal_skills import act, pin, upload
from tests.galpi.test_website import LUNA, SOLAR, _thread, site
from tests.galpi.test_writing import compose

PUBLIC = dict(title="인계 절차", description="작업을 인계할 때", prompt="- 처리 기한을 적습니다.")
SECRET = "PRIVATE_EVIDENCE_DO_NOT_SHARE"


def notebook(c, name, api=LUNA, **data):
    return c.post(api + "/onedit/studio-" + name, json=data)


def snapshot():
    rule = dict(text=PUBLIC["prompt"][2:], bullet=True, refs=["P1"], quotes={"P1": SECRET}, status="confirmed")
    draft = dict(title=PUBLIC["title"], description=PUBLIC["description"],
                 rules=[rule], sources={"P1": dict(type="direct", text=SECRET)})
    trial = dict(question="TRIAL_ONLY", attachments=[], compare=True)
    return dict(model="luna", trialModel="solar", request=SECRET, turns=[], materials=[], skills=[],
                draft=draft, trial=trial,
                previous=dict(**trial, answer=dict(chat="C1", id="T1")),
                result=dict(**trial, answer=dict(chat="C2", id="T2"), control=dict(chat="C3", id="T3")))


def checkpoint(c, state, key="new", revision=""):
    result = notebook(c, "checkpoint", key=key, revision=revision, snapshot=state)
    result.raise_for_status()
    return result.json()["revision"]


def test_checkpoint_survives_new_session_and_rejects_stale_edits(browsers, site):
    a, phone, b = browsers(), browsers(), browsers()
    password = register(a)
    register(b, SECOND)
    state = snapshot()
    first = checkpoint(a, state)
    login(phone, password)
    work = notebook(phone, "load", SOLAR, key="new")
    assert work.json()["snapshot"] == state and work.json()["revision"] == first
    assert "no-store" in work.headers["cache-control"]
    assert notebook(b, "load", key="new").json() == {"revision": ""}
    revised = state | {"request": "두 번째 입력"}
    second = checkpoint(phone, revised, revision=first)
    assert second != first
    assert notebook(a, "checkpoint", key="new", revision=first, snapshot=state).status_code == 409
    assert act(a, "save", studioRevision=first, **PUBLIC).status_code == 409
    assert act(a, "save", studioRevision=second, **(PUBLIC | {"prompt": "UNREVIEWED"})).status_code == 409
    assert not any(x["owned"] for x in act(a, "list").json()["items"])
    assert notebook(a, "load", key="new").json()["snapshot"] == revised


def test_publication_and_copy_never_disclose_private_proof(browsers, site):
    owner, recipient = browsers(), browsers()
    register(owner)
    register(recipient, SECOND)
    state = snapshot()
    version = checkpoint(owner, state)
    item = act(owner, "save", studioRevision=version, **PUBLIC, audience="people", emails=[SECOND]).json()
    key = item["key"]
    assert notebook(owner, "load", key="new").json() == {"revision": ""}
    work = notebook(owner, "load", SOLAR, key=key).json()
    assert work["saved"] == state
    assert notebook(recipient, "load", key=key).status_code == 403
    assert notebook(recipient, "checkpoint", key=key, revision=work["revision"], snapshot=state).status_code == 403
    seed = notebook(owner, "load", **pin(item))
    assert seed.json() == dict(PUBLIC, title=PUBLIC["title"]+" (사본)", tags=[], outputType="")
    assert notebook(recipient, "load", **pin(item)).status_code == 403
    assert notebook(owner, "load", **pin(item), audience="all").status_code == 422
    assert notebook(owner, "load", key=key, sha256="0"*64).status_code == 409
    assert notebook(owner, "load", key="new").json() == {"revision": ""}
    shared = act(recipient, "get", key=key).json()
    copied = act(recipient, "copy", **pin(shared)).json()
    assert notebook(recipient, "load", key=copied["key"]).json() == {"revision": ""}
    for skill in (shared, copied):
        assert skill["prompt"] == PUBLIC["prompt"]
        say(recipient, _thread(recipient), "luna", "인계서 작성", onedit=compose(**pin(skill)))
    public_payload = dump([item, shared, copied, act(recipient, "list").json(), site.models[0].inputs])
    assert PUBLIC["prompt"] in public_payload
    assert all(x not in public_payload for x in (SECRET, "TRIAL_ONLY", "studioRevision", "quotes", "confirmed"))
    updated = snapshot()
    updated["base"] = item["sha256"]
    updated["draft"]["sources"]["S1"] = dict(type="skill", **pin(item))
    updated["draft"]["rules"][0].update(refs=[], quotes={})
    revision = checkpoint(owner, updated, key, work["revision"])
    revised = act(owner, "save", **PUBLIC, **pin(item), studioRevision=revision).json()
    draft = notebook(owner, "load", key=key).json()["saved"]["draft"]
    assert draft["rules"][0]["refs"] == []
    assert draft["sources"]["S1"]["prior"] == PUBLIC
    assert "prior" not in act(recipient, "get", key=key).text
    assert act(owner, "delete", **pin(revised)).is_success
    assert notebook(owner, "load", key=key).status_code == 403


def test_checkpoint_rejects_embedded_messages_and_answers(browsers, site):
    c = browsers()
    register(c)
    for patch in (
        dict(turns=[dict(chat="C", id="T", role="request", answer=SECRET)]),
        dict(result=dict(control=dict(chat="C", id="T", answer=SECRET))),
        dict(previous=dict(answer=dict(chat="C", id="T", turn=SECRET))),
        dict(trial=dict(question="test", result=SECRET)),
    ):
        response = notebook(c, "checkpoint", key="new", revision="", snapshot=snapshot() | patch)
        assert response.status_code == 422
    assert notebook(c, "load", key="new").json() == {"revision": ""}


def test_excerpt_opens_only_matching_owner_passage_and_checks_deletion(browsers, site):
    a, b = browsers(), browsers()
    register(a)
    register(b, SECOND)
    text = "\n".join([f"OTHER_{n}" for n in range(203)] + ["검토  기한은    다음 영업일"])
    source = upload(a, "schedule.txt", text)
    query = dict(id=source, quote="검토 기한은 다음 영업일")
    result = notebook(a, "excerpt", **query).json()
    assert result["matched"] and len(result["rows"]) == 1
    row, = result["rows"]
    assert row["n"] > 200 and row["loc"] and "다음 영업일" in row["body"] and "OTHER_" not in row["body"]
    assert notebook(a, "excerpt", id=source, quote="기한은 이번 주").json() == dict(rows=[], matched=False)
    assert notebook(b, "excerpt", **query).status_code == 404
    for bad in (" ", "가" * 201, 9):
        assert notebook(a, "excerpt", id=source, quote=bad).status_code == 422
    a.delete(LUNA + "/files/" + source).raise_for_status()
    assert notebook(a, "excerpt", **query).status_code == 404


def test_press_starter_trial_and_private_skill(browsers, site):
    from tests.galpi.test_skill_creation import request, completed
    from tests.galpi.test_application import action
    c = browsers()
    register(c)
    model = site.models[0]
    item = next(i for i in c.post(LUNA+"/onedit/personal-list",json={}).json()["items"] if i.get("documentStyle")=="press")
    prompt = act(c, "get", key=item["key"]).json()["prompt"]
    spec = dict(documentStyle="press", prompt=prompt)
    state = snapshot()
    state.update(market=dict(documentStyle="press"), draft=dict(
        rules=[dict(text=line) for line in prompt.splitlines()], sources={}))
    version = checkpoint(c, state)
    model.replies = ["## 제목\n\n시험"]
    payload = request(text="소식 발표")
    payload["onedit"] = compose(studio="test", **spec)
    assert completed(c, payload)["receipts"][-1]["writingSkill"]["style"] == "press"
    saved = act(c,"save",studioRevision=version,title="새 소식",description="새 정책을 발표할 때",**spec)
    saved.raise_for_status()
    skill = saved.json()
    assert skill["documentStyle"] == "press"
    for auto in (False, True):
        chat = _thread(c)
        model.replies = ([action("writing_method","pick",method=skill["key"])] if auto else []) + ["## 제목\n\n완성"]
        opts = dict(writing_mode="auto") if auto else dict(onedit=compose(**pin(skill)))
        say(c, chat, "luna", "소식 발표", **opts)
        result = c.get(chat).json()["turns"][-1]
        assert result["answer"] == "## 제목\n\n완성"
        assert result["receipts"][-1]["writingSkill"]["style"] == "press"
        assert "핵심 메시지" in str(model.inputs[-1])


def test_report_starter_trial_manual_auto_and_revision(browsers, site):
    from tests.galpi.test_skill_creation import request, completed
    from tests.galpi.test_application import action
    from galpi.writing.profiles import REPORT_DRAFT, POLICY_SHAPE, FINISH
    c=browsers()
    register(c)
    model=site.models[0]
    item = next(i for i in c.post(LUNA+"/onedit/personal-list",json={}).json()["items"] if i.get("documentStyle")=="public-report")
    prompt = act(c, "get", key=item["key"]).json()["prompt"]
    spec=dict(documentStyle="public-report",prompt=prompt)
    state=snapshot()
    state.update(market=dict(documentStyle="public-report"),draft=dict(
        rules=[dict(text=line) for line in prompt.splitlines()],sources={}))
    version=checkpoint(c,state)
    question="나의 보고서로 한 쪽 개선안을 작성해 줘."
    draft="## 운영 개선\n\n현장 대기시간 단축을 위해 예약 시간을 조정한다."
    final="## 운영 개선\n\n○ **(예약)** 대기시간 단축을 위해 예약 시간 조정"
    def verify(t):
        assert t["answer"]==final and t["initialDraft"]==draft
        import json
        inputs=model.inputs[-2]
        outputs=[json.loads(i["output"])["guidance"] for i in inputs if i.get("type")=="function_call_output"]
        assert (outputs[-1] if outputs else inputs[-1]["content"][-2]["text"]) == REPORT_DRAFT
        assert model.inputs[-1][-1]["content"] == FINISH+"\n"+POLICY_SHAPE
        assert t["receipts"][-1]["writingSkill"]["style"]=="public-report"
    model.replies=[draft,final]
    payload=request(text=question)
    payload["onedit"]=compose(studio="test",**spec)
    verify(completed(c,payload))
    saved=act(c,"save",studioRevision=version,title="나의 보고서",description="보고서 작성",**spec)
    saved.raise_for_status()
    skill=saved.json()
    assert skill["documentStyle"]=="public-report"
    for auto in (False, True):
        chat=_thread(c)
        model.replies=([action("writing_method","pick",method=skill["key"])] if auto else [])+[draft,final]
        opts=dict(writing_mode="auto") if auto else dict(onedit=compose(**pin(skill)))
        say(c,chat,"luna",question,**opts)
        verify(c.get(chat).json()["turns"][-1])
    model.replies=["변경 제목"]
    say(c,chat,"luna","제목만 수정해 줘",onedit=compose(**pin(skill)))
    result=c.get(chat).json()["turns"][-1]
    assert result["answer"]=="변경 제목" and not result.get("initialDraft")


def test_spoken_length_hint_matches_manual_and_auto(browsers, site):
    import json
    from tests.galpi.test_application import action

    c = browsers()
    register(c)
    model = site.models[0]
    items = c.post(LUNA + "/onedit/personal-list", json={}).json()["items"]
    skill = next(i for i in items if i.get("documentStyle") == "spoken")
    guides = []
    for auto in (False, True):
        chat = _thread(c)
        model.replies = ([action("writing_method", "pick", method=skill["key"])] if auto else []) + ["감사합니다."]
        opts = dict(writing_mode="auto") if auto else dict(onedit=compose(**pin(skill)))
        say(c, chat, "luna", "2분 축사를 써 줘", **opts)
        turn = c.get(chat).json()["turns"][-1]
        proof = turn["receipts"][-1]["writingSkill"]
        assert proof["selection"] == ("auto" if auto else "manual")
        assert proof["speechTarget"] == 120 and proof["key"] == skill["key"]
        inputs = model.inputs[-1]
        if auto:
            output, = (i["output"] for i in inputs if i.get("type") == "function_call_output")
            guide = json.loads(output)["guidance"]
        else:
            guide = inputs[-1]["content"][-2]["text"]
        assert guide.count("공백 포함 약 500~550자") == 1
        guides.append(guide)
    assert guides[0] == guides[1]
