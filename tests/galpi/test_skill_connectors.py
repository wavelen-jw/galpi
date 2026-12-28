"""End-to-end member skills with synthetic source results. No provider or external traffic."""
import pytest

from galpi.backend.store import dump
from tests.galpi.test_account_continuity import say
from tests.galpi.test_accounts import SECOND, browsers, register
from tests.galpi.test_application import action, result
from tests.galpi.test_connector_admin import FIRST, operator, post
from tests.galpi.test_connector_use import setup, user
from tests.galpi.test_personal_skills import global_skill_sharing, act, pin
from tests.galpi.test_skill_creation import RUN, completed, request
from tests.galpi.test_skill_selection import capture
from tests.galpi.test_website import LUNA, _thread, site
from tests.galpi.test_writing import compose


def linked(c, *, required=True, **options):
    item, calls = setup(c, **options)
    connection = dict(id=item["id"],purpose="합성 자료 확인",required=required)
    saved = act(c, "save", title="업무 예시", prompt="SYNTHETIC_GUIDE", tags=["분류항목"],
                outputType="대조본", audience="all", connection=connection)
    saved.raise_for_status()
    assert not calls
    return item, saved.json(), calls


def select(c, item):
    hit = user(c,"search",item,query="공개 검색")["records"][0]
    return user(c,"read",item,token=hit["token"])["records"][0]


def test_personal_source_binding_sharing_and_auto_follow_actual_grant(operator, browsers, site, global_skill_sharing):
    c, colleague = operator, browsers()
    register(colleague, SECOND)
    item, skill, calls = linked(c, audience="selected",users=[c.headers["X-Galpi-Workspace"]])
    record = select(c, item)
    author_token = record["token"]
    catalog = act(colleague, "get", key=skill["key"]).json()
    assert catalog["connection"] == skill["connection"]
    assert not any(value in dump(catalog) for value in (author_token, "selected-payload", FIRST, "example.org"))
    assert not user(colleague,"list")["items"]
    copy = act(colleague,"copy",**pin(skill)).json()
    assert copy["connection"] == skill["connection"] and copy["audience"]=="private"
    assert act(colleague,"save",title="제목",prompt="확인",connection=copy["connection"]).status_code == 403
    for who, token in ((c,None),(colleague,None),(colleague,author_token)):
        path = _thread(who)
        res = who.post(path+"/send",json=dict(text="질문",approve=True,auto_tools=True,model="luna",
                                              onedit=compose(**pin(skill)),connector=token))
        assert res.status_code == 409
    assert len(calls)==2 and not site.models[0].inputs
    provider = site.models[0]
    menus = capture(provider)
    say(c,_thread(c),"luna","업무 예시",writing_mode="auto")
    assert skill["key"] not in dump(menus[-1])
    assert "SYNTHETIC_GUIDE" not in dump(provider.inputs)
    provider.replies = [action("writing_method","choose",method=skill["key"],scope="document"),"모의 답변"]
    path = _thread(c)
    say(c,path,"luna","분류항목",connector=author_token,writing_mode="auto")
    assert skill["key"] in dump(menus[-2])
    assert result(provider,"choose")["connected_source_used"] is True
    turn = c.get(path).json()["turns"][0]
    proof = turn["receipts"][-1]["writingSkill"]
    assert proof["selection"]=="auto" and proof["connectionUse"]["version"]==record["version"]
    assert "selected-payload" in dump(provider.inputs[-2]) and author_token not in dump(provider.inputs)
    assert len(calls)==2


@pytest.mark.parametrize("required", [True,False])
def test_studio_snapshot_matches_actual_use_and_stays_private(operator, site, required, global_skill_sharing):
    c = operator
    item, skill, calls = linked(c, required=required)
    provider = site.models[0]
    say(c,_thread(c),"luna","PRIVATE_PRIOR")
    record = select(c, item)
    token = record["token"]
    spec = dict(studio="test", prompt=skill["prompt"],connection=skill["connection"])
    payload = dict(text="공개 시험",files=[],approve=True,auto_tools=True,model="luna",use_attached=True,
                   onedit=compose(**spec))
    if required:
        assert c.post(RUN,json=payload).status_code==409
    else:
        no_source = completed(c, payload)
        assert not no_source["receipts"][-1]["writingSkill"]["connectionUse"]["used"]
        assert "selected-payload" not in dump(provider.inputs[-1])
    assert c.post(RUN,json=dict(request(text="확인"),connector=token)).status_code==400
    wrong = dict(spec,connection=dict(skill["connection"],id="f"*32))
    assert c.post(RUN,json=dict(payload,connector=token,onedit=compose(**wrong))).status_code==409
    test = completed(c,dict(payload,connector=token))
    control = completed(c,dict(payload,connector=token,onedit=compose(studio="control")))
    comparative = provider.inputs[-2:]
    for trial, sent in zip((test,control),comparative,strict=True):
        assert trial["question"]==payload["text"] and trial["receipts"][-1]["currentOnly"]
        assert record["version"]==trial["refs"][0]["version"]
        ref = c.get(LUNA+"/turns/"+trial["id"]+"/references/1").json()
        assert ref["excerpt"]==record["body"]
        assert dump(sent).count("selected-payload")==1
        assert not any(value in dump(sent) for value in ("PRIVATE_PRIOR","other-payload",token,FIRST))
    assert "SYNTHETIC_GUIDE" in dump(comparative[0]) and "SYNTHETIC_GUIDE" not in dump(comparative[1])
    assert len(c.get(LUNA+"/chats").json())==1
    path = _thread(c)
    tid = say(c,path,"luna",payload["text"],connector=token,onedit=compose(**pin(skill)))
    proof = c.get(path).json()["turns"][0]["receipts"][-1]["writingSkill"]
    assert proof["connectionUse"]==test["receipts"][-1]["writingSkill"]["connectionUse"]
    assert "SYNTHETIC_GUIDE" in dump(provider.inputs[-1]) and "selected-payload" in dump(provider.inputs[-1])
    assert len(calls)==2
    post(c,"pause",item)
    for turn in (test["id"],control["id"],tid):
        assert c.get(LUNA+"/turns/"+turn+"/references/1").status_code == 404


def test_publish_checks_reviewed_connection_and_market_fields(operator):
    from tests.galpi.test_studio_notebook import PUBLIC, checkpoint, snapshot
    c = operator
    item, calls = setup(c)
    ref = dict(id=item["id"], purpose="자료 확인", required=True)
    draft = snapshot()
    draft["market"] = dict(tags=["  분류 ", "", "분류"],outputType=" 표 ",connection=ref)
    revision = checkpoint(c,draft)
    data = dict(**PUBLIC,studioRevision=revision,tags=["분류"],outputType="표",connection=ref)
    for patch in (dict(tags=[]), dict(outputType=""), dict(connection=None),
                  dict(connection=dict(ref,required=False)), dict(connection=dict(ref,purpose="변경"))):
        assert act(c,"save",**(data | patch)).status_code == 409
    saved = act(c,"save",**data)
    saved.raise_for_status()
    assert saved.json()["connection"]==ref and not calls
