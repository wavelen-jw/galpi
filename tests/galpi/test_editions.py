"""Version handling through signed browser APIs, using only synthetic originals."""
from urllib.parse import quote
from unittest.mock import patch
from tests.galpi.test_website import site, LUNA, SOLAR, _thread
from tests.galpi.test_accounts import browsers, register, SECOND
from tests.galpi.test_account_continuity import say, references
from tests.galpi.test_application import action, result


def files(c):
    r = c.get(LUNA+"/files")
    r.raise_for_status()
    return {d["id"]:d for d in r.json()}


def upload(c, name, body, space="", base=None):
    h = {"x-filename":quote(name), "x-reuse-identical":"1"}
    if base:
        h.update({"x-version-base":base["id"],"x-version-token":base["historyToken"]})
    return c.post(SOLAR+"/files",headers=h,params={"workspace":space},content=body.encode())


def add(*args,**kwargs):
    r = upload(*args,**kwargs)
    r.raise_for_status()
    return r.json()["id"]


def edit(c, doc, kind, *others):
    return c.post(LUNA+"/files/"+doc["id"]+"/versions", json={
        "action":kind, "token":doc["historyToken"], "others":{r["id"]:r["historyToken"] for r in others}})


def test_immutable_history_across_models_and_restoration(browsers,site):
    c, stranger = browsers(), browsers()
    register(c)
    register(stranger,SECOND)
    first = add(c,"해안 계획.txt","첫 계획 문장")
    initial = files(c)[first]
    assert edit(stranger,initial,"confirm").status_code == 404
    assert edit(c,initial,"confirm").is_success
    assert upload(c,"other.txt","two",base=initial).status_code == 409
    second = add(c,"해안 계획_검토.txt","두 번째 문장",base=files(c)[first])
    docs = files(c)
    assert docs[first]["newest"] == second and docs[first]["final"] and not docs[second]["final"]
    assert add(c,"해안 계획.txt","첫 계획 문장") == first
    assert add(c,"검토2.txt","두 번째 문장",base=docs[second]) == second
    assert len(files(c)) == 2
    old = docs[first]
    restored = edit(c,old,"restore").json()["id"]
    assert edit(c,old,"restore").status_code == 409
    docs = files(c)
    assert [docs[x]["version"] for x in (first,second,restored)]==[1,2,3]
    assert docs[restored]["restored"] and docs[restored]["hash"] == old["hash"]
    assert docs[first]["final"] and docs[first]["newest"] == restored
    assert c.get(SOLAR+"/files/"+restored+"/download").content=="첫 계획 문장".encode()
    assert c.get(LUNA+"/files/"+second+"/download").content=="두 번째 문장".encode()
    assert edit(c,docs[restored],"confirm").is_success
    assert not files(c)[first]["final"]
    assert c.delete(LUNA+"/files/"+first).is_success
    assert c.get(LUNA+"/files/"+restored+"/download").content=="첫 계획 문장".encode()
    assert not any(m.inputs for m in site.models)


def test_bulk_merge_same_scope_only_and_split(browsers):
    c = browsers()
    register(c)
    a,b,d = [add(c,n+".txt",n) for n in ("one","two","three")]
    home = c.post(LUNA+"/workspaces",json={"title":"독립 업무"}).json()["name"]
    x = add(c,"one.txt","one",home)
    docs=files(c)
    assert x!=a and docs[x]["newest"]==x
    assert docs[x]["version"]==docs[a]["version"]==1
    assert edit(c,docs[a],"merge",docs[b],docs[x]).status_code==409
    assert files(c)[a]["newest"]==a
    assert upload(c,"one.txt","one",home,docs[a]).status_code==409
    assert edit(c,docs[a],"confirm").is_success
    assert edit(c,docs[b],"confirm").is_success
    docs=files(c)
    assert edit(c,docs[a],"merge",docs[b]).status_code==409
    assert edit(c,docs[b],"unconfirm").is_success
    docs=files(c)
    assert edit(c,docs[a],"merge",docs[b],docs[d]).is_success
    docs=files(c)
    assert all(docs[i]["newest"]==d for i in (a,b,d))
    assert docs[a]["final"] and docs[d]["version"]==1
    assert edit(c,docs[b],"split").is_success
    docs=files(c)
    assert docs[b]["newest"]==b and docs[a]["newest"]==d
    move=c.put(LUNA+"/files/"+d+"/workspace",json=dict(workspace=home,previous="",historyToken=docs[d]["historyToken"]))
    assert move.is_success
    docs=files(c)
    assert docs[b]["workspace"]=="" and docs[a]["workspace"]==docs[d]["workspace"]==home
    assert docs[x]["newest"]==x and docs[a]["newest"]==d


