import {useId, useRef, useState} from "react";
import type {ClipboardEvent, CompositionEvent, FormEvent} from "react";

type Field=HTMLInputElement|HTMLTextAreaElement;

// Keep native maxlength, undo and IME handling. Match the browser's UTF-16 count.
export function useTextLimit(value:string,max:number){
  const id=useId();
  const [overflow,setOverflow]=useState(false);
  const room=useRef(max);
  function available(el:Field){
    return max-el.value.length+(el.selectionEnd??0)-(el.selectionStart??0);
  }
  const input={
    maxLength:max,
    "aria-describedby":id,
    onPaste(e:ClipboardEvent<Field>){
      const text=e.clipboardData.getData("text/plain").replace(/\r\n?|\n/g,e.currentTarget.tagName==="INPUT"?"":"\n");
      setOverflow(text.length>available(e.currentTarget));
    },
    onCompositionStart(e:CompositionEvent<Field>){
      room.current=available(e.currentTarget);
    },
    onCompositionEnd(e:CompositionEvent<Field>){
      setOverflow(e.data.length>room.current);
    },
    onBeforeInput(e:FormEvent<Field>){
      const data=(e.nativeEvent as InputEvent).data;
      if(data)setOverflow(data.length>available(e.currentTarget));
    },
    onKeyDown(){setOverflow(false);},
  };
  const hint=<small id={id} style={{textAlign:"right",overflowWrap:"anywhere"}}>
    <span role="status">{overflow&&"한도 초과로 일부 글자가 입력되지 않았습니다. "}</span>
    {value.length}/{max}자
  </small>;
  return {input,hint};
}
