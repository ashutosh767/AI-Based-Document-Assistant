import { api, confirmDialog, h, toast } from "./lib.js";

const googleLink = (text, link = false) => h("a", { className: "button google", href: `/api/auth/google/start${link ? "?link=true" : ""}` },
  h("img", { src: "/static/google.svg", alt: "", width: 18, height: 18 }), text);

/** The moving 3D scene, or a still picture where WebGL is unavailable. */
function stageView() {
  const canvas = h("canvas", { "aria-hidden": "true" });
  const toggle = h("button", { type: "button", className: "quiet", hidden: true });
  const node = h("div", { className: "stage" }, toggle);
  let scene, stopped = false;
  const still = matchMedia("(prefers-reduced-motion: reduce)").matches;
  const label = () => (toggle.textContent = scene.paused ? "Play animation" : "Pause animation");
  toggle.onclick = () => { scene.setPaused(!scene.paused); label(); };
  import("./scene.js").then(({ startScene }) => (stopped ? null : startScene(canvas, node, { still }))).then((started) => {
    if (!started) return;
    if (stopped) return started.stop();
    scene = started;
    canvas.classList.add("ready");
    toggle.hidden = false;
    label();
  }).catch(() => { if (!stopped) node.prepend(h("img", { className: "still", src: "/static/scene/invoice.webp", alt: "" })); });
  return { node, canvas, stop() { stopped = true; scene?.stop(); } };
}

export async function signInView(done, notice) {
  let config = { allow_signup: true, min_password: 10, google: false };
  try { config = await api("GET", "/api/config"); } catch { /* the form reports connection errors itself */ }
  let creating = false;

  const title = h("h2");
  const email = h("input", { type: "email", autocomplete: "username", required: true, id: "email" });
  const password = h("input", { type: "password", required: true, id: "password" });
  const hint = h("small", { id: "password-hint" }, `At least ${config.min_password} characters.`);
  const error = h("p", { className: "error", role: "alert" });
  const submit = h("button");
  const swap = h("button", { type: "button", className: "link" });
  const form = h("form", { className: "sign-in" }, title,
    ...(config.google ? [googleLink("Continue with Google"), h("p", { className: "or" }, "or use your email")] : []),
    h("label", { for: "email" }, "Email", email),
    h("label", { for: "password" }, "Password", password, hint),
    error, submit, config.allow_signup && swap);

  function show() {
    title.textContent = creating ? "Create your account" : "Sign in";
    submit.textContent = creating ? "Create account" : "Sign in";
    swap.textContent = creating ? "Already have an account? Sign in" : "New here? Create an account";
    password.autocomplete = creating ? "new-password" : "current-password";
    hint.hidden = !creating;
    error.textContent = "";
  }
  swap.onclick = () => { creating = !creating; show(); email.focus(); };
  form.onsubmit = async (event) => {
    event.preventDefault();
    submit.disabled = true;
    error.textContent = "";
    try {
      await api("POST", creating ? "/api/auth/signup" : "/api/auth/login", { email: email.value, password: password.value });
      done();
    } catch (e) {
      error.textContent = e.message;
    } finally {
      submit.disabled = false;
    }
  };
  show();
  if (notice) error.textContent = notice;

  const stage = stageView();
  return {
    node: h("div", { className: "welcome desk" },
      h("div", { className: "scene" }, stage.canvas),
      h("section", { className: "pitch" },
        h("p", { className: "brand" }, "Document Assistant"),
        h("h1", {}, "Turn scans into records you can check and search"),
        h("p", { className: "lead" }, "Add invoices, ID cards and academic documents. The key details come off the page for you."),
        form),
      stage.node),
    stop: stage.stop,
  };
}

export function accountView(me, { signedOut }) {
  const current = h("input", { type: "password", autocomplete: "current-password", required: true, id: "current" });
  const fresh = h("input", { type: "password", autocomplete: "new-password", required: true, id: "fresh" });
  const error = h("p", { className: "error", role: "alert" });
  const save = h("button", {}, "Change password");
  const form = h("form", {},
    h("label", { for: "current" }, "Current password", current),
    h("label", { for: "fresh" }, "New password", fresh), error, save);
  form.onsubmit = async (event) => {
    event.preventDefault();
    save.disabled = true;
    error.textContent = "";
    try {
      await api("POST", "/api/me/password", { current: current.value, new: fresh.value });
      form.reset();
      toast("Password changed. Other devices were signed out.");
    } catch (e) { error.textContent = e.message; }
    save.disabled = false;
  };

  const remove = h("button", { type: "button", className: "danger" }, "Delete account");
  remove.onclick = () => confirmDialog({
    title: "Delete your account?",
    text: "This permanently deletes your account and every document in it. It can't be undone.",
    action: "Delete account",
    ask: me.has_password ? { label: "Your password", type: "password", autocomplete: "current-password" }
      : { label: `Type ${me.email} to confirm`, type: "email", autocomplete: "off" },
    run: async (confirm) => { await api("POST", "/api/me/delete", { confirm }); location.hash = "#/"; signedOut(); },
  });

  const disconnect = h("button", { type: "button", className: "quiet" }, "Disconnect Google");
  disconnect.onclick = async () => {
    try { await api("DELETE", "/api/me/google"); toast("Google disconnected."); signedOut(); } // draws the page again
    catch (e) { toast(e.message, true); }
  };
  const google = me.google
    ? [h("p", {}, `Connected as ${me.google}.`), me.has_password ? disconnect : h("p", { className: "soft" }, "This is how you sign in to this account.")]
    : [h("p", {}, "Connect Google to sign in without your password."), googleLink("Connect Google", true)];

  const number = (n) => n.toLocaleString();
  const usage = h("p", { className: "soft" });
  const showUsage = (ai) => {
    const today = `${number(me.calls_today)} AI ${me.calls_today === 1 ? "call" : "calls"} today, ${number(me.calls_total)} in total (${number(me.tokens_total)} tokens).`;
    usage.textContent = ai.available && !ai.own_key ? `${today} This server allows ${number(me.calls_limit)} a day.` : today;
  };
  const keep = me.retention_days
    ? `Documents are deleted automatically after ${me.retention_days} days.`
    : "Documents are kept until you delete them.";
  return {
    node: h("div", {}, h("div", { className: "band desk" }, h("div", { className: "inner narrow" }, h("h1", {}, "Account"))), h("div", { className: "account" },
      h("section", {}, h("h2", {}, "Signed in as"), h("p", {}, me.email)),
      h("section", {}, h("h2", {}, "AI service"), aiForm(me, showUsage), usage),
      h("section", {}, h("h2", {}, "Your data"),
        h("p", {}, `${number(me.documents)} ${me.documents === 1 ? "document" : "documents"} stored on this server. ${keep}`),
        h("p", { className: "soft" }, "Your files stay on this server. When AI is on for a document, its text is sent to the service you choose above.")),
      me.google || me.google_enabled ? h("section", {}, h("h2", {}, "Google sign-in"), ...google) : null,
      me.has_password ? h("section", {}, h("h2", {}, "Password"), form) : null,
      h("section", {}, h("h2", {}, "Delete account"), h("p", {}, "Removes your account and all of your documents."), remove))),
  };
}