def test_restricted_restore_and_same_name_split(browsers):
    c = browsers()
    register(c)
    a,b = [add(c,"same.txt",n) for n in ("one","two")]
    assert c.put(SOLAR+"/files/"+a+"/permission",json={"enabled":False}).is_success
    restored = edit(c,files(c)[a],"restore").json()["id"]
    assert not files(c)[restored]["approved"]
    assert edit(c,files(c)[b],"split").is_success
    new = add(c,"same.txt","three")
    assert len({d["newest"] for d in files(c).values()}) == 3
    assert files(c)[new]["newest"]==new


def test_old_name_cannot_bypass_stale_editor_or_pending_draft(browsers):
    from galpi import shared
    from galpi.backend.objects import object_path, root_for
    from galpi.backend.store import digest
    c=browsers()
    register(c)
    a=add(c,"draft.txt","one")
    b=add(c,"renamed.txt","two",base=files(c)[a])
    with c.web.db() as db:
        owner=shared.principal(c.headers["X-Galpi-Workspace"],"luna",c.web.models.allowed)
        assert shared.latest(db,owner,"draft.txt",a)==b
        draft = b"pending"
        key = digest(draft)
        object_path(root_for(db), "drafts", key).write_bytes(draft)
        db.execute("""INSERT INTO galpi_desk(slot,owner,chat,name,base,source,head,sha,content,touched)
                   VALUES('slot',?,'temporary','renamed.txt',?,?,'working',?,?,0)""",(owner,b,b,key,len(draft)))
    docs=files(c)
    assert edit(c,docs[a],"restore").json()["detail"]=="history_draft"
    assert upload(c,"renamed.txt","three").json()["detail"]=="history_draft"
    assert upload(c,"third.txt","three",base=docs[b]).json()["detail"]=="history_draft"
    assert c.delete(LUNA+"/files/"+b).json()["detail"]=="history_draft"
    assert files(c)==docs


def test_model_visible_history_and_exact_old_citations(browsers,site):
    c=browsers()
    register(c)
    first = add(c,"항만계획.txt","harbor 최종안 800원")
    assert edit(c,files(c)[first],"confirm").is_success
    second = add(c,"이름변경.txt","harbor 미확정 900원",base=files(c)[first])
    other = add(c,"인접시설.txt","harbor 본관 이전")
    luna = site.models[0]
    path=_thread(c,LUNA)
    luna.replies=[action("related","editions",source=second),
        action("search_in","catalog",collection="documents",source=None,query="harbor"),
        action("read","first",source=first,start=1,count=1),"검토"]
    t=say(c,path,"luna","harbor 자료 확인")
    links=result(luna,"editions")
    assert first in str(links) and "confirmed_edition" in str(links) and other not in str(links)
    search=result(luna,"catalog")
    hits=search["passages"] if isinstance(search,dict) else search
    assert {h["source"] for h in hits[:3]}=={first,second,other}
    assert [h["source"] for h in hits if h["source"]!=other]==[first,second]
    assert "confirmed_source" in str(search)
    assert "800원" in str(result(luna,"first")) and "900원" not in str(result(luna,"first"))
    refs=c.get(path).json()["turns"][-1]["refs"]
    idx=next(i for i,r in enumerate(refs,1) if r["source"]==first)
    assert edit(c,files(c)[first],"restore").is_success
    assert edit(c,files(c)[first],"split").is_success
    ref=c.get(LUNA+f"/turns/{t}/references/{idx}")
    assert ref.is_success and "800원" in ref.text
    assert c.put(LUNA+"/files/"+first+"/permission",json={"enabled":False}).is_success
    luna.replies=[action("related","filtered",source=second),"확인"]
    say(c,_thread(c,LUNA),"luna","harbor 자료 검색")
    assert first not in str(result(luna,"filtered")) and first not in str(luna.inputs[-1])


