import type {Fields, Skill} from "./PersonalSkills";
import type {SelectedTurn} from "./SkillSources";

export type Origin =
  | {type:"direct";text:string}
  | {type:"turn";chat:string;id:string;role:SelectedTurn["role"]}
  | {type:"file";id:string;name:string}
  | {type:"skill";key:string;sha256:string;title:string};
export type Rule = {text:string;refs:string[];bullet?:boolean};
export type Draft = {title:string;description:string;rules:Rule[];sources:Record<string,Origin>};
export const ruleText=(r:Rule)=>(r.bullet && r.text.trim()?"- ":"")+r.text;
export const rule=(text=""):Rule=>({text,refs:[]});

export function initial(item?:Skill):Draft {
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

// Resolve only the model's trailing source tokens against the generation-time
// snapshot. A later change of source order must never retarget an old rule.
export function parseDraft(answer:string,sources:Draft["sources"],original?:Skill):Draft {
  const {title,description,prompt}=draftFields(answer,original);
  const rules=prompt.split(/\r?\n/).filter(t=>t.trim()).map(line=>{
    const tail=line.match(/(?:\s*\[\s*[TDPS]\d+(?:[\s,，·]+[TDPS]\d+)*\s*\])+\s*$/i);
    const ids=tail?.[0].toUpperCase().match(/[TDPS]\d+/g)??[];
    const text=line.slice(0,tail?.index??line.length).replace(/^\s*[-*•]\s+/,"").trim();
    return {text,bullet:!!text && /^\s*[-*•]\s+/.test(line),refs:[...new Set(ids.filter(id=>Object.hasOwn(sources,id)))]};
  });
  return {title,description,rules,sources};
}
