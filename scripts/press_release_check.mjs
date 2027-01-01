// Local conversion and content preservation. No HWPX manipulation or live provider.
import assert from 'node:assert/strict';
import {build} from 'esbuild';
const {outputFiles} = await build({entryPoints:['web/pressRelease.ts'], bundle:true,
  platform:'node',format:'esm',write:false});
const {pressDraft,pressSpec,verifyPress,pressOverlap} = await import('data:text/javascript;base64,'+
    Buffer.from(outputFiles[0].contents).toString('base64'));
const input = [
  '가상도서관 보도자료', '', '보도시점(온라인) 4월 2일 11시', '보도시점(지면) 4월 3일 조간', '',
  '## **동네 책 축제**', '- **주민과 함께 하는 낭독회**', '', '도서관에서 만난다. [S1]', '',
  '행사 장소는 정원이다. 구역(S01)은 닫는다.', '',
  '| 담당 부서 | 구분 | 직위 | 성명 | 연락처 |','|---|---|---|---|---|',
  '| 홍보팀 | 책임자 | 팀장 | | |','| 홍보팀 | 담당자 | | | |','',
  '### 참고자료','','안내 사항과 서비스 한계는 보존한다.','','---','','작성자 메모: 내부 검토용',
].join('\n');
const turn={answer:input,refs:[{source:"D1",title:"안내",location:"p1"}]};
const d=pressDraft(turn);
assert.equal(d.agency,'가상도서관');
assert.equal(d.online,'4월 2일 11시');
assert.equal(d.print,'4월 3일');
assert.equal(d.edition,'조간');
assert.equal(d.layout,'split');
assert.equal(d.title,'동네 책 축제');
assert.equal(d.subheads,'주민과 함께 하는 낭독회');
assert.equal(d.contacts.length,2);
assert.equal(d.contacts[1][0],'홍보팀');
assert.equal(d.contacts[1][4],'');
assert.equal(turn.answer,input);
assert(!d.body.includes('[S1]') && d.body.includes('구역(S01)'));
assert(d.notes[0]==='[S1]' && d.notes[1].includes('내부 검토용'));
assert(d.appendix.includes('서비스 한계') && !d.appendix.includes('검토용'));
const split=pressSpec(d);
assert.equal(split.blocks[1].grid.cells[0].rowSpan,2);
assert.equal(split.blocks[2].rows[0][0],d.title);
assert.equal(split.blocks[5].rows[1][2],'담당자');
assert.equal(split.blocks[6].text,'참고자료');
assert.throws(()=>pressSpec({...d,layout:'joint'}),/press_time/);
const joint=pressDraft({answer:'보도시점(온라인·지면) 5월 2일 12시\n\n## 공통\n\n내용'});
assert.equal(joint.layout,'joint');
assert.deepEqual(pressSpec(joint).blocks[1].rows,[['보도시점','5월 2일 12시']]);
const edition=pressSpec({...d,layout:'edition'});
assert.deepEqual(edition.blocks[1].rows,[['보도시점','4월 3일','조간','온라인 4월 2일 11시']]);
assert.equal(edition.blocks[5].grid.cells.filter(c=>c.rowSpan===2).length,2);
const alternate=pressSpec({...d,layout:'edition',contacts:[d.contacts[0],['기획팀','담당자','','','']]});
assert.equal(alternate.blocks[5].rows[1][1],'기획팀');
const normal=pressSpec({...d,simpleTables:true});
assert.deepEqual(normal.blocks[1].rows,[['보도시점','(온라인) 4월 2일 11시'],['','(지면) 4월 3일 조간']]);
assert.deepEqual(normal.blocks.slice(2),split.blocks.slice(2));
for (const spec of [split,normal,edition]) {
  const copy=structuredClone(spec.blocks);
  verifyPress(spec,copy);
  assert.throws(()=>verifyPress(spec,copy.slice(1)),/press_changed/);
  copy[2].rows[0][0]='승인하지 않은 내용';
  assert.throws(()=>verifyPress(spec,copy),/press_changed/);
}
const changed=structuredClone(split.blocks);
changed[1].grid.cells[0].rowSpan=1;
assert.throws(()=>verifyPress(split,changed),/press_changed/);
for(const body of ['- 상위\n  - 하위','<b>html</b>','![그림](photo)','~~철회~~','~~~\n복합 코드\n~~~']) {
  assert.throws(()=>pressSpec(pressDraft({answer:'## 제목\n\n일반 문단\n\n'+body})),/press_markup/);
}
const mixed=pressDraft({answer:'보도시점(온라인) 2시\n보도시점(온라인) 4시\n## 제목\n\n본문'});
assert(mixed.check.length && mixed.agency==='' && mixed.body.includes('4시'));
assert.throws(()=>pressSpec(pressDraft({answer:'제목이 없는 문장'})),/press_missing/);
const headline="새봄시 공무원 87명, 3월 실습교육 받는다";
const subtitle="누리관서 1·2차 진행…1인당 교육 단가 3만원";
const lead="새봄시는 1차 41명, 2차 46명을 대상으로 교육한다.";
for(const line of [headline,"**"+headline+"**","## "+headline]){
  const answer=[line,"","- "+subtitle,"",lead].join("\r\n");
  const paper=pressDraft({answer});
  assert.equal(paper.title,headline);
  assert.equal(paper.subheads,subtitle);
  assert.equal(paper.body,lead);
  assert.equal(Boolean(paper.inferredTitle),!line.startsWith("#"));
  assert.equal(pressOverlap(paper),undefined);
  assert.equal(pressOverlap({...paper,body:answer}),lead);
  assert.equal(pressOverlap({...paper,body:lead+"\n"+headline}),undefined);
  assert.equal(pressOverlap({...paper,body:headline+" 추가\n"+lead}),undefined);
  const output=JSON.stringify(pressSpec(paper));
  for(const part of [headline,subtitle,lead])assert.equal(output.split(part).length,2);
}
assert.equal(pressDraft({answer:"**알림**\n\n- 하나\n- 둘"}).body,"- 하나\n- 둘");
assert.equal(pressDraft({answer:"본문입니다.\n\n둘째 문장입니다."}).title,"");
assert.equal(pressDraft({answer:"**제목**\n- 하나\n\n- 둘\n\n본문"}).subheads,"하나\n둘");
console.log('PASS press · 3 layouts, plain alternatives, attachment boundaries, citations, no silent content loss');
const labelled=pressDraft({answer:"보도시점: 즉시\n배포일: 3월 4일\n발표 기관: 가상시\n## 발표\n- 부제\n\n주요 내용\n\n담당부서: 자료과\n담당자: 김예시\n연락처: 000\n\n붙임 1 안내"});
assert.equal(labelled.agency,"가상시");
assert.equal(labelled.body,"주요 내용");
assert.equal(labelled.appendix,"붙임 1 안내");
assert.deepEqual(labelled.contacts,[["자료과","담당자","","김예시","000"]]);
assert.deepEqual(pressSpec(labelled).blocks[2].rows,[["배포일","3월 4일"]]);

