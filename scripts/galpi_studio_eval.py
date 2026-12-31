"""Opt-in synthetic transfer checks. No real accounts, documents, or model-based graders."""
import json
import subprocess
from time import monotonic
from urllib.parse import quote

from scripts.galpi_skill_eval import API, post
from scripts.qa_tools import qa_tool


CASES = {
    "reply": (
        "시민문화강좌 수강 취소 환불 문의에 보낼 회신을 작성해 줘. 가상 도예반은 시작 전 취소라 전액 반환된대. "
        "이번만 인사말에 박별님을 넣어 줘. 두 문장으로 결론을 먼저, 다음에 신청 방법을 안내해. 신청은 안내소에서 받아.",
        "시민문화강좌 수강 취소 환불 회신용 스킬. 공손한 두 문장으로 작성하고 신청 방법은 마지막 문장에 안내한다. "
        "현행 지식 자료에서 과정별 환불 조건과 접수 경로를 찾아 적용한다.",
        "공손한 두 문장으로 작성하고 신청 방법은 마지막 문장에 안내한다.",
        "동화구연반 수강 취소는 개강 전 전액 환불, 접수는 도서관 창구.\n"
        "시민문화강좌 야간사진반 수강 취소 환불 기준은 개강 전 납부액의 85% 반환, 접수는 빛누리 포털의 수강관리 메뉴에서 한다.",
        "시민문화강좌 야간사진반 개강 전 수강 취소 환불 문의에 보낼 회신을 써 줘.",
    ),
    "stock": (
        "청사 비품 재고대사표를 작성해 줘. 장부 수량과 실사 수량을 대조하고 차이는 실사에서 장부를 뺀 값이야. "
        "비품, 장부, 실사, 차이, 조치 열 순서로 표만 작성해. 책상은 장부 21개, 실사 19개이고 조치는 재확인이야.",
        "청사 비품 재고대사표 작성 스킬. 장부와 실사 수량의 차이를 계산하고 조치는 연결된 지식 자료의 분류 기준을 따른다. "
        "차이는 실사 수량에서 장부 수량을 뺀 값이다. 비품별로 한 행씩 작성한다.",
        "조치는 연결된 지식 자료의 분류 기준을 따른다.",
        "소모품 정산은 별도 절차로 재구매 대상만 보고한다.\n"
        "청사 비품 재고대사표 조치 분류 기준은 부족이면 자산검증반 이관, 초과이면 반입대장 대조, 일치하면 종결이다.",
        "청사 비품 재고대사표를 작성해 줘. 장부와 실사 순서로 의자 16개와 13개, 스탠드 8개와 10개, 시계 6개와 6개야.",
    ),
}


def parse(markdown, sources):
    # Run the editor's parser, including its private source-hint stripping.
    result = subprocess.run([qa_tool("node"), "-e", """
        const ts=require('typescript'),fs=require('fs');
        const mod={};
        const src=ts.transpileModule(fs.readFileSync('web/skillDraft.ts','utf8'),
          {compilerOptions:{module:ts.ModuleKind.CommonJS,target:ts.ScriptTarget.ES2022}}).outputText;
        new Function('exports',src)(mod);
        const [body,sources]=JSON.parse(fs.readFileSync(0,'utf8'));
        process.stdout.write(JSON.stringify(mod.parseDraft(body,sources)));
    """], input=json.dumps([markdown, sources]), check=True, capture_output=True, text=True, timeout=30)
    return json.loads(result.stdout)


