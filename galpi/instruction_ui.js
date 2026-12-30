(() => {
  const form = document.querySelector("form");
  const search = form.querySelector("input[type=search]");
  const list = form.querySelector(".list");
  const sidebar = form.querySelector("aside");
  const toggle = form.querySelector("#toggle");
  const radios = [...form.querySelectorAll("input[name=step]")];
  const dialog = form.querySelector("dialog");
  const failed = form.querySelector("#count").dataset.error === "1";
  dialog.querySelector(".close").addEventListener("click", () => dialog.close());
  const selected = new Map();
  const dirty = new Set();
  const entries = [...list.querySelectorAll("button")].map(link => {
    const {step, key, group} = link.dataset;
    const input = document.getElementById(key);
    const article = input.closest("article");
    const reset = article.querySelector("input");
    const original = article.querySelector("pre").textContent;
    const compare = article.querySelector(".compare");
    const entry = {link, step, key, group, input, article};
    if (!selected.has(step) || article.dataset.focus === "1") selected.set(step, entry);

    function update() {
      const changed = reset.checked || input.value !== input.defaultValue;
      if (changed) dirty.add(key);
      else dirty.delete(key);
      const custom = input.value !== original;
      link.classList.toggle("dirty", changed);
      link.classList.toggle("custom", custom);
      article.querySelector(".badge").textContent = reset.checked ? "복원 예정" :
        changed ? "저장 전" : custom ? "수정됨" : "기본값";
      article.querySelector("output").textContent = input.value.length.toLocaleString("ko-KR");
      input.readOnly = reset.checked;
      if (reset.checked) compareToDefault(true);
      form.querySelector("#count").textContent = dirty.size ? "저장 전 " + dirty.size + "개" : "";
      form.querySelector('button[type="submit"]').disabled = !failed && !dirty.size;
    }
    function compareToDefault(open) {
      compare.setAttribute("aria-pressed", String(open));
      article.querySelector("section").hidden = !open;
    }
    article.querySelector(".expand").addEventListener("click", () => {
      const marker = document.createComment("editor");
      article.replaceWith(marker);
      dialog.append(article);
      dialog.addEventListener("close", () => {
        marker.replaceWith(article);
        article.querySelector(".expand").focus();
      }, {once: true});
      dialog.showModal();
      input.focus();
    });
    compare.addEventListener("click", () => compareToDefault(compare.getAttribute("aria-pressed") !== "true"));
    input.addEventListener("input", update);
    const restore=article.querySelector(".restore-default");
    const toggleReset=()=>{
      reset.checked=!reset.checked;
      restore.textContent=reset.checked?"되돌리기 취소":"기본값으로 되돌리기";
      update();
    };
    restore.addEventListener("click",()=>{
      if(reset.checked)return toggleReset();
      const confirmation=document.getElementById("restore-confirm");
      confirmation.returnValue="";
      confirmation.addEventListener("close",()=>{
        if(confirmation.returnValue==="restore")toggleReset();
      },{once:true});
      confirmation.showModal();
    });
    reset.addEventListener("change", update);
    update();
    link.addEventListener("click", () => {
      selected.set(step, entry);
      radios.find(r => r.value === step).checked = true;
      display(step, !search.value && entry.article.dataset.step === form.dataset.current);
    });
    return entry;
  });

  function filter() {
    const query = search.value.trim().toLowerCase();
    const step = form.elements.step.value;
    let previous = "";
    list.querySelectorAll("h3").forEach(h => h.remove());
    for (const entry of entries) {
      const {link, group, input} = entry;
      link.hidden = query ? ![link.title, group, input.value].some(text => text.toLowerCase().includes(query))
                          : entry.step !== step;
      if (link.hidden) continue;
      const title = query ? link.dataset.stage : group;
      if (previous !== title) {
        const heading = document.createElement("h3");
        heading.textContent = title;
        link.before(heading);
        previous = title;
      }
    }
    list.querySelector("p").hidden = Boolean(previous);
    list.scrollTop = 0;
  }

  function display(step, keepScroll = false) {
    form.dataset.current = step;
    const current = selected.get(step);
    for (const entry of entries) {
      entry.article.hidden = entry !== current;
      entry.link.setAttribute("aria-current", String(entry === current));
    }
    toggle.querySelector("span").textContent = current.link.textContent;
    toggle.setAttribute("aria-expanded", "false");
    search.value = "";
    if (form.method === "post") form.action = "?item=" + encodeURIComponent(current.key);
    if (keepScroll) return;
    filter();
    const offset = current.link.offsetTop;
    if (offset + current.link.offsetHeight > list.clientHeight) list.scrollTop = offset - list.clientHeight / 2;
  }

  sidebar.hidden = false;
  toggle.addEventListener("click", () => {
    toggle.setAttribute("aria-expanded", String(toggle.getAttribute("aria-expanded") !== "true"));
  });
  radios.forEach(r => r.addEventListener("change", () => display(r.value)));
  search.addEventListener("input", filter);
  search.addEventListener("keydown", event => {
    if (event.key === "Enter") {
      event.preventDefault();
      if (!event.isComposing) list.querySelector("button:not([hidden])")?.click();
    }
  });
  form.addEventListener("input", () => form.querySelector(".notice")?.remove());
  display(form.elements.step.value);
  form.addEventListener("submit", () => dirty.clear());
  window.addEventListener("beforeunload", event => {
    if (dirty.size) {
      event.preventDefault();
      event.returnValue = true;
    }
  });
})();
