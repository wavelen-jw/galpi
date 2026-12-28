// Mark a single changed range, including intervening unchanged text if
// multiple edits occur in the same clause. Keep the full pair visible.
function change(before,after){
  const a=Array.from(before), b=Array.from(after);
  let start=0,end=0;
  const length=Math.min(a.length,b.length);
  while(start<length && a[start]===b[start])start++;
  while(end<length-start && a[a.length-1-end]===b[b.length-1-end])end++;
  return [a,b].map(chars=>[chars.slice(0,start),chars.slice(start,chars.length-end),
    chars.slice(chars.length-end)].map(part=>part.join("")));
}
const app = {
  id:"clauses",title:"신구조문 대조",
  help:"공개된 조문을 한 항씩 대응시켜 입력하세요. 신설·삭제는 한쪽을 비웁니다. 처음부터 마지막 차이까지 한 구간을 강조합니다. 법적 판단은 직접 확인하세요.",
  fields:["조문 번호","출처·판본",["현행","memo",true],["개정안","memo",true],["영향·조치","text",true],["검토",["미검토","협의 중","확인"]]],
  key:r=>r[0],
  validate:([,,a,b,note,status])=>{
    if(!a&&!b)return "현행 또는 개정안을 입력하세요.";
    if(status==="확인"&&a!==b&&!note)return "변경 영향을 기록한 후 확인하세요.";
  },
  analyze(rows) {
    const metrics={"신설":0,"삭제":0,"개정":0,"동일":0,"검토 필요":0};
    const items=rows.map(([title,,a,b,,review])=>{
      const status=!a?"신설":!b?"삭제":a===b?"동일":"개정";
      const issue=review!=="확인";
      metrics[status]++;
      if(issue)metrics["검토 필요"]++;
      return {title,status,issue,info:"검토 상태 "+review,highlight:change(a,b)};
    });
    return {items,metrics};
  }
};
