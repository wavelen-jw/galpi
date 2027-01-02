import { SERVICE_NAME } from "./serviceName";
import { useCallback, useEffect, useId, useLayoutEffect, useRef, type ReactNode } from "react";

// For event props of memoized lists only. A click must use the latest
// committed editor, session and draft even when the list did not change.
export function useAction<Args extends unknown[], Result>(fn: (...args: Args) => Result) {
  const current = useRef(fn);
  useLayoutEffect(() => { current.current = fn; });
  return useCallback((...args: Args) => current.current(...args), []);
}

// Shared line icons stay local, including on networks without a font or icon CDN.
const paths = {
  collaborate:"M9 19H3v-2a5 5 0 0 1 7-4.6M12 7a3.5 3.5 0 1 1-7 0 3.5 3.5 0 1 1 7 0ZM12 20l1-4 7-7 3 3-7 7-4 1Z",
  fillForm:"M5 3h14a1 1 0 0 1 1 1v16a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1ZM8 8l1 1 2-2m3 1h2m-8 5h8m-8 4h5",
  collectFiles:"M12 2v10m-4-4 4 4 4-4M6 7H4l-2 8v5a1 1 0 0 0 1 1h18a1 1 0 0 0 1-1v-5l-2-8h-2M2 15h6l1 2h6l1-2h6",
  fileDrawer:"M3 7h18v14H3zM2 3h20v4H2zM9 11h6",
  upload:"M12 16V3m-6 6 6-6 6 6M4 15v5h16v-5",
  cabinet:"M3 5h18v14H3zM3 12h18M10 8h4m-4 7h4",
  bell:"M5 10a7 7 0 0 1 14 0c0 5 2 5 2 7H3c0-2 2-2 2-7Zm5 10a2.5 2.5 0 0 0 4 0",
  tiles:"M4 4h6v6H4zM14 4h6v6h-6zM4 14h6v6H4zM14 14h6v6h-6z",
  rows:"M4 6h16M4 12h16M4 18h16",

  plug:"M8 3v5m8-5v5M5 8h14v3a7 7 0 0 1-14 0V8Zm7 10v3",
  globe:"M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0ZM3 12h18M12 3q-8 9 0 18 8-9 0-18Z",
  memoEdit:"M12 4H5a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2h13a2 2 0 0 0 2-2v-7M9 15l1-4 9-9 3 3-9 9-4 1Z",
  plus:"M12 4v16M4 12h16",
  dots:"M5 12h.01M12 12h.01M19 12h.01",
  pin:"M8 3h8l-1 7 4 4v1H5v-1l4-4-1-7ZM12 15v6",
  clock:"M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0ZM12 7v5l4 2",
  personalize:"M4 6h5m4 0h7M4 12h10m4 0h2M4 18h2m4 0h10M13 6a2 2 0 1 1-4 0 2 2 0 1 1 4 0Zm5 6a2 2 0 1 1-4 0 2 2 0 1 1 4 0Zm-8 6a2 2 0 1 1-4 0 2 2 0 1 1 4 0Z",
  minimize:"M5 12h14",
  collapse:"M9 4v5H4M20 9h-5V4M15 20v-5h5M4 15h5v5",
  expand:"M4 9V4h5M15 4h5v5M20 15v5h-5M9 20H4v-5",
  editor:"M9 20H4a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h16a2 2 0 0 1 2 2v3M9 4v16m3 1 1-4 6.6-6.6a1.95 1.95 0 0 1 2.8 2.8L16 20Z",
  info:"M22 12a10 10 0 1 1-20 0 10 10 0 0 1 20 0M12 11v5m0-9v.5",
  right:"m9 5 7 7-7 7",
  up:"m6 15 6-6 6 6",
  undo:"M9 5 3 11l6 6M3 11h11a7 7 0 0 1 7 7",
  redo:"m15 5 6 6-6 6m6-6H10a7 7 0 0 0-7 7",
  panel: "M5 4h14a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2ZM9 4v16",
  compose: "M11 4H5a2 2 0 0 0-2 2v13a2 2 0 0 0 2 2h13a2 2 0 0 0 2-2v-6M17 3a2.82 2.82 0 0 1 4 4L12 16l-5 1 1-5ZM15 5l4 4",
  search: "M18 10.5A7.5 7.5 0 1 1 3 10.5a7.5 7.5 0 0 1 15 0Zm-2 5.5 5 5",
  archive: "M3 4h18v4H3zM5 8v12h14V8m-9 4h4",
  lock: "M6 10h12a1 1 0 0 1 1 1v9a1 1 0 0 1-1 1H6a1 1 0 0 1-1-1v-9a1 1 0 0 1 1-1ZM8 10V7a4 4 0 0 1 8 0v3m-4 4v3",
  chat: "M20.6 12.5a8.3 8.3 0 0 1-8.6 8 10 10 0 0 1-4-.9L3 21l1.4-4.7a8.2 8.2 0 0 1-1-4.3 8.6 8.6 0 0 1 17.2.5Z",
  folder: "M3 6a2 2 0 0 1 2-2h5l2.5 3H19a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2Zm0 4h18",
  report: "M4 4v16h16M9 15v-4m5 4V5m5 10V8",
  book: "M12 6C9 4 6 4 2 4.5v14C6 18 9 18 12 20c3-2 6-2 10-1.5v-14C18 4 15 4 12 6Zm0 0v14",
  external: "M6 18 18 6M7 6h11v11",
  people:"M15 20v-2a5 5 0 0 0-5-5H7a5 5 0 0 0-5 5v2M12 7a3.5 3.5 0 1 1-7 0 3.5 3.5 0 0 1 7 0ZM16 4a3.5 3.5 0 0 1 0 7M18 14a5 5 0 0 1 4 5v1",
  user: "M16 8a4 4 0 1 1-8 0 4 4 0 1 1 8 0ZM4.5 20c.6-7 14.4-7 15 0",
  mail: "M4 5h16a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2ZM3 7l9 6 9-6",
  logout: "M10 4H5a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h5m6-13 5 5-5 5m5-5H9",
  help: "M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0ZM9.3 9a2.8 2.8 0 0 1 5.4.8c0 2.2-2.7 2.2-2.7 4M12 17h.01",
  down: "m6 9 6 6 6-6",
  bottom: "M12 4v16m-7-7 7 7 7-7",
  arrow: "M4 12h16m-7 7 7-7-7-7",
  send: "M12 20V4m-7 7 7-7 7 7",
  stop: "M6 6h12v12H6z",
  cross: "m6 6 12 12M6 18 18 6",
  check: "m4 12 5 5L20 6",
  shield: "m12 3 8 3v5c0 5-4.5 9-8 10-3.5-1-8-5-8-10V6zM9 12l2 2 4-4",
  file: "M14 3H6a1 1 0 0 0-1 1v16a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1V8zm0 0v6h5M9 13h6m-6 4h4",
  clip: "M20 11 11 20a6 6 0 0 1-8-9l9-8a4 4 0 0 1 5.5 6L9 17a2 2 0 0 1-3-3l8-7",
  pen: "m15 5 4 4M4 16 17 3a2.85 2.85 0 0 1 4 4L8 20l-5 1ZM14 21h7",
  copy: "M10 8h9a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2h-9a2 2 0 0 1-2-2v-9a2 2 0 0 1 2-2Zm-7 8V5a2 2 0 0 1 2-2h11",
  download: "M12 3v12m-5-5 5 5 5-5M4 15v4a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-4",
  refresh: "M20 10a8.3 8.3 0 0 0-14-4L3 9m0-5v5h5m-4 5a8.3 8.3 0 0 0 14 4l3-3m0 5v-5h-5",
  quote: "M10 5v7c0 4-2 6-6 7v-3c2-.5 3-2 3-4H3V5Zm11 0v7c0 4-2 6-6 7v-3c2-.5 3-2 3-4h-4V5Z",
  trash: "M3 6h18m-13 0 1-3h6l1 3M5.5 6 7 21h10l1.5-15M10 10l.3 7m3.7-7-.3 7",
};
export type SymbolName = keyof typeof paths;
export function Icon({ name, size = 19 }: { name: SymbolName; size?: number }) {
  return <svg aria-hidden="true" width={size} height={size} viewBox="0 0 24 24" fill={name === "stop" ? "currentColor" : "none"} stroke="currentColor" strokeWidth={name === "dots" ? 3 : 1.75} strokeLinecap="round" strokeLinejoin="round"><path d={paths[name]} /></svg>;
}

