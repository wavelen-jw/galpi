const app = {
  id:"series",title:"통계 지표 비교",
  help:"동일한 지표·대상·단위·주기의 직전 관측치와 비교합니다. 막대는 그룹 내 절댓값의 상대 크기입니다. 직전 값이 0 이하이면 증감률은 표시하지 않습니다.",
  fields:["지표","대상","단위",["시점","period"],["관측값","signed"],"출처·판본"],
  key:r=>r.slice(0,4),
  analyze(rows) {
    const groups=new Map();
    const items=[],metrics={"계열":0,"증가":0,"감소":0,"동일":0};
    rows.forEach((row,index)=>{
      const key=JSON.stringify([...row.slice(0,3),row[3].length]);
      if(!groups.has(key))groups.set(key,[]);
      groups.get(key).push({row,index});
    });
    for(const group of groups.values()){
      metrics["계열"]++;
      group.sort((a,b)=>a.row[3].localeCompare(b.row[3]));
      const max=Math.max(...group.map(({row})=>Math.abs(row[4])));
      group.forEach(({row,index},i)=>{
        const [name,subject,unit,time,value]=row;
        const prev=group[i-1]?.row, delta=value-prev?.[4];
        const status=!prev?"첫 관측":delta>0?"증가":delta<0?"감소":"동일";
        if(prev)metrics[status]++;
        const changed=prev && prev[5]!==row[5];
        items[index]={title:name+" · "+subject+" · "+time, status, bar:max?Math.abs(value)/max:0,
          rank: -Number(time.replace("-","")), issue:!prev||prev[4]<=0||changed,
          info:fmt(value)+unit+(prev?" · "+prev[3]+" 대비 "+fmt(delta)+unit+" ("+
            (prev[4]>0?ratio(delta,prev[4]):"산출 제외")+")":" · 비교 기준 없음")+
            (changed?" · 출처·판본 변경 확인":"")};
      });
    }
    return {items,metrics};
  }
};