def test_suggestions_are_local_nonbinding_and_scoped(browsers,site):
    c,other=browsers(),browsers()
    register(c)
    register(other,SECOND)
    plan="어린이 도서관 야간 운영 사업의 참여 기관은 담당 직원 두 명과 안내 자원봉사자를 배치한다"
    space=c.post(LUNA+"/workspaces",json={"title":"분리"}).json()["name"]
    a=add(c,"도서관 운영계획_v1.txt",plan)
    remote=add(c,"도서관 운영계획_v2.txt",plan,space)
    second=add(other,"도서관 운영계획_v3.txt",plan)
    path=SOLAR+"/account/library/suggestions"
    assert c.post(path,json={"ids":[a,remote,second]}).json()==[]
    b=add(c,"도서관 운영계획_최종.txt",plan+" 10월에 시행")
    docs=files(c)
    assert docs[a]["newest"]!=b and not docs[b]["final"]
    assert c.post(path,json={"ids":[b]}).json()==[dict(id=b,other=a,token=docs[b]["historyToken"],
        otherToken=docs[a]["historyToken"],similar=False)]
    assert files(c)==docs and not any(m.inputs for m in site.models)
    assert edit(c,docs[a],"merge",docs[b]).is_success
    with c.web.db() as db:
        assert db.execute("SELECT series FROM galpi_editions WHERE source=?",(b,)).fetchone()[0]==a
    assert c.post(path,json={"ids":[b]}).json()==[]
    assert add(c,"도서관 운영계획_최종.txt",plan+" 10월에 시행")==b


def test_compare_text_only_in_one_history(browsers):
    c,other=browsers(),browsers()
    register(c)
    register(other,SECOND)
    first=add(c,"시설.txt","자료명\n입장료 400원\n수요일")
    b=add(c,"시설.txt","자료명\n입장료 500원\n수요일\n야간 개장")
    outsider=add(c,"미확정.txt","표시하지 말 것")
    docs=files(c)
    path=LUNA+"/files/"+b+"/versions/compare"
    latest=LUNA+"/files/"+b+"/versions/latest-text"
    assert other.get(latest).status_code==404
    current=c.get(latest).json()
    assert current["id"]==b and "입장료 500원" in current["lines"]
    payload=dict(previous=first,token=docs[b]["historyToken"])
    assert other.post(path,json=payload).status_code==404
    assert c.post(path,json=dict(payload,previous=outsider)).status_code==404
    response=c.post(path,json=payload)
    assert response.is_success
    assert response.json()==dict(partial=False,omitted=False,changed=1,added=1,removed=0,
        diff=[dict(before="입장료 400원",after="입장료 500원"),dict(before="",after="야간 개장")])
    assert edit(c,docs[first],"split").is_success
    assert c.post(path,json=payload).status_code==409


def test_confirmed_and_later_draft_are_distinct_across_models(browsers,site):
    c=browsers()
    register(c)
    first=add(c,"초록별센터.txt","초록별센터 개소식 비용 800원")
    luna,solar=site.models
    solar.replies=["초록별센터 개소식 비용은 800원입니다."]
    say(c,_thread(c,SOLAR),"solar","초록별센터 개소식 비용 확인",files=[first])
    assert edit(c,files(c)[first],"confirm").is_success
    newest=add(c,"개소식 의견.txt","변경 검토 중 900원",base=files(c)[first])
    ask="지난번 초록별센터 개소식 비용을 확인해 줘"
    say(c,_thread(c,LUNA),"luna",ask)
    related=next(r["related_work"] for r in references(luna) if "related_work" in r)
    lead,draft=[r for r in related if r.get("passages")]
    assert lead["source"]==first and lead["confirmed_edition"] and not lead["latest_available"]
    assert draft["source"]==newest and draft["latest_available"] and not draft["confirmed_edition"]
    assert c.put(LUNA+"/files/"+first+"/permission",json={"enabled":False}).is_success
    luna.replies=[action("related","links",source=newest),"확인"]
    say(c,_thread(c,LUNA),"luna",ask)
    assert first not in str(result(luna,"links")) and "confirmed_source" not in str(result(luna,"links"))