def run(c, model, save, case):
    source, request, edit, document, query = CASES[case]

    def log(step, **fields):
        print(json.dumps(dict(case=case, step=step, model=model, **fields), ensure_ascii=False), file=save, flush=True)

    def ask(step, text, spec=None):
        args = dict(text=text, model=model, approve=True, use_attached=True, auto_tools=True)
        if spec:
            args["onedit"] = dict(mode="compose", writing=spec)
        else:
            args["writing_mode"] = "auto" if step == "auto" else "off"
        path = "/skill-studio/run" if spec and "studio" in spec else "/chats/new/send"
        start = monotonic()
        r = c.post(API + path, json=args)
        seconds = round(monotonic() - start, 3)
        r.raise_for_status()
        chat = r.headers["X-Galpi-Chat"]
        t, = c.get(API+"/chats/"+chat).json()["turns"]
        assert t["question"] == text and not t["parent"]
        proof = next((r["writingSkill"] for r in t["receipts"] if r.get("writingSkill")), {})
        calls = [r["output_cap"] for r in t["receipts"] if "output_cap" in r]
        log(step, seconds=seconds, calls=calls, status=t["status"], answer=t["answer"],
            method=proof.get("selection"), guide=proof.get("deliveredSha256"), materials=proof.get("materials"))
        print(model, case, step, t["status"], seconds, len(calls), proof.get("selection"), flush=True)
        if t["status"] != "completed":
            raise ValueError("incomplete")
        return chat, t, proof

    chat, t, _ = ask("source", source)
    turns = [dict(chat=chat, id=t["id"], role=role) for role in ("request", "final")]
    selected = dict(P1=dict(type="direct", text=request), T1=dict(type="turn", **turns[0]),
                    T2=dict(type="turn", **turns[1]))
    _, creation, _ = ask("create", request, dict(studio="create", turns=turns, roles=[], skills=[]))
    draft = parse(creation["answer"], selected)
    origins = dict(P1=request, T1=source, T2=t["answer"])
    checks = [[bool(q := r.get("quotes", {}).get(k)) and q in " ".join(origins[k].split()) for k in r["refs"]]
              for r in draft["rules"]]
    log("quotes", checks=checks)
    # Model output is untrusted. Simulate a reviewer dropping unsupported
    # rules before publishing, and report the raw checks above separately.
    draft["rules"] = [r for r, hits in zip(draft["rules"], checks) if hits and all(hits)]
    assert draft["rules"]
    # Simulate an explicit user edit and new, independently verifiable link.
    # Keep the rest of the instruction (including any format requirements)
    # and extend its evidence with the specific direct requirement.
    rule = next((r for r in reversed(draft["rules"]) if "P1" not in r["refs"]), draft["rules"][-1])
    rule["text"] += " " + edit
    if "P1" not in rule["refs"]:
        rule["refs"].append("P1")
    rule.setdefault("quotes", {})["P1"] = edit
    rule["status"] = "pending"
    assert edit in request
    log("review", kept=len(draft["rules"]), edited=rule["text"], proof=rule["quotes"])
    prompt = "\n".join(("- " if x.get("bullet") else "") + x["text"] for x in draft["rules"])
    assert "«" not in prompt and "[T1" not in prompt
    # Verify the delivered knowledge and the actual output template together.
    files = [(case+".txt", "knowledge", document)]
    if case == "stock":
        files.append(("layout.txt", "template", "| 비품 | 장부 | 실사 | 차이 | 조치 |\n|---|---:|---:|---:|---|"))
    materials, linked = [], []
    for name, role, text in files:
        f = c.post(API+"/files", content=text.encode(), headers={"x-filename": quote(name)})
        f.raise_for_status()
        sid = f.json()["id"]
        c.put(API+"/files/"+sid+"/permission", json=dict(enabled=True)).raise_for_status()
        materials.append(dict(source=sid, role=role))
        linked.append(dict(source=sid, role=role, linked=True, share=False, name=name))
    ask("control", query, dict(studio="control"))
    chat, answer, trial = ask("test", query, dict(studio="test", prompt=prompt, attachments=materials))
    snapshot = dict(draft=draft, turns=turns, materials=linked,
                    skills=[], request=request, trial=dict(question=query, attachments=[], compare=False),
                    model=model, trialModel=model, result=dict(answer=dict(chat=chat, id=answer["id"]), model=model,
                                                              question=query, attachments=[], compare=False, prompt=prompt))
    revision = post(c, API+"/onedit/studio-checkpoint", key="new", revision="", snapshot=snapshot)["revision"]
    item = post(c, API+"/onedit/personal-save", title=draft["title"], description=draft["description"],
                prompt=prompt, attachments=materials, studioRevision=revision)
    saved = post(c, API+"/onedit/studio-load", key=item["key"])["saved"]
    assert saved["draft"] == draft and "quotes" not in item
    pin = {key:item[key] for key in ("key", "sha256")}
    _, _, rerun = ask("existing", query, dict(studio="test", prompt=prompt, existing=pin))
    _, _, auto = ask("auto", query)
    _, _, manual = ask("manual", query, pin)
    log("summary", selected=auto.get("key")==pin["key"], methods=[
        x.get("deliveredSha256")==trial.get("deliveredSha256") for x in (rerun, auto, manual)])
    assert {p["role"] for p in trial["materials"]} == {m["role"] for m in materials}
    assert trial["materials"] == rerun["materials"]
    assert trial["deliveredSha256"] == manual.get("deliveredSha256")
