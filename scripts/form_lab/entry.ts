export type Inputs=Record<string,string>;
export function parse(text:string,names:string[]){
  const values:Inputs=Object.create(null),rest:string[]=[],dates:string[]=[];
  let heading=false,lead=true;
  for(const line of text.split(/\r?\n/)){
    const title=line.match(/^#{1,2}\s+(.+)/);
    if(title&&!heading){values.제목=title[1];heading=true;continue;}
    const pair=line.match(/^([^#|:：]{1,64})[:：]\s*(.+)$/);
    if(pair&&(!heading||names.includes(pair[1].trim()))){
      const label=pair[1].trim(),value=pair[2];
      if(/^(온라인|지면) 보도$/.test(label)){
        dates.push(line);
        values[label.split(" ")[0]+"시점"]=value;
      }else values[label]=value;
    }else if(heading&&lead&&line.startsWith("- ")){
      values.부제=[values.부제,line.slice(2)].filter(Boolean).join("\n");
    }else{
      if(heading)lead=false;
      rest.push(line);
    }
  }
  if(dates.length&&names.includes("보도시점"))values.보도시점=dates.join("\n");
  if(rest.join("").trim())values.본문=rest.join("\n").trim();
  values.전체=text;
  return values;
}
export function serialize(fields:Inputs,names:string[]){
  if(names.length===1&&names[0]==="전체")return fields.전체||"";
  return [...names.filter(k=>Object.hasOwn(fields,k)&&!["제목","부제","본문"].includes(k)&&fields[k]).map(k=>k+": "+fields[k]),
    fields.제목?"## "+fields.제목:"",...(fields.부제||"").split("\n").filter(Boolean).map(x=>"- "+x),"",fields.본문].join("\n").trim();
}