def test_same_korean_filename_across_devices_uses_one_history(browsers):
    import unicodedata
    c=browsers()
    register(c)
    name="한글 계획.txt"
    decomposed=unicodedata.normalize("NFD",name)
    a=add(c,name,"입구 안내")
    assert add(c,decomposed,"입구 안내")==a
    b=add(c,decomposed,"출구 안내")
    docs=files(c)
    assert docs[a]["newest"]==b and docs[a]["name"]==name and docs[b]["name"]==decomposed


def test_restore_keeps_original_provider_boundary_after_merge(browsers,site):
    from galpi import shared
    c=browsers()
    register(c)
    first=add(c,"원본.txt","샘물센터 private_marker")
    with c.web.db() as db:
        owner=shared.principal(c.headers["X-Galpi-Workspace"],"solar",c.web.models.allowed)
        db.execute("INSERT INTO galpi_originals VALUES(?,?,'solar')",(first,owner))
    second=add(c,"수정본.txt","샘물센터 public_marker")
    docs=files(c)
    assert edit(c,docs[first],"merge",docs[second]).is_success
    restored=edit(c,files(c)[first],"restore").json()["id"]
    assert edit(c,files(c)[restored],"confirm").is_success
    luna=site.models[0]
    luna.replies=[action("related","other_model",source=second),
                  action("search","query",query="샘물센터"),"확인"]
    say(c,_thread(c,LUNA),"luna","지난번 샘물센터 자료 확인")
    assert all(term not in str(luna.inputs) for term in (first,restored,"private_marker"))
    assert "public_marker" in str(result(luna,"query"))


def test_pages_search_history_and_owner(browsers):
    c,other=browsers(),browsers()
    register(c)
    register(other,SECOND)
    a=add(c,"임대안_v1.txt","원래는 600원")
    b=add(c,"임대안_v2.txt","이제는 700원")
    docs=files(c)
    assert edit(c,docs[a],"merge",docs[b]).is_success
    def page(**opts):
        res=c.post(LUNA+"/account/library/page",json=opts)
        res.raise_for_status()
        return res.json()
    latest=page(counts=True)
    assert latest["counts"]==[{"space":"","total":1}]
    assert [x["id"] for x in latest["docs"]]==[b]
    assert latest["docs"][0]["editions"]==2
    assert "hits" not in latest
    assert page(query="600원")["docs"][0]["id"]==a
    assert page(query="임대안 600원")["hits"]=={a:dict(kind="body",before="원래는 ",match="600원",after="")}
    assert page(query="임대안")["hits"]=={b:dict(kind="name")}
    assert page(query="70")["hits"][b]["match"]=="70"
    assert page(query="600원",latest=True)["hits"]=={}
    assert other.post(LUNA+"/account/library/page",json={"query":"600원"}).json()["hits"]=={}
    assert not page(query="600원",latest=True)["docs"]
    assert [d["id"] for d in c.get(LUNA+"/files/"+a+"/versions").json()]==[b,a]
    assert c.get(LUNA+"/files/"+a+"/index").json()["editions"]==2
    for op in ("versions","index"):
        assert other.get(LUNA+"/files/"+b+"/"+op).status_code==404
    assert other.post(LUNA+"/account/library/lookup",json={"ids":[a,b],"heads":True}).json()==[]
    assert other.post(LUNA+"/account/library/page",json={}).json()["docs"]==[]
    assert c.delete(LUNA+"/files/"+b).is_success
    assert page()["docs"][0]["id"]==a