const emblem = new URL("./galpi.svg", import.meta.url).href;

export function Brand({ size = 30 }: { size?: number }) {
  return <img src={emblem} width={size} height={size} alt="" className="emblem"/>;
}

export function ServiceLabel() {
  return <>{SERVICE_NAME} <span className="service-beta" lang="en">BETA</span></>;
}

export function ServiceWordmark({ size }: { size: number }) {
  return <><Brand size={size}/><ServiceLabel/></>;
}

export function WelcomeBook() {
  return <div className="welcome-book" aria-hidden="true">
    <svg viewBox="0 0 150 82" fill="none">
      <path d="M31 16q0 10 10 11-10 0-10 10 0-10-10-10 10-1 10-11Z" fill="#ffae69"/>
      <path d="M123 35q1 12 13 13-12 1-13 13-1-12-13-13 12-1 13-13Z" fill="#7db7fc"/>
      <path d="M108 15V5m-5 5h10M37 53v8m-4-4h8" stroke="#5a98f5" strokeWidth="2.4" strokeLinecap="round"/>
      <circle cx="18" cy="47" r="2.4" fill="#96cafa"/>
      <circle cx="131" cy="21" r="2.4" fill="#ffae69"/>
    </svg>
    <Brand size={66}/>
  </div>;
}

