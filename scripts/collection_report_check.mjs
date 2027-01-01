import assert from "node:assert/strict";
import test from "node:test";
import {compareConfirmed,isCurrentReport,reportDelay} from "../web/collectionReportState.ts";

const input=(target,name)=>({target,name,applied:"v-"+target,source:"file-"+target});
const first=input("a","가람시"),second=input("b","누리군");
const prior={source:"prior",inputs:[first,second]};
const current={source:"today",pages:1,inputs:prior.inputs};
const report={status:"ready",current,confirmed:[prior],waiting:0};
const targets=current.inputs.map(({target,applied,source})=>({
  id:target,applied,history:[{id:"correction",source:"blank",state:"review"},{id:applied,source}]
}));
const board={report,targets,applied:targets.length};

test("only the applied edition counts, even with a more recent incomplete correction",()=>{
  assert.ok(isCurrentReport(board));
  assert.deepEqual(compareConfirmed(report),{previous:prior,added:[],changed:[],removed:[]});
  for(const status of ["waiting","review","pending","failed"]){
    assert.equal(isCurrentReport({...board,report:{...report,status}}),false);
  }
  assert.equal(isCurrentReport({...board,report:{...report,waiting:1}}),false);
});

test("equal counts cannot hide different targets, editions, source files or duplicate IDs",()=>{
  for(const patch of [{target:"c"},{applied:"other"},{source:"wrong"},second]){
    const stale={...current,inputs:[{...first,...patch},second]};
    assert.equal(isCurrentReport({...board,report:{...report,current:stale}}),false);
  }
  assert.ok(isCurrentReport({...board,targets:targets.toReversed()}));
});

test("compare to the preceding confirmation by target ID and edition, never label or position",()=>{
  const previous={source:"first",inputs:[...prior.inputs,input("c","세종시"),input("d","천안시")]};
  const now={...current,inputs:[{...second,source:"new-file"},{...first,applied:"new-edition"},
    {...input("d","천안시"),name:"이름 변경"},input("e","세종시")]};
  const history={...report,current:now,confirmed:[now,previous,prior]};
  assert.deepEqual(compareConfirmed(history),{
    previous,added:["세종시"],changed:["누리군","가람시"],removed:["세종시"]
  });
  assert.equal(compareConfirmed({...history,confirmed:[now]}),undefined);
  assert.equal(compareConfirmed({...history,current:null}),undefined);
});

test("an unreadable confirmation cannot turn every agency into a new submission",()=>{
  for(const inputs of [[],[first,first]]){
    const previous={...prior,inputs};
    assert.deepEqual(compareConfirmed({...report,confirmed:[previous]}),{previous,unavailable:true});
  }
});

test("queue warnings never authorize a stale report for closing",()=>{
  assert.equal(reportDelay(undefined),"");
  assert.equal(reportDelay(null),"");
  assert.equal(reportDelay("unavailable"),"보고서 처리 서버 응답 없음");
  assert.equal(reportDelay("delayed"),"보고서 작성 지연");
  for(const notice of ["unavailable","delayed",null]){
    assert.equal(isCurrentReport({...board,report:{...report,status:"pending",notice}}),false);
  }
});