def test_metadata_no_body_and_stable_cursor(browsers):
    from galpi import shared,edition_pages,edition_review
    c=browsers()
    register(c)
    a=add(c,"하늘센터_v1.txt","이전")
    b=add(c,"하늘센터_v2.txt","현재")
    with c.web.db() as db:
        owner=shared.principal(c.headers["X-Galpi-Workspace"],"solar",c.web.models.allowed)
        for i in range(84):
            sid=f"doc{i}"
            name=f"지역업무 세부계획 {i}.txt"
            db.execute("INSERT INTO sources(id,owner,name,version,created) VALUES(?,?,?,1,100)",(sid,owner,name))
            shared.register_upload(db,owner,sid,name)
        db.execute("DELETE FROM settings WHERE name='galpi.file_keys.v1'")
        db.commit()
        edition_review.backfill(db)
        with patch.object(db, "execute", wraps=db.execute) as executed:
            assert edition_review.suggestions(db,owner,[b])[0]["other"]==a
            get=lambda **opts: edition_pages.page(db,owner,edition_pages.Page(**opts))
            first=get(counts=True)
            second=get(before=first["before"])
            last=get(before=second["before"])
            assert [len(z["docs"]) for z in (first,second,last)]==[40,40,6]
            assert last["before"] is None
            assert len({d["id"] for z in (first,second,last) for d in z["docs"]})==86
        assert not any("blocks" in call.args[0].lower() for call in executed.call_args_list)


def test_title_hints_preserve_year_department_and_subject():
    from galpi.edition_review import _base
    key = _base("2026 기획과 청사계획.txt")
    assert key == _base("260125_기획과 청사계획_v1.2.txt")
    assert key == _base("2026-02-26 기획과 청사계획(최종).txt")
    assert key == _base("2026 기획과 청사계획_국장검토본_수정안.hwpx")
    assert key != _base("2025 기획과 청사계획.txt")
    assert key != _base("2026 예산과 청사계획.txt")
    assert key != _base("2026 기획과 시설계획.txt")


def test_legacy_sheet_refresh_preserves_block_and_history(browsers):
    c = browsers()
    register(c)
    def mark_old(sid, allowed):
        with c.web.db() as db:
            db.execute("UPDATE sources SET status='failed',warnings='[]',approved=? WHERE id=?", (allowed, sid))
    first = add(c, "표.csv", "01,원문")
    mark_old(first, 0)
    assert add(c, "표.csv", "01,원문") == first
    mark_old(first, 1)
    updated = add(c, "표.csv", "01,원문")
    assert updated != first
    assert add(c, "표.csv", "01,원문") == updated
    latest = add(c, "표.csv", "02,정정")
    mark_old(updated, 1)
    assert add(c, "표.csv", "01,원문") == updated
    assert files(c)[updated]["newest"] == latest


def test_decision_and_changed_terms_inside_long_editions(browsers,site):
    from tests.galpi.test_linked_work import work, decide
    c=browsers()
    register(c)
    luna,solar=site.models
    intro="\n".join(f"오목천 강변숲 방문 지원 방안 운영 기준 {i}" for i in range(12))
    original=add(c,"오목천 강변숲.txt",intro+"\n예약 개시 5월 3일 · 정원 30명\n현장 확인")
    assert edit(c,files(c)[original],"confirm").is_success
    newer=add(c,"조정안.txt",intro+"\n예약 개시 6월 7일 · 정원 24명\n현장 확인",base=files(c)[original])
    path=_thread(c,SOLAR)
    solar.replies=["안내판과 예약 문자 병행"]
    tid=say(c,path,"solar","오목천 강변숲 방문 지원 방안을 작성해 줘",files=[original])
    decide(c,SOLAR,path,tid,"예약 문자 병행",reason="야외 안내판만으로는 확인이 늦음")
    turn=say(c,_thread(c,LUNA),"luna","지난번 오목천 강변숲 방문 지원 방안을 보강해 줘")
    items=work(luna)
    assert "야외 안내판만으로는 확인이 늦음" in str(items)
    sources={r["source"]: r for r in items if r.get("passages")}
    for key,value in [(original,"5월 3일 · 정원 30명"),(newer,"6월 7일 · 정원 24명")]:
        assert sources[key]["confirmed_edition"] is (key==original)
        assert value in str(sources[key]["passages"])
        changed=next(p for p in sources[key]["passages"] if value in str(p))
        ref=c.get(LUNA+f"/turns/{turn}/references/{changed['ref'][1:]}")
        assert ref.is_success and value in ref.text
    assert c.put(LUNA+"/files/"+original+"/permission",json={"enabled":False}).is_success
    say(c,_thread(c,LUNA),"luna","지난번 오목천 강변숲 방문 지원 방안을 보강해 줘")
    assert original not in str(work(luna)) and "정원 30명" not in str(work(luna))