// A page can defer sidebar navigation while it confirms unsaved input.
export type LeaveTool = (next:()=>void)=>void;

export function Modal({ docked=false, title, navigation, close, back, children, variant = "", closeLabel = "닫기" }: {
  docked?:boolean; title: string; navigation?: ReactNode; close: () => void; back?:()=>void; children: ReactNode; variant?: string; closeLabel?: string;
}) {
  const el = useRef<HTMLDialogElement>(null);
  const id = useId();
  useLayoutEffect(() => {
    const caller=document.activeElement;
    const current = el.current!;
    if(docked)current.show();
    else {
      // A viewport change can promote the workspace above its open invitation.
      const nested=Array.from(current.querySelectorAll<HTMLDialogElement>("dialog:modal"));
      const focus=document.activeElement;
      current.showModal();
      for(const child of nested){child.close();child.showModal();}
      if(nested.length&&focus instanceof HTMLElement)focus.focus();
    }
    current.querySelector<HTMLElement>("[data-initial-focus]")?.focus();
    return () => {
      current.close();
      if(!docked)requestAnimationFrame(()=>{
        if(document.activeElement!==document.body)return;
        const parent=Array.from(document.querySelectorAll<HTMLDialogElement>("dialog:modal")).at(-1)??document.querySelector<HTMLDialogElement>("dialog.hub-full[open]");
        if(caller instanceof HTMLElement&&caller.isConnected&&(!parent||parent.contains(caller)))caller.focus({preventScroll:true});
        if(document.activeElement===document.body && !parent && caller instanceof HTMLElement && caller.matches(".identity,.search-trigger,.library-trigger"))
          document.querySelector<HTMLButtonElement>(".list-open")?.focus({preventScroll:true});
        if(document.activeElement===document.body)parent?.querySelector<HTMLElement>("button:not(:disabled)")?.focus({preventScroll:true});
      });
      if(variant.includes("hub-full")||variant.includes("chat-search")){
        requestAnimationFrame(()=>{
          if(document.activeElement===document.body&&!document.querySelector("dialog:modal"))
            document.querySelector<HTMLButtonElement>(variant.includes("chat-search")?".search-trigger":".library-trigger")?.focus({preventScroll:true});
        });
      }
    };
  }, [docked]);
  useEffect(()=>{
    if(!docked)return;
    function escape(event:KeyboardEvent){
      if(event.key==="Escape"&&!event.defaultPrevented&&!event.isComposing&&!document.querySelector("dialog:modal,[role=menu]"))close();
    }
    document.addEventListener("keydown",escape);
    return ()=>document.removeEventListener("keydown",escape);
  },[docked,close]);
  return (
    <dialog ref={el} aria-labelledby={id} className={"panel " + variant}
      onKeyDown={e=>{
        if(docked||e.key!=="Tab"||e.target instanceof Element&&e.target.closest("dialog")!==e.currentTarget)return;
        const stops=Array.from(e.currentTarget.querySelectorAll<HTMLElement>("button,input,textarea,select,a[href],summary,[tabindex]"))
          .filter(node=>node.tabIndex>=0&&!node.matches(":disabled")&&!node.closest("[inert]")&&node.getClientRects().length);
        if(stops.length&&e.target===(e.shiftKey?stops[0]:stops.at(-1))){
          e.preventDefault();(e.shiftKey?stops.at(-1):stops[0])?.focus();
        }
      }}
      onCancel={e => {e.preventDefault(); e.stopPropagation(); (back??close)();}}
      onClick={e => { if (e.target === e.currentTarget) close(); }}>
      <div className="panel-inner">
        <header className="panel-head">
          <h2 id={id} hidden={!!navigation}>{title}</h2>
          {navigation}
          <button className="icon-btn" aria-label={closeLabel} title={closeLabel} onClick={close}><Icon name="cross" /></button>
        </header>
        {children}
      </div>
    </dialog>
  );
}

