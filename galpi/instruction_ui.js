(() => {
  const form = document.querySelector("form");
  const locked = form.dataset.locked === "1";
  const skill = form.dataset.scope;
  const action = new URL(form.action);
  const delivery = form.elements.delivery;
  const save = form.querySelector('button[type="submit"]');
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
  function countChanges() {
    form.querySelector("#count").textContent = dirty.size ? "저장 전 " + dirty.size + "개" : "";
    save.disabled = locked || (!failed && !dirty.size);
  }
  function excluded(entry) {
    return (entry.step === "first" && form.dataset.mode === "direct") ||
      (entry.key === "editing" && delivery.value === "single");
  }
  const entries = [...list.querySelectorAll("button")].map(link => {
    const {step, key, group} = link.dataset;
    const input = document.getElementById(key);
    const article = input.closest("article");
    const reset = article.querySelector("input");
    const original = article.querySelector("pre").textContent;
    const compare = article.querySelector(".compare");
    const entry = {link, step, key, group, input, article, reset, original};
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
      input.readOnly = reset.checked || locked;
      if (reset.checked) compareToDefault(true);
      countChanges();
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
    restore.hidden = locked;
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
      link.hidden = excluded(entry) || (query ? ![link.title, group, link.dataset.stage, input.value].some(text =>
        text.toLowerCase().includes(query)) : !skill && entry.step !== step);
      if (link.hidden) continue;
      const title = query || skill ? link.dataset.stage : group;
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
    action.searchParams.set("item", current.key);
    form.action = action.href;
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
  const first = form.querySelector('[data-node="first"]');
  const route = form.querySelector(".route span");
  const modes = form.querySelectorAll("[data-mode]");
  function showPath() {
    const direct = form.dataset.mode === "direct";
    const single = delivery.value === "single";
    first.hidden = direct;
    const layout = form.querySelector('[data-node=layout]');
    layout.hidden = single;
    layout.previousElementSibling.hidden = single;
    form.querySelector('[data-node=draft] small').textContent = single ? "선택 모델 · 완성" : "선택 모델 · 초안";
    const shape = entries.find(entry => entry.key === "shape");
    const stage = single ? "draft" : "layout";
    const label = single ? "1차 집필" : "2차 편집";
    shape.step = shape.link.dataset.step = shape.article.dataset.step = stage;
    shape.link.dataset.stage = label;
    shape.article.querySelector(".crumb").firstChild.textContent = label;
    shape.article.querySelector(".help").textContent = single ?
      "집필 지침과 함께 적용합니다. 별도 편집 모델은 호출하지 않습니다." :
      "편집 원칙과 함께 2차 편집에 적용합니다. 온편집의 실제 글꼴·쪽 배치는 변환 설정을 따릅니다.";
    const visible = entries.find(entry => entry.link.getAttribute("aria-current") === "true") ||
      entries.find(entry => entry.article.dataset.focus === "1");
    if (visible === shape) {
      selected.set(stage, shape);
      form.elements.step.value = stage;
    }
    for (const step of ["draft", "layout"]) {
      if (selected.get(step).step !== step) selected.set(step, entries.find(entry => entry.step === step));
    }
    if ((single && form.elements.step.value === "layout") || (direct && form.elements.step.value === "first")) {
      form.elements.step.value = "draft";
    }
    route.textContent = (direct ? "직접 지정 시 스킬 선택을 건너뜁니다. " : "") +
      (single ? "선택한 모델이 본문과 서식을 함께 완성합니다." :
        "1차 원고를 보관하고 요청과 원고만 편집 지침과 함께 Gemma 4에 전달합니다. 이전 대화와 첨부자료는 다시 보내지 않습니다.");
    display(form.elements.step.value);
  }
  modes.forEach(button => button.addEventListener("click", () => {
    modes.forEach(b => b.setAttribute("aria-pressed", String(b === button)));
    form.dataset.mode = button.dataset.mode;
    showPath();
  }));
  if (delivery) {
    showPath();
    delivery.addEventListener("change", () => {
      if (delivery.selectedOptions[0].defaultSelected) dirty.delete("delivery");
      else dirty.add("delivery");
      showPath();
      countChanges();
    });
  } else display(form.elements.step.value);

  form.querySelector("#paths").addEventListener("click", () => document.querySelector("#routes").showModal());
  const overview = document.querySelector("#overview");
  const publish = document.querySelector("#publish");
  document.querySelectorAll("[data-dismiss]").forEach(button =>
    button.addEventListener("click", () => button.closest("dialog").close()));
  function append(parent, tag, text) {
    const node = document.createElement(tag);
    node.textContent = text;
    parent.append(node);
    return node;
  }
  function draft(entry) {
    return entry.reset.checked ? entry.original : entry.input.value.trim();
  }
  form.querySelector("#review").addEventListener("click", () => {
    const all = overview.querySelector("#all-text");
    all.replaceChildren();
    let stage;
    const direct = form.dataset.mode === "direct";
    for (const entry of entries) {
      if (excluded(entry)) continue;
      if (stage !== entry.step) {
        stage = entry.step;
        append(all, "h3", entry.link.dataset.stage);
      }
      const row = append(all, "details", "");
      row.open = skill ? true : entry.link.getAttribute("aria-current") === "true";
      append(row, "summary", entry.link.title);
      append(row, "pre", draft(entry) || "추가 지침 없음");
      const jump = append(row, "button", locked ? "항목 보기" : "이 지침 편집");
      jump.addEventListener("click", () => {
        overview.close();
        entry.link.click();
        entry.input.focus();
      });
    }
    overview.querySelectorAll("[data-shared]").forEach(row => {
      const k = row.dataset.shared;
      row.hidden = (direct && ["select","wording","dialogue"].includes(k)) ||
        (skill === "press-release" && ["solar","luna","inkling"].includes(k));
    });
    overview.showModal();
    overview.scrollTop = 0;
  });

  form.addEventListener("submit", event => {
    event.preventDefault();
    if (save.disabled) return;
    const changes = publish.querySelector("#changes");
    changes.replaceChildren();
    if (delivery && (dirty.has("delivery") || failed)) {
      append(changes, "h3", "작성 방식 · " + delivery.selectedOptions[0].textContent);
      append(changes, "p", delivery.value === "two" ?
        "자동 선택과 직접 지정 모두 사용자 요청과 최초 원고를 Gemma 4에 추가로 전달합니다. 원자료와 이전 대화는 다시 보내지 않습니다." :
        "본문과 서식을 한 번에 작성합니다. 별도 2차 편집과 최초 원고 저장을 생략합니다.");
    }
    for (const entry of entries) {
      if (!dirty.has(entry.key) && !failed) continue;
      const row = append(changes, "details", "");
      append(row, "summary", entry.link.dataset.stage + " · " + entry.link.title +
        (entry.reset.checked ? " (기본값 복원)" : ""));
      row.open = dirty.size === 1 && !failed;
      if (!failed) {
        append(row, "b", "변경 전");
        append(row, "pre", entry.input.defaultValue || "추가 지침 없음");
      }
      append(row, "b", entry.key === "editing" && excluded(entry) ? "저장할 내용 · 단일 집필 중에는 적용 안 함" : "저장할 내용");
      append(row, "pre", draft(entry) || "추가 지침 없음");
    }
    publish.showModal();
  });
  document.querySelector("#commit").addEventListener("click", () => {
    publish.close();
    save.disabled = true;
    dirty.clear();
    form.submit();
  });
  window.addEventListener("beforeunload", event => {
    if (dirty.size || failed && !save.disabled) {
      event.preventDefault();
      event.returnValue = true;
    }
  });
})();
