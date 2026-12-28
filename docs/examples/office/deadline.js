const app = {
  id:"deadline", title:"민원 처리기한 관리", dated:true,
  help:"법정 기한은 계산하지 않습니다. 연장·휴일 등을 반영한 확정 기한을 입력하세요. 남은 일수는 달력일 기준입니다.",
  fields:["익명 관리번호","담당 부서",["접수일","date"],["확정 기한","date"],["처리 단계",["접수","검토","보완","완료"]],["완료일","date",true]],
  key:r=>r[0],
  validate:([,,start,end,status,done],today)=>{
    if(start>end || start>today) return "접수일과 기한·기준일을 확인하세요.";
    if((status==="완료")!==Boolean(done) || done && (done<start || done>today)) return "완료 건만 접수일과 기준일 사이의 완료일을 입력하세요.";
  },
  analyze(rows,today) {
    let late=0, near=0, closed=0, delayed=0;
    const items=rows.map(([id,team,,end,status,done])=>{
      const d=days(end,done||today);
      if(done){closed++;if(d<0)delayed++;}
      else if(d<0)late++;else if(d<=3)near++;
      return {title:id+" · "+team, status:done?(d<0?"지연 완료":"기한 내 완료"):status, issue:d<0||(!done&&d<=3),
        info:(done?"완료 기준 ":"")+distance(d), rank:done?Infinity:d};
    });
    return {items,metrics:{"미완료 지연":late,"3일 이내":near,"완료":closed,"완료 중 지연 완료":delayed}};
  }
};