// A single focusable menu pattern for the sidebar, row actions and composer.
// Keep it in the parent focus tree, fixed to the trigger even inside scrolling lists.
export function Popover({ anchor, close, label, children, variant, align = "start" }: {
  anchor: HTMLElement; close: () => void; label: string; children: ReactNode; variant?:"attach-menu"|"scope-menu"; align?: "start"|"end";
}) {
  const ref = useRef<HTMLDivElement>(null);
  const onClose = useRef(close);
  onClose.current = close;
  useEffect(() => {
    const box=ref.current!;
    function place() {
      if (!anchor.isConnected) { onClose.current(); return; }
      const r=anchor.getBoundingClientRect();
      const above=r.top, below=innerHeight-r.bottom;
      if(variant)box.style.maxHeight=Math.max(130,Math.max(above,below)-16)+"px";
      const w=box.offsetWidth, h=box.offsetHeight;
      const left=align==="end" ? r.right-w : r.left;
      const top=innerHeight-r.bottom>=h+14 || innerHeight-r.bottom>r.top ? r.bottom+5 : r.top-h-5;
      box.style.left=Math.max(8,Math.min(left,innerWidth-w-8))+"px";
      box.style.top=Math.max(8,Math.min(top,innerHeight-h-8))+"px";
      box.style.visibility="visible";
    }
    const dismiss=(e:Event)=>{
      if (!box.contains(e.target as Node) && !anchor.contains(e.target as Node)) onClose.current();
    };
    const resize=new ResizeObserver(place);
    resize.observe(box);
    place();
    const first=Array.from(box.querySelectorAll<HTMLElement>("select:enabled,button:enabled,input:enabled,summary,a[href]"))
      .find(node=>node.tabIndex>=0&&node.getClientRects().length);
    (first??box).focus({preventScroll:true});
    const triggerEscape=(event:KeyboardEvent)=>{
      if(event.key==="Escape"&&!event.isComposing&&event.target===anchor){
        event.stopPropagation();onClose.current();
      }
    };
    anchor.addEventListener("keydown",triggerEscape);
    document.addEventListener("pointerdown",dismiss,true);
    document.addEventListener("focusin",dismiss,true);
    window.addEventListener("resize",place);
    window.addEventListener("scroll",place,true);
    return ()=>{
      anchor.removeEventListener("keydown",triggerEscape);
      resize.disconnect();
      document.removeEventListener("pointerdown",dismiss,true);
      document.removeEventListener("focusin",dismiss,true);
      window.removeEventListener("resize",place);
      window.removeEventListener("scroll",place,true);
    };
  },[anchor,variant]);
  return <div className={variant?"context-menu "+variant:"context-menu"} ref={ref} tabIndex={-1} role="group" aria-label={label}
    onClick={e=>{if((e.target as Element).closest("button,a")) close();}}
    onKeyDown={e=>{
      if(e.key==="Escape"&&!e.nativeEvent.isComposing){e.stopPropagation();close();anchor.focus();return;}
      if(!(e.target instanceof HTMLSelectElement)&&(e.key==="ArrowDown"||e.key==="ArrowUp")){
        e.preventDefault();
        const items=Array.from(e.currentTarget.querySelectorAll<HTMLElement>("button:enabled,a[href]"));
        items[(items.indexOf(document.activeElement as HTMLElement)+(e.key==="ArrowDown"?1:-1)+items.length)%items.length]?.focus();
      }
    }}>{children}</div>;
}
