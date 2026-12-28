const app = {
  id:"minutes",title:"회의 후속조치",dated:true,
  help:"회의에서 결정한 후속조치별로 등록하세요. 보류 사유와 완료 근거는 비고에 남깁니다.",
  fields:[["회의일","date"],"안건","결정 사항","후속조치","담당 부서",["이행 기한","date"],["상태",["예정","진행","보류","완료"]],["비고","text",true]],
  key:r=>[r[0],r[1],r[3],r[4]],
  validate:([date,,,,,due,status,note],today)=>{
    if(date>today || date>due)return "회의일이 기준일이나 기한보다 늦습니다.";
    if(["보류","완료"].includes(status)&&!note)return "비고에 보류 사유 또는 완료 근거를 남기세요.";
  },
  analyze(rows,today) {
    const open=rows.filter(r=>r[6]!=="완료");
    const teams=new Map();
    for(const r of open)teams.set(r[4],(teams.get(r[4])||0)+1);
    const items=rows.map(([,topic,,action,team,end,status])=>{
      const d=days(end,today), closed=status==="완료";
      return {title:topic+" · "+action, status, rank:closed?Infinity:d, issue:!closed&&(status==="보류"||d<=3),
        info:closed?"조치 완료":team+" 미결 "+teams.get(team)+"건 · "+distance(d)};
    });
    return {items,metrics:{"미결":open.length,"미결 중 기한 경과":open.filter(r=>r[5]<today).length,"미결 중 보류":open.filter(r=>r[6]==="보류").length,"완료":rows.length-open.length}};
  }
};
