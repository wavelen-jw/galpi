import {useMemo} from "react";

// Keep every original code point (including gaps, CR/LF and punctuation).
// One alignment drives both panes so that repeated words cannot be matched twice.
type Span = {text:string; changed:boolean};
const tokens=(text:string)=>text.match(/\d+(?:[.,]\d+)*(?:명|건|원|개|일|월|년|회|시간|분|%)?|[\p{L}\p{M}]+|\s+|./gu)??[];
export function wordChanges(before:string,after:string):[Span[],Span[]] {
  if(before===after)return [[{text:before,changed:false}],[{text:after,changed:false}]];
  const a=tokens(before),b=tokens(after);
  const left:Span[]=[],right:Span[]=[];
  function write(out:Span[],text:string,changed:boolean){
    if(!text)return;
    const prev=out.at(-1);
    if(prev && prev.changed===changed)prev.text+=text;
    else out.push({text,changed});
  }
  function same(text:string){write(left,text,false);write(right,text,false);}
  let start=0, end=0;
  const size=Math.min(a.length,b.length);
  while(start<size && a[start]===b[start])same(a[start++]);
  while(end<size-start && a[a.length-end-1]===b[b.length-end-1])end++;
  const n=a.length-end-start, m=b.length-end-start, width=m+1;
  // Limit the alignment matrix to 1 MiB. Preserve the full unmatched middle
  // when the texts are too large for a fine-grained comparison.
  if(!n||!m||(n+1)*width>262144){
    write(left,a.slice(start,start+n).join(""),true);
    write(right,b.slice(start,start+m).join(""),true);
  }else{
    const lcs=new Uint32Array((n+1)*width);
    for(let i=n-1;i>=0;i--){
      for(let j=m-1;j>=0;j--){
        const k=i*width+j;
        lcs[k]=a[start+i]===b[start+j]?1+lcs[k+width+1]:Math.max(lcs[k+1],lcs[k+width]);
      }
    }
    for(let i=0,j=0;i<n||j<m;){
      const k=i*width+j;
      if(i<n&&j<m&&a[start+i]===b[start+j]){same(a[start+i]);i++;j++;}
      else if(i<n&&(j===m||lcs[k+width]>=lcs[k+1]))write(left,a[start+i++],true);
      else write(right,b[start+j++],true);
    }
  }
  for(let i=a.length-end;i<a.length;i++)same(a[i]);
  return [left,right];
}

export function RevisionText({before,after,side}:{before:string;after:string;side:"before"|"after"}){
  const parts=useMemo(()=>wordChanges(before,after),[before,after])[side==="before"?0:1];
  return <span className={"revision-text revision-"+side}>{parts.map((s,i)=>
    s.changed?<mark key={i}><strong>{s.text}</strong></mark>:s.text)}</span>;
}
