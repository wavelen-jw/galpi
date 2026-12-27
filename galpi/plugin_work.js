// Form drafts only. Never serialize the page, app state or untouched values.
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

  function capture({isTrusted, target}) {
    if (!isTrusted || !eligible(target)) return;
    const group = target.type === "radio" && target.name;
    const fields = {};
    let count = 0;
    for (const field of group ? document.getElementsByName(group) : [target]) {
      if (field !== target && (field.type !== "radio" || field.form !== target.form || !eligible(field))) continue;
      const name = key(field);
      const value = toggle(field) ? field.checked : field.type === "select-multiple"
        ? JSON.stringify(Array.from(field.selectedOptions, option => option.value)) : field.value;
      if (++count > 128 || name.length > 256 || value.length > 60000) {
        parent.postMessage({type:"galpi.work.v1", overflow:true}, "*");
        return;
      }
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

  addEventListener("input", capture, true);
  addEventListener("change", capture, true);
  addEventListener("message", ({source, data}) => {
    if (source !== parent || data?.type !== "galpi.restore.v1") return;
    const fields = data.fields;
    let count = 0;
    if (fields && typeof fields === "object" && !Array.isArray(fields) && Object.keys(fields).length <= 128) {
      document.querySelectorAll(controls).forEach((field, i) => {
        try {
          const name = key(field, i);
          if (name.length <= 256 && Object.hasOwn(fields, name) && eligible(field) && apply(field, fields[name])) count++;
        } catch { /* Ignore malformed or no longer compatible fields. */ }
      });
    }
    // Do not submit, focus or invoke application listeners while restoring.
    parent.postMessage({type:"galpi.restored.v1", count}, "*");
  });
})();