const SERVICES = {
  gemini: {
    name: "Google Gemini", tag: "Has a free tier", keys: "https://aistudio.google.com/apikey",
    about: ["Google sets a daily limit on free use, separately for each model.",
      "On the free tier, Google may use what you send to improve its products, and people may review it. Don't send private documents.",
      "Documents recognised as ID cards are not sent to Gemini. A blurry one may not be recognised, so turn AI off before adding it."],
    limits: "https://aistudio.google.com/rate-limit",
  },
  openai: {
    name: "OpenAI", tag: "Needs paid credit", keys: "https://platform.openai.com/api-keys",
    about: ["ID numbers on ID cards are masked before the text is sent. Names and dates of birth are not."],
  },
};

function aiForm(me, onChange) {
  const form = h("form", { className: "ai" });
  const status = h("p", { className: "ai-status" });
  const choices = h("div", { className: "choices", role: "radiogroup", "aria-label": "AI service" });
  const panel = h("div", { className: "ai-panel" });
  const error = h("p", { className: "error", role: "alert" });
  const save = h("button", {}, "Save");
  let picked = me.ai.provider, key, model;

  const link = (href, text) => h("a", { href, target: "_blank", rel: "noopener noreferrer" }, text);

  function draw() {
    const option = me.ai.options.find((o) => o.id === picked), service = SERVICES[picked];
    status.textContent = me.ai.available
      ? `Using ${SERVICES[me.ai.provider].name} (${me.ai.model}) with ${me.ai.own_key ? "your key" : "this server's key"}.`
      : "AI is off. Choose a service and add a key to turn it on. Until then, documents are read with OCR and rules only.";
    choices.replaceChildren(...["gemini", "openai"].map((id) => {
      const radio = h("input", { type: "radio", name: "provider", value: id, id: `ai-${id}`, checked: id === picked });
      radio.onchange = () => { picked = id; error.textContent = ""; draw(); document.getElementById(`ai-${id}`).focus(); };
      return h("label", { for: radio.id }, radio, h("span", {}, SERVICES[id].name, h("small", {}, SERVICES[id].tag)));
    }));
    key = h("input", { type: "password", id: "ai-key", autocomplete: "off", spellcheck: false, placeholder: option.key_hint ? `Saved, ending in ${option.key_hint}` : "Paste your key" });
    model = h("select", { id: "ai-model" }, ...option.models.map((m) => h("option", { value: m }, m)));
    if (picked === me.ai.provider) model.value = me.ai.model;
    const forget = h("button", { type: "button", className: "link" }, "Remove saved key");
    forget.onclick = async () => {
      try { update(await api("DELETE", `/api/me/ai/${picked}/key`)); toast("Key removed."); }
      catch (e) { error.textContent = e.message; }
    };
    panel.replaceChildren(
      h("ul", { className: "points" }, ...service.about.map((t) => h("li", {}, t))),
      h("label", { for: "ai-key" }, "API key", key,
        h("small", {}, option.server_key && !option.key_hint ? "Optional: this server already has a key. " : "Stored encrypted and never shown again. ")),
      h("p", { className: "row links" }, link(service.keys, `Get ${picked === "openai" ? "an" : "a"} ${service.name} key`), service.limits && link(service.limits, "See your free limits"), option.key_hint && forget),
      ...(option.models.length > 1 ? [h("label", { for: "ai-model" }, "Model", model)] : []));
  }

  function update(ai) { me.ai = ai; draw(); onChange(ai); }
  form.onsubmit = async (event) => {
    event.preventDefault();
    const option = me.ai.options.find((o) => o.id === picked);
    error.textContent = "";
    if (!key.value.trim() && !option.key_hint && !option.server_key) {
      error.textContent = `Paste your ${SERVICES[picked].name} key first.`;
      return key.focus();
    }
    save.disabled = true;
    save.textContent = key.value ? "Checking key…" : "Saving…";
    try {
      update(await api("PUT", "/api/me/ai", { provider: picked, model: model.value, key: key.value.trim() || null }));
      toast(`${SERVICES[picked].name} is on.`);
    } catch (e) { error.textContent = e.message; }
    save.disabled = false;
    save.textContent = "Save";
  };
  draw();
  onChange(me.ai);
  form.append(status, choices, panel, error, save);
  return form;
}
