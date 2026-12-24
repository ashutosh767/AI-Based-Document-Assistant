import { api, h, toast, whenSignedOut } from "./lib.js";
import { accountView, signInView } from "./account.js";
import { documentView } from "./document.js";
import { libraryView } from "./library.js";

const view = document.getElementById("view");
const bar = document.getElementById("bar");
let me = null;
let leave = null; // stops the current view's polling and listeners
let turn = 0;

async function refreshMe() {
  me = await api("GET", "/api/me");
  return me;
}

// Coming back from Google leaves a result in the address.
const FROM_GOOGLE = {
  connected: "Google connected. You can now sign in with it.",
  taken: "That Google account is already used by another account here.",
  exists: "You already have an account with that email. Sign in with your password, then connect Google on the Account page.",
  closed: "This server is not taking new accounts.",
  off: "Google sign-in is not set up on this server yet.",
  cancelled: "Google sign-in was cancelled.",
  failed: "Google sign-in didn't work. Try again.",
};
let fromGoogle = new URLSearchParams(location.search).get("google");
if (fromGoogle) history.replaceState(null, "", location.pathname + location.hash);

async function route() {
  const mine = ++turn;
  leave?.();
  leave = null;
  const [, page = "", id = ""] = location.hash.split("/");
  try {
    await refreshMe();
  } catch (e) {
    if (mine !== turn) return;
    if (e.status !== 401) {
      const again = h("button", { type: "button" }, "Try again");
      again.onclick = route;
      return view.replaceChildren(h("section", { className: "message" }, h("h1", {}, "Can't reach the server"), h("p", {}, e.message), again));
    }
    me = null;
  }
  if (mine !== turn) return;
  bar.hidden = !me;
  document.title = "Document Assistant";
  if (!me) {
    const signIn = await signInView(() => { if (location.hash === "#/account") location.hash = "#/"; else route(); }, FROM_GOOGLE[fromGoogle]);
    if (mine !== turn) return signIn.stop();
    fromGoogle = null;
    leave = signIn.stop;
    view.replaceChildren(signIn.node);
    return;
  }
  for (const link of bar.querySelectorAll("[data-nav]")) {
    const current = link.dataset.nav === (page === "account" ? "account" : "library");
    if (current) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  const build = page === "account" ? accountView : page === "d" && id ? documentView : libraryView;
  const { node, stop } = build(me, { id, signedOut: route });
  leave = stop;
  view.replaceChildren(node);
  scrollTo(0, 0);
  if (FROM_GOOGLE[fromGoogle]) toast(FROM_GOOGLE[fromGoogle], fromGoogle !== "connected");
  fromGoogle = null;
}

whenSignedOut(() => { if (me) { me = null; route(); toast("You've been signed out. Sign in to continue."); } });
document.getElementById("logout").onclick = async () => {
  try {
    await api("POST", "/api/auth/logout");
    me = null;
    location.hash = "#/";
    route();
  } catch (e) { toast(e.message, true); }
};
addEventListener("hashchange", route);
route();
