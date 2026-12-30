export function fitComposerHeight(field:HTMLTextAreaElement){
  const scroll=field.scrollTop;
  field.style.height="auto";
  const borders=field.offsetHeight-field.clientHeight;
  field.style.height=(field.scrollHeight+borders+1)+"px";
  field.scrollTop=field.selectionEnd===field.value.length?field.scrollHeight:scroll;
}

// Split view, panel dragging and placeholder changes can all reflow an unchanged draft.
export function watchComposerHeight(field:HTMLTextAreaElement) {
  let width=-1;
  const fit=()=>fitComposerHeight(field);
  const observer=new ResizeObserver(([entry])=>{
    if(entry.contentRect.width===width)return;
    width=entry.contentRect.width;
    fit();
  });
  const hint=new MutationObserver(fit);
  observer.observe(field);
  hint.observe(field,{attributeFilter:["placeholder"]});
  window.addEventListener("resize",fit);
  document.fonts.addEventListener("loadingdone",fit);
  fit();
  return ()=>{
    observer.disconnect();
    hint.disconnect();
    window.removeEventListener("resize",fit);
    document.fonts.removeEventListener("loadingdone",fit);
  };
}
