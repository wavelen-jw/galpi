// The embedded reader handles Polyline/Polyline16. Split PolyPolyline records into
// equivalent, independent polylines without changing the pen, transforms or clip.
export function singleLines(input:Uint8Array):Uint8Array {
  const view=new DataView(input.buffer,input.byteOffset,input.byteLength);
  const word=(at:number)=>view.getUint32(at,true);
  if(input.length<88||word(0)!==1||word(40)!==0x464d4520||word(48)!==input.length)return input;
  const parts:Uint8Array[]=[];
  let bytes=input.length,records=0,extra=0,last=0,lines=0;
  const invalid=()=>{throw Error("editor_template");};
  for(let at=0;at<input.length;){
    const kind=word(at),size=word(at+4);
    if(size<8||size%4||size>input.length-at||++records>500000)invalid();
    if(kind===90||kind===7){
      if(size<32)invalid();
      const count=word(at+24),total=word(at+28),stride=kind===90?4:8;
      if(!count||32+count*4+total*stride!==size||(lines+=count)>80000)invalid();
      if(last<at)parts.push(input.subarray(last,at));
      let points=at+32+count*4;
      for(let i=0;i<count;i++){
        const n=word(at+32+i*4),end=points+n*stride;
        if(n<2||end>at+size)invalid();
        const line=new Uint8Array(28+n*stride);
        const header=new DataView(line.buffer);
        header.setUint32(0,kind===90?86:4,true);
        header.setUint32(4,line.length,true);
        line.set(input.subarray(at+8,at+24),8);
        header.setUint32(24,n,true);
        line.set(input.subarray(points,end),28);
        parts.push(line);
        points=end;
      }
      if(points!==at+size)invalid();
      bytes+=count*24-32;
      extra+=count-1;
      last=at+size;
    }
    at+=size;
  }
  if(!last)return input;
  if(records!==word(52)||bytes>40*1024**2)invalid();
  const result=new Uint8Array(bytes);
  let offset=0;
  for(const part of parts){result.set(part,offset);offset+=part.length;}
  result.set(input.subarray(last),offset);
  const header=new DataView(result.buffer);
  header.setUint32(48,bytes,true);
  header.setUint32(52,records+extra,true);
  return result;
}

// The reader emits the two halves of a WMF mask as adjacent SVG images.
// Recover only operations that can be paired with their original records.
export function wmfLayers(data:Uint8Array,svg:string){
  const view=new DataView(data.buffer,data.byteOffset,data.byteLength);
  const u16=(n:number)=>view.getUint16(n,true);
  const u32=(n:number)=>view.getUint32(n,true);
  const header=data.length>=22&&u32(0)===0x9ac6cdd7?22:0;
  if(data.length<header+18||u16(header+2)!==9||u32(header+6)*2!==data.length-header)return svg;
  const images:number[]=[],shades=new Map<string,number>(),labels=new Map<string,string>();
  const decoder=new TextDecoder("euc-kr",{fatal:true});
  let density:number|undefined,previous="",pending="",records=0;
  for(let at=header+18;at+6<=data.length;){
    const size=u32(at)*2,op=u16(at+4);
    if(size<6||size>data.length-at||++records>200000)return svg;
    if(op===0xb41&&size>=10)images.push(u32(at+6));
    if(op===0x142){
      density=undefined;
      // 8x8 black/white DIB pattern, padded to a DWORD per row.
      if(size===90&&u32(at+10)===40&&u32(at+14)===8&&u32(at+18)===8&&u16(at+24)===1
         &&u32(at+26)===0&&u32(at+50)===0&&u32(at+54)===0xffffff){
        let ink=0;
        for(let i=at+58;i<at+90;i+=4)for(let bit=1;bit<256;bit*=2)if(!(data[i]&bit))ink++;
        density=ink/64;
      }
    }
    if(op===0x940&&size===24){
      const key=[22,20,18,16].map(n=>view.getInt16(at+n,true)).join(",");
      const rop=u32(at+6);
      // XOR, AND pattern, XOR at the same bounds is a stippled brush.
      if(rop===0x5a0049&&pending===key&&density!==undefined)shades.set(key,density);
      pending=rop===0xa000c9&&previous===key?key:"";
      previous=rop===0x5a0049?key:"";
    }
    if(op===0xa32&&size>=16&&u16(at+12)===0){
      const n=u16(at+10);
      // A double-byte label with explicit zero advance for each trailing byte.
      if(n>=2&&n<=512&&n%2===0&&size===14+3*n){
        const raw=data.subarray(at+14,at+14+n);
        if(raw.every((v,i)=>i%2?u16(at+14+n+2*i)===0:v>=128)){
          try{
            const label=decoder.decode(raw);
            if(/^[가-힣]+$/.test(label))labels.set(String.fromCharCode(...raw),label);
          }catch{ /* Keep the original glyphs if the encoding is ambiguous. */ }
        }
      }
    }
    at+=size;
  }
  const split=svg.lastIndexOf("</defs>")+7;
  if(split<7)return svg;
  let body=svg.slice(split);
  if(labels.size)body=body.replace(/(?:<tspan [^>]*>[^<]*<\/tspan>)+/g,
    text=>labels.get(text.replace(/<[^>]*>/g,""))??text);
  if(shades.size)body=body.replace(/<rect [^>]*>/g,tag=>{
    const key=["x","y","width","height"].map(k=>tag.match(new RegExp(' '+k+'="(-?\\d+)"'))?.[1]).join(",");
    const opacity=shades.get(key);
    return opacity!==undefined&&tag.includes('fill="#000000"')&&!tag.includes('opacity=')?
      tag.replace("<rect ",'<rect fill-opacity="'+opacity+'" '):tag;
  });
  if(images.length&&images.length===body.match(/<image /g)?.length){
    let i=0;
    body=body.replace(/<image [^>]*><\/image>/g,tag=>{
      const index=i++;
      if(images[index]===0xee0086&&images[index+1]===0x8800c6)
        return '<mask maskUnits="userSpaceOnUse" id="labMask'+index+'">'+tag+'</mask>';
      if(images[index]===0x8800c6&&images[index-1]===0xee0086)
        return '<g mask="url(#labMask'+(index-1)+')">'+tag+'</g>';
      return tag;
    });
  }
  return svg.slice(0,split)+body;
}