def test_two_reports_keep_competing_source_values(browsers, site):
    from tests.galpi.test_linked_work import work

    c = browsers()
    register(c)
    luna, solar = site.models
    values = {}
    for department, seats in [("교육팀", 42), ("시설팀", 35)]:
        headings = "\n".join(f"달맞이 도서관 공개 강좌 {department} 제{i}장" for i in range(7))
        detail = f"참여 가능 인원 {seats}명"
        sid = add(c, f"달맞이 도서관 공개 강좌 {department}.txt", headings+"\n"+detail)
        values[sid] = detail
        solar.replies = ["이전 검토 의견"]
        say(c, _thread(c, SOLAR), "solar", "달맞이 도서관 공개 강좌 검토", files=[sid])

    say(c, _thread(c, LUNA), "luna", "지난번 달맞이 도서관 공개 강좌 자료를 종합해 줘")
    sources = {r["source"]:r for r in work(luna) if r.get("passages")}
    for sid, detail in values.items():
        assert detail in str(sources[sid]["passages"])
        assert sources[sid]["latest_source"] == sid
        assert not sources[sid].get("confirmed_edition")


def test_owned_passage_window_and_search_view(browsers, site):
    from galpi.backend.store import match_excerpt, visible_answer

    c, stranger = browsers(), browsers()
    register(c)
    register(stranger, SECOND)
    data = ["기관명"] + [f"가상기관 {n}" for n in range(1,301)]
    sid = add(c, "가상기관.txt", "\n".join(data))
    path = LUNA+"/files/"+sid+"/passages"
    assert stranger.get(path, params={"with_total": True}).status_code == 404
    pages = [c.get(path, params={"with_total": True, "start": n}).json() for n in (1,101,201,301)]
    assert [p["total"] for p in pages] == [301]*4
    assert c.get(path).json() == pages[0]["rows"]
    assert [r["body"] for p in pages for r in p["rows"]] == data

    text = "- 교육 장소는 **누리관**\n| 1인당 **3만 원** 기준 총 [261만 원](https://example.invalid) |\n|---|"
    for q in ("교육 장소는 누리관", "1인당 3만 원 기준 총 261만 원"):
        assert match_excerpt(visible_answer(text), q)["hit"] == q
    assert visible_answer("```\n**코드**\n```") == "**코드**"


def test_merge_preview_preserves_history_and_rechecks_access(browsers, site):
    c, other = browsers(), browsers()
    register(c)
    register(other, SECOND)
    a = add(c, "운영.txt", "원안")
    b = add(c, "사업.txt", "수정안")
    original = files(c)
    first, second = original[a], original[b]
    assert edit(other, first, "preview_merge", second).status_code == 404
    result = edit(c, first, "preview_merge", second)
    result.raise_for_status()
    assert [r["name"] for r in result.json()["versions"]] == ["사업.txt", "운영.txt"]
    assert files(c)[a]["newest"] == a
    assert edit(c, second, "confirm").is_success
    assert edit(c, first, "merge", second).status_code == 409
    assert files(c)[a]["newest"] == a
