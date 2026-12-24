import { api, confirmDialog, download, fitHeight, h, toast } from "./lib.js";

const ASK = {
  invoice: "When is payment due?", id_card: "When does this expire?",
  academic_record: "Which course had the lowest grade?", academic_paper: "What method do they use?", other: "What is this about?",
};

const AI_NAMES = { openai: "OpenAI", gemini: "Gemini" };

export function documentView(me, { id }) {
  const url = `/api/documents/${id}`;
  const node = h("div", { className: "document" });
  let doc, timer, stopped = false;

  async function load() {
    try {
      const fresh = await api("GET", url);
      if (stopped) return;
      const changed = !doc || doc.state !== fresh.state || doc.run !== fresh.run;
      doc = fresh;
      if (changed) draw();
      if (doc.state === "working") timer = setTimeout(load, 800);
    } catch (e) {
      if (stopped || e.status === 401) return;
      if (e.status === 404) node.replaceChildren(message("Document not found", e.message));
      else { toast(e.message, true); timer = setTimeout(load, 4000); }
    }
  }

  const back = () => h("a", { href: "#/", className: "back" }, "All documents");
  const message = (title, text, ...actions) => h("section", { className: "message" }, back(), h("h1", {}, title), h("p", {}, text), h("div", { className: "row" }, ...actions));

  function draw() {
    document.title = `${doc.filename} · Document Assistant`;
    if (doc.state === "working") node.replaceChildren(h("div", { className: "reading desk" },
      h("div", { className: "scanner", "aria-hidden": "true" }, h("div", {}, h("i"))),
      message(`Reading ${doc.filename}`, "Finding the text, then picking out the key details. You can leave this page; it will keep going.")));
    else if (doc.state === "failed") node.replaceChildren(message(`${doc.filename} couldn't be read`, doc.error, again("Try again"), original(), remove()));
    else node.replaceChildren(...review(doc.result));
    node.querySelectorAll("textarea").forEach(fitHeight);
  }

  async function reprocess(options) {
    try {
      doc = await api("POST", `${url}/reprocess`, { doc_type: "auto", use_ai: doc.use_ai, ...options });
      draw();
      timer = setTimeout(load, 500);
    } catch (e) { toast(e.message, true); }
  }
  function again(label, options = {}) {
    const button = h("button", { type: "button", className: "quiet" }, label);
    button.onclick = () => reprocess(options);
    return button;
  }
  const original = () => h("a", { className: "button quiet", href: `${url}/original`, download: "" }, "Download original");
  function remove() {
    const button = h("button", { type: "button", className: "quiet" }, "Delete");
    button.onclick = () => confirmDialog({
      title: "Delete this document?", text: `${doc.filename} and its details will be permanently deleted.`, action: "Delete",
      run: async () => { await api("DELETE", url); location.hash = "#/"; toast("Document deleted."); },
    });
    return button;
  }

  function review(r) {
    // --- Pages with highlights ---
    const sheets = new Map(r.pages.map((p) => [p.number, h("div", { className: "sheet" },
      h("img", { src: `${url}/pages/${p.number}?v=${doc.run}`, width: p.width, height: p.height, alt: `Page ${p.number}` }))]));
    const viewer = h("div", { className: "viewer desk" }, ...sheets.values(),
      r.page_count > r.pages.length ? h("p", { className: "soft" }, `Showing ${r.pages.length} of ${r.page_count} pages. All pages were read.`) : null);

    // --- Heading and review state ---
    const type = h("select", { id: "type" }, ...Object.entries(me.types).map(([value, label]) => h("option", { value }, label)));
    type.value = r.doc_type;
    type.onchange = () => reprocess({ doc_type: type.value });
    const done = h("button", { type: "button" });
    const showDone = () => {
      done.textContent = doc.state === "reviewed" ? "Reviewed" : "Mark as reviewed";
      done.className = doc.state === "reviewed" ? "quiet reviewed" : "";
      done.setAttribute("aria-pressed", doc.state === "reviewed");
    };
    done.onclick = async () => {
      try { doc = await api("PATCH", url, { reviewed: doc.state !== "reviewed" }); showDone(); }
      catch (e) { toast(e.message, true); }
    };
    showDone();

    const checks = h("ul", { className: "checks" });
    const showChecks = () => checks.replaceChildren(...doc.result.checks.map((c) => h("li", { className: c.level }, c.message)));
    showChecks();

    // --- Fields: always editable, saved when you leave them ---
    const rows = r.fields.map((first) => {
      let field = first;
      const input = h("textarea", { rows: 1, id: `f-${field.key}`, spellcheck: false, placeholder: "Not found" });
      const notes = h("div", { className: "notes" });
      const line = h("div", { className: "field" }, h("label", { for: input.id }, field.label), h("div", {}, input, notes));
      const show = (error = "") => {
        if (!error) input.value = field.raw ?? "";
        const parts = [];
        if (error) parts.push(h("span", { className: "error", role: "alert" }, error));
        else {
          if (field.kind === "date" && field.value && field.value !== field.raw) parts.push(h("span", {}, field.value));
          if (AI_NAMES[field.source] && field.raw) parts.push(h("span", {}, `From ${AI_NAMES[field.source]}`));
          if (field.source === "user") {
            const undo = h("button", { type: "button", className: "link" }, "Undo");
            undo.onclick = () => save(null);
            parts.push(h("span", {}, "Edited by you "), undo);
          }
          if (field.needs_review) parts.push(h("span", { className: "review" }, "Check this against the page"));
        }
        notes.replaceChildren(...parts);
        fitHeight(input);
      };
      async function save(value) {
        try {
          doc = await api("PATCH", url, { fields: { [field.key]: value } });
          field = doc.result.fields.find((f) => f.key === field.key);
          show();
          showChecks();
        } catch (e) { show(e.message); }
      }
      input.oninput = () => fitHeight(input);
      input.onkeydown = (e) => {
        if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); input.blur(); }
        if (e.key === "Escape") { show(); input.blur(); }
      };
      input.addEventListener("blur", () => { if (input.value.trim() !== (field.raw ?? "")) save(input.value); });
      show();

      const sheet = field.box && sheets.get(field.box.page);
      if (sheet) {
        const b = field.box, pad = 0.004;
        const hit = h("button", { type: "button", className: "hit", title: field.label, tabIndex: -1, "aria-hidden": "true" });
        Object.assign(hit.style, { left: `${(b.x - pad) * 100}%`, top: `${(b.y - pad) * 100}%`, width: `${(b.w + 2 * pad) * 100}%`, height: `${(b.h + 2 * pad) * 100}%` });
        hit.style.animationDelay = `${0.55 + sheet.querySelectorAll(".hit").length * 0.07}s`;
        sheet.append(hit);
        const light = (on) => { line.classList.toggle("on", on); hit.classList.toggle("on", on); };
        for (const part of [line, hit]) {
          part.onmouseenter = () => light(true);
          part.onmouseleave = () => light(document.activeElement === input);
        }
        input.addEventListener("focus", () => {
          light(true);
          // Scroll only the page viewer, and only when the spot is out of sight.
          const box = hit.getBoundingClientRect(), frame = viewer.getBoundingClientRect();
          if (box.top < frame.top || box.bottom > frame.bottom) viewer.scrollBy({ top: box.top - frame.top - frame.height / 3 });
        });
        input.addEventListener("blur", () => light(false));
        hit.onclick = () => input.focus();
      }
      return line;
    });

    // --- Questions ---
    const answers = h("div", { className: "answers", "aria-live": "polite" });
    const say = (q) => answers.append(h("article", {}, h("h3", {}, q.question), h("p", {}, q.answer),
      ...q.quotes.map((text) => h("blockquote", {}, text))));
    r.questions.forEach(say);
    const question = h("input", { type: "text", maxLength: 500, required: true, placeholder: `For example: ${ASK[r.doc_type]}`, "aria-label": "Your question" });
    const send = h("button", {}, "Ask");
    const problem = h("p", { className: "error", role: "alert" });
    const form = h("form", { className: "ask" }, question, send);
    form.onsubmit = async (event) => {
      event.preventDefault();
      send.disabled = true;
      send.textContent = "Asking…";
      problem.textContent = "";
      try {
        say(await api("POST", `${url}/questions`, { question: question.value }));
        question.value = "";
      } catch (e) { problem.textContent = e.message; }
      send.disabled = false;
      send.textContent = "Ask";
    };
    const ask = !me.ai.available ? [h("p", { className: "soft" }, "Questions need AI, which is off. ", h("a", { href: "#/account" }, "Turn on AI"))]
      : !me.ai.sends_ids && r.doc_type === "id_card" ? [h("p", { className: "soft" }, `ID cards are not sent to ${me.ai.label}, so questions are off for this document.`)]
      : !doc.use_ai ? [h("p", { className: "soft" }, `This document was kept off AI services. Turning it on sends the document's text to ${me.ai.label} and reads it again.`), again(`Use ${me.ai.label} for this document`, { use_ai: true, doc_type: r.doc_type })]
        : [answers, form, problem];

    // --- Actions and technical details ---
    const save = h("button", { type: "button", className: "quiet" }, "Download JSON");
    save.onclick = () => {
      const now = doc.result;
      const values = Object.fromEntries(now.fields.map((f) => [f.key, f.value]));
      const out = { filename: doc.filename, type: now.doc_type, reviewed: doc.state === "reviewed", summary: now.summary, key_points: now.key_points, fields: values };
      download(`${doc.filename.replace(/\.\w+$/, "")}.json`, JSON.stringify(out, null, 2));
    };
    const read = { ocr: `OCR confidence ${r.ocr_confidence}%`, pdf_text: "Used the PDF's own text", mixed: "Used PDF text and OCR" }[r.text_source];
    const ai = r.ai_calls ? `${r.ai_calls} AI ${r.ai_calls === 1 ? "call" : "calls"}` : "no AI calls";
    const seconds = (r.timings.total_ms / 1000).toFixed(1);

    return [viewer, h("div", { className: "details" },
      back(),
      h("div", { className: "heading" }, h("h1", {}, doc.filename), done),
      h("p", { className: "summary" }, r.summary),
      r.key_points.length ? h("ul", { className: "points" }, ...r.key_points.map((p) => h("li", {}, p))) : null,
      checks,
      h("section", {},
        h("div", { className: "heading" }, h("h2", {}, "Details"), h("label", { className: "type", for: "type" }, "Type", type)),
        rows.length ? h("div", { className: "fields" }, ...rows) : h("p", { className: "soft" }, "No set fields for this type. If it's the wrong type, change it above.")),
      h("section", {}, h("h2", {}, "Ask about this document"), ...ask),
      h("details", {}, h("summary", {}, "Page text"), h("pre", {}, r.text)),
      h("div", { className: "row" }, save, original(), again("Read again", { doc_type: r.doc_type }), remove()),
      h("p", { className: "soft" }, `${read}, ${ai}, ${seconds} s for ${r.page_count} ${r.page_count === 1 ? "page" : "pages"}.`))];
  }

  node.append(message("Opening document", ""));
  load();
  return { node, stop() { stopped = true; clearTimeout(timer); } };
}
