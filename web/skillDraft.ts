import type {Fields, Skill} from "./PersonalSkills";
import type {SelectedTurn} from "./SkillSources";

export type Origin =
  | {type:"direct";text:string}
  | {type:"turn";chat:string;id:string;role:SelectedTurn["role"]}
  | {type:"file";id:string;name:string}
  | {type:"skill";key:string;sha256:string;title:string;prior?:Fields};
export type Rule = {text:string;refs:string[];bullet?:boolean;quotes?:Record<string,string>;status?:"pending"|"confirmed"};
export type Draft = {title:string;description:string;rules:Rule[];sources:Record<string,Origin>};
export const ruleText=(r:Rule)=>(r.bullet && r.text.trim()?"- ":"")+r.text;
export const rule=(text=""):Rule=>({text,refs:[]});

export const sections=(text:string)=>text.split(/\n(?=## )/).map(t=>rule(t));

export function validReport(text:string){
  const parts=text.split(/^## (1차 집필|2차 편집|출력 서식|한 쪽 분량)[ \t]*$/m);
  const headings=["1차 집필","2차 편집","출력 서식"];
  if(parts.length===9) headings.push("한 쪽 분량"); // Legacy personal skill.
  return parts.length===2*headings.length+1&&!parts[0].trim()&&headings
    .every((name,i)=>parts[2*i+1]===name&&parts[2*i+2].trim());
}

export function initial(item?:Pick<Skill,"title"|"description"|"prompt"|"documentStyle">):Draft {
  if(item?.documentStyle==="spoken" && item.prompt.startsWith("## 1차 집필\n")){
    const prompt=item.prompt.replace(/^## 1차 집필\n/,"").replace(/^## 2차 편집\s[\s\S]*?(?=^## 출력 서식$)/m,"");
    return {title:item.title,description:item.description,rules:sections(prompt),sources:{}};
  }
  if(item?.documentStyle==="public-report" || item?.documentStyle==="press" || item?.documentStyle==="spoken")
    return {title:item.title,description:item.description,rules:sections(item.prompt),sources:{}};
  const rules=(item?.prompt??"").split("\n").map(t=>t.startsWith("- ")?{...rule(t.slice(2)),bullet:true}:rule(t));
  return {title:item?.title??"",description:item?.description??"",rules,sources:{}};
}

// Split only a recognizable draft. Free-form replies must remain editable in full.
function draftFields(answer:string,original?:Skill):Fields {
  const lines=answer.trim().split(/\r?\n/);
  const title=lines[0].replace(/^#+\s*/,"").trim();
  if(/^#\s+/.test(lines[0])) {
    const rest=lines.slice(1).join("\n").trim();
    const usage=rest.match(/^(?:\*\*)?사용\s*시점(?:\*\*)?\s*[:：](?:\*\*)?[ \t]*(.*)\n/);
    const body=usage ? rest.slice(usage[0].length).trim() : rest;
    const prompt=body.replace(/^##\s+지침[ \t]*\n/,"").trim();
    if(prompt && (!usage || usage[1].trim()))return {title,description:usage?.[1].trim() || original?.description || "",prompt};
  }
  return {title:original?.title || title.slice(0,80),description:original?.description || "",prompt:answer};
}

export const labels={title:"이름",description:"사용 시점",prompt:"지침"};
export const fieldNames=Object.keys(labels) as (keyof Fields)[];

// Keep unchanged lines as anchors so an unintended rewording can be
// rejected independently of a requested addition. Fall back to one block
// on very fragmented text rather than allocating an unbounded matrix.
export function differences(before:string,after:string) {
  const a=before.split("\n"), b=after.split("\n");
  const parts:{before:string; after:string; restore:()=>string}[]=[];
  const add=(i:number,j:number,endA:number,endB:number)=>{
    if(i===endA && j===endB)return;
    const original=a.slice(i,endA);
    parts.push({before:original.join("\n"),after:b.slice(j,endB).join("\n"),
      restore:()=>[...b.slice(0,j),...original,...b.slice(endB)].join("\n")});
  };
  if(a.length*b.length>100_000){
    add(0,0,a.length,b.length);
    return parts;
  }
  const same=Array.from({length:a.length+1},()=>new Uint16Array(b.length+1));
  for(let i=a.length-1;i>=0;i--)for(let j=b.length-1;j>=0;j--)
    same[i][j]=a[i]===b[j] ? 1+same[i+1][j+1] : Math.max(same[i+1][j],same[i][j+1]);
  let i=0,j=0,x=0,y=0;
  while(i<a.length && j<b.length) {
    if(a[i]===b[j]){
      add(x,y,i,j);
      x=++i;
      y=++j;
    }else if(same[i+1][j]>=same[i][j+1])i++;
    else j++;
  }
  add(x,y,a.length,b.length);
  return parts;
}

// Tags are private review hints. Never concatenate them to the reusable prompt.
// Keep a source without a usable quotation visible for manual review.
export const cleanQuote=(s:string)=>s.replace(/\s+/g," ").trim();
export function parseDraft(answer:string,sources:Draft["sources"],original?:Skill):Draft {
  // Keep line breaks inside quotation hints out of the rule list.
  const joined=answer.replace(/«[^«»]*»/g,cleanQuote);
  const fields=draftFields(joined,original);
  const rules:Rule[]=[];
  // A model may give the origin once, outside the guillemets. Keep such
  // quotations private even if the link is ambiguous or incomplete.
  const strip=(t:string)=>t.split(/«\s*[A-Z]\d+\s*[|｜:：]/i)[0]
    .replace(/(?:\s*\[\s*[TDPS]\d+(?:[\s,，·]+[TDPS]\d+)*\s*\])+\s*(?:«.*)?$/i,"").trim();
  for(const line of fields.prompt.replace(/\r?\n\s*(?=«)/g," ").split(/\r?\n/)){
    const plain=strip(line);
    const text=plain.replace(/^[-*•]\s+/,"").trim();
    if(!text)continue;
    const tail=line.trim().slice(plain.length);
    const refs=new Set<string>();
    const quotes:Record<string,string>={};
    const labels=tail.split("«")[0].toUpperCase().match(/[TDPS]\d+/g)??[];
    for(const id of labels){
      if(Object.hasOwn(sources,id))refs.add(id);
    }
    for(const m of tail.matchAll(/«\s*(?:([A-Z]\d+)\s*[|｜:：])?([^«»]*)»/gi)){
      const id=m[1]?.toUpperCase()??(labels.length===1?labels[0]:""), q=cleanQuote(m[2]);
      if(!Object.hasOwn(sources,id))continue;
      refs.add(id);
      if(q && q.length<=200 && !quotes[id])quotes[id]=q;
    }
    rules.push({text,bullet:/^[-*•]\s+/.test(plain),refs:[...refs],quotes});
  }
  return {title:strip(fields.title),description:strip(fields.description),rules,sources};
}

// Match verbatim except for whitespace, preserving the exact span in the
// original text. A model paraphrase must not be presented as a matched quote.
export function exactSpan(body:string,quote:string){
  const q=cleanQuote(quote);
  if(!q || q.length>200)return;
  const term=q.replace(/[.*+?^${}()|[\]\\]/g,"\\$&").replaceAll(" ","\\s+");
  const match=new RegExp(term).exec(body);
  if(match)return {start:match.index,end:match.index+match[0].length};
}

export function sameOrigin(a:Origin,b:Origin) {
  switch(a.type) {
    case "direct":return b.type==="direct" && a.text===b.text;
    case "file":return b.type==="file" && a.id===b.id;
    case "skill":return b.type==="skill" && a.key===b.key && a.sha256===b.sha256;
    case "turn":return b.type==="turn" && a.chat===b.chat && a.id===b.id && a.role===b.role;
  }
}

// A selection reorder, or a subsequent edit to the direct request, must not
// redirect links in an already generated draft.
export function withAvailable(sources:Draft["sources"],available:Draft["sources"]){
  const pool={...sources};
  for(const [key,origin] of Object.entries(available)){
    if((pool[key] && sameOrigin(pool[key],origin)) || Object.values(pool).some(item=>sameOrigin(item,origin)))continue;
    let alias=key;
    for(let n=1;Object.hasOwn(pool,alias);n++)alias=key[0]+n;
    pool[alias]=origin;
  }
  return pool;
}

export function setEvidence(r:Rule,previous?:string,id?:string,quote?:string):Rule {
  const refs=r.refs.filter(ref=>ref!==previous);
  const quotes={...r.quotes};
  if(previous)delete quotes[previous];
  if(id && quote){
    refs.splice(previous?r.refs.indexOf(previous):refs.length,0,id);
    quotes[id]=cleanQuote(quote);
  }
  return {...r,refs,quotes,status:refs.length?"pending":undefined};
}
