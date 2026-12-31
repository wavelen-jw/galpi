// Text-only, nested-dialog-safe decision prompt. Return focus on cancel and Escape.
export function decide(title:string,body="",yes="확인"){
  return new Promise<boolean>(resolve=>{
    const d=document.createElement("dialog");
    d.className="lab-decision";d.setAttribute("aria-label",title);
    const h=document.createElement("h2"),p=document.createElement("p"),actions=document.createElement("div");
    h.textContent=title;p.textContent=body;actions.className="actions";
    for(const [i,text] of ["취소",yes].entries()){
      const b=document.createElement("button");b.type="button";b.className=i?"primary":"secondary";
      b.textContent=text;b.onclick=()=>d.close(i?"yes":"no");actions.append(b);
    }
    d.onclose=()=>{d.remove();resolve(d.returnValue==="yes");};
    d.append(h,p,actions);document.body.append(d);d.showModal();
  });
}
