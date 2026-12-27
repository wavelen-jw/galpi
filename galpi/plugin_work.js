// Restore work as data. Never replay the actions that produced it or serialize a page.
(function trackWork() {
  "use strict";
  if (parent === window) return;
  const controls = "input,textarea,select";
  const types = /^(text|search|number|date|time|datetime-local|week|month|range|color|checkbox|radio|textarea|select-one|select-multiple)$/;
  const privateName = /pass(word|code|phrase|wd)|pwd|login|sign.?in|user.?name|token|secret|credential|auth(?!or\b)|api.?key|private.?key|one.?time|otp|\bpin\b|verification|security.?code|cvv|cvc|card.?number|암호|비밀|비번|인증|로그인|아이디|보안.?코드|주민.?번호|카드.?번호/i;
  const toggle = field => field.type === "checkbox" || field.type === "radio";

  function eligible(field) {
    if (!(field instanceof Element) || !field.matches(controls) || !types.test(field.type)
        || field.matches(":disabled,[readonly]") || field.closest("[hidden],[inert],[aria-hidden=true],[data-galpi-private]")
        || !field.getClientRects().length || field.checkVisibility?.({checkOpacity:true, checkVisibilityCSS:true}) === false)
      return false;
    const style = getComputedStyle(field);
    if (style.visibility !== "visible" || style.opacity === "0" || style.webkitTextSecurity && style.webkitTextSecurity !== "none")
      return false;
    const form = field.form;
    if (form?.matches('[autocomplete="off" i]') || form?.querySelector('input[type="password" i]')
        || !/^(on)?$/i.test((field.getAttribute("autocomplete") || "").trim())) return false;
    const hints = [field.id, field.name, field.placeholder, field.title, field.getAttribute("aria-label"),
      form?.id, form?.name, ...Array.from(field.labels || [], label => label.textContent)];
    return !privateName.test(hints.join(" "));
  }

  function key(field, position) {
    const encode = encodeURIComponent;
    if (field.id && document.getElementById(field.id) === field)
      return field.type + ":id:" + encode(field.id);
    if (field.name) return field.type + ":name:" + encode(field.name) + ":" +
      Array.prototype.indexOf.call(document.getElementsByName(field.name), field);
    return field.type + ":position:" + (position ?? Array.prototype.indexOf.call(document.querySelectorAll(controls), field));
  }

  // Keep track of user edits, not untouched defaults or page-provided data.
  const edits = new Map();
  let restore, applying = false;
  const valueOf = field => toggle(field) ? field.checked : field.type === "select-multiple"
    ? JSON.stringify(Array.from(field.selectedOptions, option => option.value)) : field.value;
  const send = message => parent.postMessage(message, "*");

  function capture({isTrusted, target}) {
    if (!isTrusted || applying || !eligible(target)) return;
    const group = target.type === "radio" && target.name;
    const fields = {};
    let count = 0;
    for (const field of group ? document.getElementsByName(group) : [target]) {
      if (field !== target && (field.type !== "radio" || field.form !== target.form || !eligible(field))) continue;
      const name = key(field);
      const value = valueOf(field);
      if (++count > 128 || name.length > 256 || value.length > 60000) {
        parent.postMessage({type:"galpi.work.v1", overflow:true}, "*");
        return;
      }
      if (edits.size < 128 || edits.has(name)) edits.set(name, {field,value});
      fields[name] = value;
    }
    parent.postMessage({type:"galpi.work.v1", fields}, "*");
  }

  function apply(field, value) {
    if (toggle(field)) {
      if (typeof value !== "boolean") return false;
      field.checked = value;
    } else {
      if (typeof value !== "string" || value.length > 60000) return false;
      if (field instanceof HTMLSelectElement) {
        const chosen = field.multiple ? JSON.parse(value) : [value];
        const options = new Set(Array.from(field.options, option => option.value));
        if (!Array.isArray(chosen) || !chosen.every(v => options.has(v))) return false;
        const selected = new Set(chosen);
        for (const option of field.options) option.selected = selected.has(option.value);
      } else {
        field.value = value;
      }
    }
    return true;
  }


  // A row may have been committed and the form cleared in the same click.
  // Replace the old field set atomically with only the edits still on screen.
  function currentEdits() {
    const fields = {};
    for (const [name, {field,value}] of edits) {
      if (field.isConnected && eligible(field) && key(field) === name && valueOf(field) === value)
        fields[name] = value;
      else edits.delete(name);
    }
    return fields;
  }

  Object.defineProperty(window, "galpiWork", {value:Object.freeze({
    onRestore(callback) {
      if (typeof callback !== "function") throw new TypeError("복원 함수를 확인하세요.");
      restore = callback;
      send({type:"galpi.work.ready"});
    },
    save(state) {
      if (applying) return;
      try {
        if (!restore) throw new TypeError();
        send({type:"galpi.state.v1", fields:currentEdits(), state});
      } catch {
        send({type:"galpi.state.v1", invalid:true});
      }
    }
  })});

  addEventListener("input", capture, true);
  addEventListener("change", capture, true);
  // Native forms can reset without firing input/change. Do not repopulate old
  // submissions. Integrated apps send their own atomic snapshot after reset.
  addEventListener("reset", event => {
    // Wait until the browser has also applied a native reset button.
    setTimeout(() => {
      if (!restore && edits.size && !event.defaultPrevented)
        send({type:"galpi.work.sync", fields:currentEdits()});
    });
  }, true);
  // Clicking a parent control may move focus away from a readonly result.
  // Keep only the selected control, and read the range on explicit request.
  let selectedArea;
  addEventListener("focusin", () => {selectedArea = null;}, true);
  addEventListener("select", ({target,isTrusted}) => {
    if (isTrusted && target instanceof HTMLTextAreaElement && target.readOnly)
      selectedArea = target;
  }, true);
  addEventListener("message", ({source, data}) => {
    if (source !== parent) return;
    if (data?.type === "galpi.work.forget") {
      edits.clear();
      return;
    }
    if (data?.type === "galpi.work.selection") {
      // A standalone app without a restore handler may offer selected plain text
      // to the user for review. Never read a hidden field or submit a request.
      const selection = getSelection();
      const field = document.activeElement instanceof HTMLTextAreaElement ? document.activeElement : selectedArea;
      let text = "";
      if (field?.readOnly && field.isConnected && field.getClientRects().length &&
          !field.closest("[data-galpi-private],[hidden],[aria-hidden=true],[autocomplete=off]") &&
          (!selection || selection.isCollapsed || document.activeElement === field)) {
        text = field.value.slice(field.selectionStart, field.selectionEnd);
      } else {
        if (selection && selection.rangeCount && !selection.isCollapsed) {
          const range = selection.getRangeAt(0);
          if (!Array.from(document.querySelectorAll("[data-galpi-private],input,textarea,[hidden]"))
              .some(node => range.intersectsNode(node))) text = selection.toString();
        }
      }
      send({type:"galpi.work.text", request:data.request, text:text.trim().slice(0,65537)});
      return;
    }
    if (data?.type !== "galpi.restore.v1" || applying) return;
    const fields = data.fields;
    let count = 0, restored = false;
    applying = true;
    try {
      if (Object.hasOwn(data,"state")) {
        if (typeof restore !== "function" || restore(data.state) !== true) return;
        restored = true;
      }
      if (fields && typeof fields === "object" && !Array.isArray(fields) && Object.keys(fields).length <= 128) {
        document.querySelectorAll(controls).forEach((field, i) => {
          try {
            const name = key(field, i);
            if (name.length <= 256 && Object.hasOwn(fields, name) && eligible(field) && apply(field, fields[name])) {
              edits.set(name, {field, value:valueOf(field)});
              count++;
            }
          } catch { /* Ignore malformed or no longer compatible fields. */ }
        });
      }
    } catch { /* Preserve the previous draft when the app rejects it. */ }
    finally {
      applying = false;
      send({type:"galpi.restored.v1", request:data.request, count, restored});
    }
  });
})();
