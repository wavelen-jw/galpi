export type Person={name:string;dept:string;email:string;group?:string};
export function label(p:Person){return p.name+(p.dept?" ("+p.dept+")":"");}
export function valid(p:Person){
  return !!p.name.trim()&&/^[\p{L}\p{N}_ .·()@+-]{1,48}$/u.test(p.name)&&/^[\p{L}\p{N}_ .·()&/-]{0,64}$/u.test(p.dept)&&
    /^[\p{L}\p{N}_.+%-]+@[\p{L}\p{N}_-]+(?:\.[\p{L}\p{N}_-]+)+$/u.test(p.email)&&p.email.length<=180;
}
export function splitContacts(text:string){
  const people:Person[]=[],errors:string[]=[];
  for(const line of text.trim().split(/[;\n,，]+/)){
    const clean=line.trim();
    if(!clean)continue;
    const match=clean.match(/[\p{L}\p{N}_.+%-]+@[\p{L}\p{N}_.-]+/gu);
    if(match?.length!==1){errors.push(clean);continue;}
    const email=match[0].toLowerCase(),rest=clean.replace(match[0],"").replace(/[<>"']/g,"").trim();
    const parts=rest.split(/\t+/);
    const dept=rest.match(/\(([^()]+)\)/)?.[1]??parts[1]??"";
    const row={email,name:parts[0].replace(/\([^()]+\)/g,"").trim()||email.split("@")[0],dept:dept.trim()};
    if(valid(row))people.push(row);else errors.push(clean);
  }
  return {people,errors};
}
export function parseCSV(text:string){
  const rows:string[][]=[];let quote=false,cell="",row:string[]=[];
  for(let i=0;i<=text.length;i++){
    const c=text[i]??"\n";
    if(c==='"'){
      if(quote&&text[i+1]==='"'){cell+='"';i++;}else quote=!quote;
    }else if(!quote&&[",","\t","\n"].includes(c)){
      row.push(cell.trim());cell="";
      if(c==="\n"){if(row.some(Boolean))rows.push(row);row=[];}
    }else if(c!=="\r")cell+=c;
  }
  const head=rows.shift()?.map(h=>h.toLowerCase().replace(/[\s_-]/g,""))??[];
  const col=(...options:string[])=>head.findIndex(h=>options.includes(h));
  const mail=col("email","이메일","메일","이메일주소","전자우편","메일주소","이메일1","email1value");
  if(quote||mail<0)throw Error("첫 줄에 이름, 부서, 이메일, 그룹 열이 있는 UTF-8 CSV를 선택하세요.");
  const result=rows.map(r=>({email:r[mail]?.toLowerCase()??"",name:r[col("이름","성명","name","담당자")]||r[mail]?.split("@")[0]||"",
    dept:r[col("dept","department","소속","부서","부서명","기관","회사명")]??"",group:r[col("그룹","group","그룹명")]??""}));
  if(!result.length||result.length>3000||result.some(p=>!valid(p)))throw Error("주소록의 이메일과 이름을 확인하세요. 한 번에 3,000명까지 불러옵니다.");
  return result;
}
