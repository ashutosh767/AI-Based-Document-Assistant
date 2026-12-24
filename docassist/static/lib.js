// Small shared helpers: DOM building, API calls, toasts and dialogs.

export function h(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (value === undefined || value === null) continue;
    if (key.startsWith("aria-") || key.startsWith("data-") || key === "for") node.setAttribute(key, value);
    else node[key] = value;
  }
  node.append(...children.flat().filter((c) => c !== null && c !== undefined && c !== false));
  return node;
}

export class ApiError extends Error {
  constructor(message, status) {
    super(message);
    this.status = status;
  }
}

let onSignedOut = () => {};
export function whenSignedOut(callback) { onSignedOut = callback; }

export async function api(method, path, body) {
  const options = { method };
  if (body instanceof FormData) options.body = body;
  else if (body !== undefined) {
    options.body = JSON.stringify(body);
    options.headers = { "Content-Type": "application/json" };
  }
  let response;
  try {
    response = await fetch(path, options);
  } catch {
    throw new ApiError("The server is not responding. Check your connection, then try again.", 0);
  }
  if (response.status === 204) return null;
  const data = await response.json().catch(() => ({}));
  if (response.ok) return data;
  if (response.status === 401 && !path.startsWith("/api/auth/")) onSignedOut();
  const message = typeof data.detail === "string" ? data.detail : "Something went wrong. Try again.";
  throw new ApiError(message, response.status);
}

let toastTimer;
export function toast(message, bad = false) {
  const box = document.getElementById("toast");
  box.textContent = message;
  box.className = `toast show${bad ? " bad" : ""}`;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => (box.className = "toast"), bad ? 7000 : 3000);
}

/** Ask before something permanent. `ask` adds a box to fill in, whose text `run` receives. */
export function confirmDialog({ title, text, action, ask = null, run }) {
  const dialog = document.getElementById("dialog");
  const error = h("p", { className: "error", role: "alert" });
  const input = ask && h("input", { type: ask.type, autocomplete: ask.autocomplete, required: true, id: "dialog-input" });
  const confirm = h("button", { className: "danger" }, action);
  const cancel = h("button", { type: "button", className: "quiet" }, "Cancel");
  const form = h("form", {},
    h("h2", {}, title), h("p", {}, text),
    input && h("label", { for: "dialog-input" }, ask.label, input),
    error, h("div", { className: "row" }, confirm, cancel));
  cancel.onclick = () => dialog.close();
  form.onsubmit = async (event) => {
    event.preventDefault();
    confirm.disabled = true;
    try {
      await run(input ? input.value : undefined);
      dialog.close();
    } catch (e) {
      error.textContent = e.message;
    } finally {
      confirm.disabled = false;
    }
  };
  dialog.replaceChildren(form);
  dialog.showModal();
}

export function fitHeight(area) {
  area.style.height = "auto";
  area.style.height = `${area.scrollHeight + 2}px`;
}

export function when(iso) {
  const date = new Date(iso);
  const today = new Date().toDateString() === date.toDateString();
  return today
    ? date.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" })
    : date.toLocaleDateString([], { day: "numeric", month: "short", year: "numeric" });
}

export function download(name, content) {
  const url = URL.createObjectURL(new Blob([content], { type: "application/json" }));
  h("a", { href: url, download: name }).click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
