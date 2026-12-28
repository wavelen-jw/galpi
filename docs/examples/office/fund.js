const app = {
  id:"fund", title:"예산 집행 검토",
  help:"세부 사업·비목마다 한 줄씩 입력하세요. 미지급 약정은 지출액과 중복 없이 입력합니다. 가용액 = 배정 − 지출 − 미지급 약정 (원).",
  fields:["세부 사업","비목",["배정액","won"],["지출액","won"],["미지급 약정","won"]],
  key:r=>r.slice(0,2),
  analyze(rows) {
    const totals=[0n,0n,0n];
    const items=rows.map(([task,kind,a,b,c])=>{
      [a,b,c].forEach((n,i)=>totals[i]+=BigInt(n));
      const free=a-b-c;
      return {title:task+" · "+kind, issue:free<0, rank:free,
        status:free<0?"초과":"가용 "+fmt(free)+"원",
        info:"집행률 "+ratio(b,a)+" · 잔액 "+fmt(a-b)+"원 · 가용액 "+fmt(free)+"원"};
    });
    const [a,b,c]=totals;
    return {items, metrics:{"총 배정":fmt(a)+"원","총 지출":fmt(b)+"원","집행률":ratio(Number(b),Number(a)),"총 약정":fmt(c)+"원","총 가용액":fmt(a-b-c)+"원","초과 비목":items.filter(x=>x.issue).length}};
  }
};
