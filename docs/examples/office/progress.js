const app = {
  id:"progress",title:"사업 추진실적", dated:true,
  help:"실적이 높을수록 좋은 누적 지표용입니다. 전체 달성률은 지표별 최대 100%에 상대 가중치를 적용합니다. 가중 달성률(%) = Σ(상한 적용 달성률(%) × 가중치) ÷ Σ가중치.",
  fields:["사업","지표","단위",["목표","positive"],["누적 실적","amount"],["가중치","positive"],["마감일","date"]],
  key:r=>r.slice(0,2),
  analyze(rows,today) {
    let score=0, weight=0, late=0, done=0;
    const items=rows.map(([task,name,unit,target,actual,w,end])=>{
      const rate=actual/target, d=days(end,today);
      score+=Math.min(rate,1)*w;
      weight+=Number(w);
      if(rate>=1)done++;else if(d<0)late++;
      return {title:task+" · "+name, rank:d, status:rate>=1?"달성":d<0?"지연":"추진 중",
        issue:rate<1, bar:Math.min(1,rate),
        info:ratio(actual,target)+" · 부족분 "+fmt(Math.max(0,target-actual))+unit+" · "+distance(d)};
    });
    return {items,metrics:{"가중 달성률":ratio(score,weight),"가중치 합":fmt(weight),"달성":done,"현재 목표 미달":rows.length-done,"지연":late}};
  }
};
