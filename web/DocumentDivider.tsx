import { useImperativeHandle, type Ref, useLayoutEffect, useRef, useState } from "react";

// Share of the space remaining after both panes reach their minimum widths.
type Layout = "document" | "equal" | "chat";
export type SplitControl = { choose(layout: Layout): void };
const preference = "galpi-document-split-v2";
const clamp = (value: number) => Math.max(0, Math.min(1, value));

function initialPosition(): Layout | number {
  try {
    const saved = localStorage.getItem(preference);
    if (saved === "document" || saved === "equal" || saved === "chat") return saved;
    if (saved && Number.isFinite(Number(saved))) return clamp(Number(saved));
    // Preserve intentional custom splits, except old settings that open a
    // minimum-width document. New manual adjustments always take precedence.
    const old = localStorage.getItem("galpi-document-split");
    if (!saved && old && Number(old) >= 0 && Number(old) < .8) return Number(old);
  } catch { /* Browser storage is optional. */ }
  return "document";
}

export function DocumentDivider({ref}:{ref:Ref<SplitControl>}) {
  const divider = useRef<HTMLDivElement>(null);
  const active = useRef<{ pointer: number; offset: number } | null>(null);
  const [initial] = useState(initialPosition);
  const [layout,setLayout] = useState<Layout | "manual">(typeof initial==="number"?"manual":initial);
  const [position, setPosition] = useState(0);
  const current = useRef(typeof initial==="number"?initial:0);
  useLayoutEffect(() => {
    const handle = divider.current!;
    const panes = handle.parentElement!;
    function update(){
      const css=getComputedStyle(panes);
      const space=panes.clientWidth-handle.offsetWidth;
      const min=parseFloat(css.getPropertyValue("--chat-min"));
      const travel=space-min-parseFloat(css.getPropertyValue("--editor-min"));
      if (!(travel>0)) return;
      const chat=layout==="document" ? Math.max(min+8,space-window.innerWidth*.57) :
        space*(layout==="equal" ? .5 : .6);
      const next=layout==="manual"?current.current:clamp((chat-min)/travel);
      current.current=next;
      panes.style.setProperty("--chat-split",String(next));
      setPosition(next);
    }
    update();
    const observer=new ResizeObserver(update);
    observer.observe(panes);
    return () => {
      observer.disconnect();
      panes.style.removeProperty("--chat-split");
      if(!active.current)delete panes.dataset.resizing;
    };
  }, [layout]);

  function store(value:Layout|number=current.current) {
    try { localStorage.setItem(preference, String(value)); } catch { /* Optional preference. */ }
  }
  function choose(value: Layout) {
    setLayout(value);
    store(value);
  }
  useImperativeHandle(ref,()=>({choose}));

  function resize(value: number) {
    setLayout("manual");
    const next = clamp(value);
    current.current = next;
    divider.current?.parentElement?.style.setProperty("--chat-split", String(next));
    setPosition(next);
  }

  function finish(pointer: number) {
    if (active.current?.pointer !== pointer) return;
    active.current = null;
    const parent = divider.current?.parentElement;
    if (parent) delete parent.dataset.resizing;
    store();
  }

  // A focusable separator accepts pointer drags and the same moves from a keyboard.
  return <div className="document-divider" ref={divider} role="separator" tabIndex={0}
    aria-label="채팅과 온편집 너비 조절" aria-controls="chat-workspace"
    aria-orientation="vertical" aria-valuemin={0} aria-valuemax={100} aria-valuenow={Math.round(position * 100)}
    title="채팅과 온편집 너비 조절"
    onPointerDown={event => {
      if (event.button !== 0 || active.current) return;
      const handle = event.currentTarget;
      active.current = {pointer: event.pointerId, offset: event.clientX - handle.getBoundingClientRect().left};
      handle.setPointerCapture(event.pointerId);
      handle.parentElement!.dataset.resizing = "true";
      handle.focus();
      event.preventDefault();
    }}
    onPointerMove={event => {
      const drag = active.current;
      if (drag?.pointer !== event.pointerId) return;
      const handle = event.currentTarget;
      const panes = handle.parentElement!;
      const rect = panes.getBoundingClientRect();
      const css = getComputedStyle(panes);
      const chatMin = parseFloat(css.getPropertyValue("--chat-min"));
      const editorMin = parseFloat(css.getPropertyValue("--editor-min"));
      const travel = rect.width - chatMin - editorMin - handle.offsetWidth;
      if (travel > 0) resize((event.clientX - rect.left - drag.offset - chatMin) / travel);
    }}
    onPointerUp={event => finish(event.pointerId)}
    onPointerCancel={event => finish(event.pointerId)}
    onLostPointerCapture={event => finish(event.pointerId)}
    onDoubleClick={() => { choose("document"); }}
    onKeyDown={event => {
      const value = current.current;
      switch (event.key) {
        case "ArrowLeft": resize(value - 0.05); break;
        case "ArrowRight": resize(value + 0.05); break;
        case "Home": resize(0); break;
        case "End": resize(1); break;
        default: return;
      }
      event.preventDefault();
      store();
    }} />;
}
