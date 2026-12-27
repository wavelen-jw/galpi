// Cross-origin editor capabilities are limited to the frame's configured origin.
// The browser still requires a user gesture and/or its own permission.
export const editorFeatures = "clipboard-read 'src'; clipboard-write 'src'; fullscreen 'src'; local-fonts 'src'";

export function editorSandbox(print: boolean, backup = false) {
  return "allow-scripts allow-same-origin" + (backup ? " allow-downloads" : "") + (print ? " allow-modals" : "");
}

// Only static links in Product information and Shortcut comparison can open
// outside the editor. Do not give the frame general popup or navigation rights.
const references = new Set([
  "https://github.com/edwardkim/rhwp",
  "https://help.hancom.com/hoffice120/ko-KR/Hwp/view/toolbar/shortcut(table).htm",
  "https://webhwp.hancomdocs.com/cloud-hwp/help/Hwp/ko_kr/shortcut/shortcut.htm",
  "https://support.microsoft.com/en-us/accessibility/word/keyboard-shortcuts-in-word",
  "https://support.microsoft.com/en-us/accessibility/word/use-a-screen-reader-to-insert-a-table-in-word",
]);

export function openEditorReference(url: unknown) {
  if (typeof url === "string" && references.has(url) && navigator.userActivation?.isActive)
    window.open(url, "_blank", "noopener,noreferrer");
}
