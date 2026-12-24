import { api, h, toast, when } from "./lib.js";

export const STATES = { working: "Reading", failed: "Couldn't be read", check: "Needs checking", ready: "Ready", reviewed: "Reviewed" };
const SAMPLE_NAMES = { "invoice.png": "Invoice", "id_card.png": "ID card", "transcript.pdf": "Transcript", "research_paper.pdf": "Research paper" };
const filters = { q: "", doc_type: "", state: "", page: 1 }; // kept while moving between pages

export function libraryView(me) {
  let timer, stopped = false, latest = 0;
  const uploading = new Map();

  // --- Adding files ---
  const file = h("input", { type: "file", multiple: true, accept: ".pdf,.png,.jpg,.jpeg,.tif,.tiff,.bmp,.webp", id: "file" });
  file.onchange = () => { addFiles([...file.files]); file.value = ""; };
  const add = h("label", { className: "drop", for: "file" }, file,
    h("span", { className: "stack", "aria-hidden": "true" }, h("i"), h("i"), h("i")),
    h("span", {}, h("strong", {}, "Add documents"), h("small", {}, `Drop files or choose them. Up to ${me.max_file_mb} MB each.`)));
  const useAi = h("input", { type: "checkbox", id: "use-ai", disabled: !me.ai.available, checked: me.ai.available && localStorage.getItem("use-ai") !== "no" });
  useAi.onchange = () => { localStorage.setItem("use-ai", useAi.checked ? "yes" : "no"); explain(); };
  const aiNote = h("p", { className: "soft ai-note" });
  function explain() {
    if (!me.ai.available) return aiNote.replaceChildren("AI is off, so documents are read with OCR and rules only. ", h("a", { href: "#/account" }, "Turn on AI"));
    aiNote.textContent = !useAi.checked ? "New documents stay on this server."
      : `New documents' text is sent to ${me.ai.label}. ${me.ai.sends_ids ? "ID numbers on ID cards are masked first." : "ID cards are not sent, but a blurry one may not be recognised."}`;
  }
  explain();

  async function addFiles(files) {
    const queue = files.map((f) => ({ f, key: Symbol(), ai: useAi.checked }));
    for (const item of queue) uploading.set(item.key, item.f.name);
    draw();
    let added = 0, repeats = 0;
    const problems = [];
    const send = async () => {
      for (let item; (item = queue.shift());) {
        try {
          if (item.f.size > me.max_file_mb * 1024 * 1024) throw new Error(`over the ${me.max_file_mb} MB limit.`);
          const body = new FormData();
          body.append("file", item.f);
          body.append("use_ai", item.ai);
          const row = await api("POST", "/api/documents", body);
          row.duplicate ? repeats++ : added++;
        } catch (e) { problems.push(`${item.f.name}: ${e.message}`); }
        uploading.delete(item.key);
        if (!stopped) load();
      }
    };
    await Promise.all([send(), send(), send()]);
    if (problems.length) toast(problems.join("\n"), true);
    else if (repeats) toast(repeats === 1 && !added ? "That file is already in your documents." : `${repeats} already in your documents.`);
  }

  async function addSample(name) {
    try {
      const blob = await (await fetch(`/samples/${encodeURIComponent(name)}`)).blob();
      addFiles([new File([blob], name)]);
    } catch { toast("That sample could not be loaded.", true); }
  }

  // --- Filters ---
  const search = h("input", { type: "search", placeholder: "Search text, names, numbers", "aria-label": "Search documents", value: filters.q });
  let typing;
  search.oninput = () => { clearTimeout(typing); typing = setTimeout(() => change({ q: search.value.trim() }), 250); };
  const type = h("select", { "aria-label": "Document type" }, h("option", { value: "" }, "All types"),
    ...Object.entries(me.types).map(([value, label]) => h("option", { value }, label)));
  type.value = filters.doc_type;
  type.onchange = () => change({ doc_type: type.value });
  const tabs = [["", "All"], ["check", "Needs checking"], ["reviewed", "Reviewed"]].map(([value, label]) => {
    const tab = h("button", { type: "button" }, label);
    tab.onclick = () => change({ state: value });
    return { value, label, tab };
  });
  const exportLink = h("a", { className: "button quiet", download: "documents.csv" }, "Export CSV");
  function change(next) { Object.assign(filters, { page: 1 }, next); load(); }

  // --- The list ---
  const body = h("tbody");
  const table = h("table", { className: "list" },
    h("thead", {}, h("tr", {}, ...["Document", "Type", "Added", "Status"].map((t) => h("th", { scope: "col" }, t)))), body);
  const none = h("div", { className: "none" });
  const pager = h("div", { className: "pager" });
  let data = null;

  async function load() {
    clearTimeout(timer);
    const mine = ++latest;
    const query = new URLSearchParams(Object.entries(filters).filter(([, v]) => v));
    try {
      const fresh = await api("GET", `/api/documents?${query}`);
      if (stopped || mine !== latest) return;
      data = fresh;
      draw();
      if (data.items.some((d) => d.state === "working")) timer = setTimeout(load, 1000);
    } catch (e) {
      if (stopped || e.status === 401) return;
      toast(e.message, true);
      timer = setTimeout(load, 5000);
    }
  }

  // The first page, standing at an angle; a scanner runs down it while it is being read.
  function thumb(d) {
    const sheet = h("span", { className: `thumb${!d || d.state === "working" ? " scanning" : ""}`, "aria-hidden": "true" });
    if (d && !["working", "failed"].includes(d.state)) {
      const image = h("img", { src: `/api/documents/${d.id}/pages/1?v=${d.run}`, alt: "", loading: "lazy" });
      image.onerror = () => image.remove();
      sheet.append(image);
    }
    return sheet;
  }

  function row(d) {
    const tr = h("tr", {},
      h("td", {}, h("div", { className: "doc" }, thumb(d), h("div", {}, h("a", { href: `#/d/${d.id}` }, d.headline || d.filename), d.headline && h("small", {}, d.filename)))),
      h("td", { "data-label": "Type" }, d.doc_type ? me.types[d.doc_type] : ""),
      h("td", { "data-label": "Added" }, when(d.created_at)),
      h("td", { "data-label": "Status" }, h("span", { className: `state ${d.state}`, title: d.error }, STATES[d.state])));
    tr.onclick = (e) => { if (!e.target.closest("a") && !getSelection().toString()) location.hash = `#/d/${d.id}`; };
    return tr;
  }

  function draw() {
    if (!data) return;
    const focused = document.activeElement?.closest?.("tbody a")?.getAttribute("href");
    const waiting = [...uploading.values()].map((name) => h("tr", { className: "uploading" },
      h("td", {}, h("div", { className: "doc" }, thumb(), h("div", {}, name))), h("td"), h("td"), h("td", {}, h("span", { className: "state working" }, "Uploading"))));
    body.replaceChildren(...waiting, ...data.items.map(row));
    if (focused) body.querySelector(`a[href="${focused}"]`)?.focus();
    for (const { value, label, tab } of tabs) {
      tab.textContent = value === "check" && data.to_check ? `${label} (${data.to_check})` : label;
      tab.setAttribute("aria-pressed", value === filters.state);
    }
    const query = new URLSearchParams(Object.entries(filters).filter(([k, v]) => v && k !== "page"));
    exportLink.href = `/api/export.csv?${query}`;
    const isNew = !data.everything && !waiting.length;
    controls.hidden = isNew;
    table.hidden = !data.items.length && !waiting.length;
    none.hidden = !table.hidden;
    if (isNew) {
      none.replaceChildren(h("h2", {}, "Add your first document"),
        h("p", {}, "Drop a PDF or image anywhere on this page, or choose Add documents above."),
        me.samples.length ? h("p", {}, "Or try a sample:") : null,
        h("div", { className: "row" }, ...me.samples.map((name) => {
          const button = h("button", { type: "button", className: "quiet" }, SAMPLE_NAMES[name] || name);
          button.onclick = () => addSample(name);
          return button;
        })));
    } else if (!none.hidden) {
      const reset = h("button", { type: "button", className: "quiet" }, "Clear filters");
      reset.onclick = () => { search.value = type.value = ""; change({ q: "", doc_type: "", state: "" }); };
      none.replaceChildren(h("h2", {}, filters.state === "check" && !filters.q && !filters.doc_type ? "Nothing needs checking" : "No documents match"), reset);
    }
    const pages = Math.ceil(data.total / data.page_size);
    const step = (label, to) => {
      const button = h("button", { type: "button", className: "quiet", disabled: to < 1 || to > pages }, label);
      button.onclick = () => { filters.page = to; load(); };
      return button;
    };
    pager.replaceChildren(...(pages > 1 ? [step("Previous", data.page - 1), h("span", {}, `Page ${data.page} of ${pages}`), step("Next", data.page + 1)] : []));
    if (data.page > 1 && !data.items.length) { filters.page = Math.max(1, pages); load(); }
  }

  const controls = h("div", { className: "controls" },
    h("div", { className: "tabs", role: "group", "aria-label": "Status" }, ...tabs.map((t) => t.tab)),
    search, type, exportLink);
  const node = h("div", {},
    h("div", { className: "band desk" }, h("div", { className: "inner" },
      h("div", {}, h("h1", {}, "Documents"),
        h("label", { className: "check", for: "use-ai" }, useAi, me.ai.available ? `Use ${me.ai.label}` : "Use AI"), aiNote),
      add)),
    h("div", { className: "library" }, controls, table, none, pager));

  // --- Drop anywhere ---
  const events = new AbortController();
  let depth = 0;
  const on = (name, run) => addEventListener(name, run, { signal: events.signal });
  const over = (yes) => document.body.classList.toggle("dropping", yes);
  on("dragenter", () => { depth++; over(true); });
  on("dragleave", () => { if (--depth <= 0) { depth = 0; over(false); } });
  on("dragover", (e) => e.preventDefault());
  on("drop", (e) => { e.preventDefault(); depth = 0; over(false); if (e.dataTransfer.files.length) addFiles([...e.dataTransfer.files]); });
  load();
  return { node, stop() { stopped = true; clearTimeout(timer); clearTimeout(typing); events.abort(); over(false); } };
}
