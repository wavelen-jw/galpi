import { useLayoutEffect, useRef, useState } from "react";

// Share of the space remaining after both panes reach their minimum widths.
const defaultPosition = 0.28;
const preference = "galpi-document-split";
const clamp = (value: number) => Math.max(0, Math.min(1, value));

function initialPosition() {
  try {
    const saved = localStorage.getItem(preference);
    const value = Number(saved);
    if (saved !== null && Number.isFinite(value)) return clamp(value);
  } catch {
    // Resizing also works when browser storage is unavailable.
  }
  return defaultPosition;
}

export function DocumentDivider() {
  const divider = useRef<HTMLDivElement>(null);
  const active = useRef<{ pointer: number; offset: number } | null>(null);
  const [position, setPosition] = useState(initialPosition);
  const current = useRef(position);

  useLayoutEffect(() => {
    const panes = divider.current!.parentElement!;
    panes.style.setProperty("--chat-split", String(current.current));
    return () => {
      panes.style.removeProperty("--chat-split");
      delete panes.dataset.resizing;
    };
  }, []);

  function store() {
    try { localStorage.setItem(preference, String(current.current)); } catch { /* Optional preference. */ }
  }

  function resize(value: number) {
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
    onDoubleClick={() => { resize(defaultPosition); store(); }}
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