const footer=pressDraft({answer:"## 안전 안내\n\n본문\n\n문의: 안전과 김가상 000-000-0000"});
assert.equal(footer.body,"본문");
assert.deepEqual(footer.contacts,[["안전과","담당자","","김가상","000-000-0000"]]);
assert.match(pressDraft({answer:"## 안전 안내\n\n본문\n문의: 기관 홈페이지 참고"}).body,/문의:/);
for(const sep of [", "," / "]){
  const parsed=pressDraft({answer:"## 제목\n\n본문\n\n문의처: "+["담당 부서: 산림보호과","담당자: 홍길동 주무관","전화: 044-200-1234"].join(sep)});
  assert.deepEqual(parsed.contacts,[["산림보호과","담당자","주무관","홍길동","044-200-1234"]]);
  assert.equal(parsed.body,"본문");
}
assert.match(pressDraft({answer:"## 제목\n\n본문\n\n담당자: 가상인, 담당자: 다른사람"}).body,/다른사람/);
{
  const preview=structuredClone(split.blocks);
  preview[6]={kind:"paragraph",text:"□ 참고자료"};
  verifyPress(split,preview);
  assert.throws(()=>verifyPress(split,preview.with(6,{kind:"paragraph",text:"□ 참고자료 2"})),/press_changed/);
  assert.throws(()=>verifyPress(split,preview.with(3,{kind:"paragraph",text:"□ "+split.blocks[3].text})),/press_changed/);
}
