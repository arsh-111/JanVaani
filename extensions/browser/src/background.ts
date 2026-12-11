// Service worker: injects the mic on a toolbar click and is the only place that holds the login token and talks to
// the JanVaani server. Pages never see the token (it lives in session storage, closed to content scripts).
// Sign-in happens on the JanVaani website: while someone is logged in there, the site hands its login to this
// extension (externally_connectable: only the JanVaani origins in the manifest can send it).
import { DEFAULT_SERVER } from "./config";

async function server(): Promise<string> {
  const { server = DEFAULT_SERVER } = await chrome.storage.local.get("server");
  return server;
}

/** Not signed in: open the JanVaani website, where signing in (Google or password) also signs in the extension.
 *  `from` is the tab the person was on: once signed in, that sign-in tab closes and the mic appears there. */
async function openSignIn(from?: number) {
  const tab = await chrome.tabs.create({ url: `${await server()}/?extension=signin` });
  await chrome.storage.session.set({ signin: { tab: tab.id, from } }); // session storage: survives the worker sleeping
}

/** Put the mic on a page (activeTab: allowed for the tab whose toolbar icon was clicked, until it navigates). */
async function showMic(tabId: number) {
  try {
    await chrome.scripting.executeScript({ target: { tabId }, files: ["content.js"] });
  } catch {
    // chrome:// pages, the Web Store and PDFs cannot be scripted: nothing to fill there
  }
}

chrome.runtime.onMessageExternal.addListener((msg: { type?: string; token?: unknown }, sender, reply) => {
  const origin = sender.origin ?? (sender.url ? new URL(sender.url).origin : "");
  if (!origin) return false;
  fromWebsite(origin, msg, sender.tab?.id).then(reply, () => reply({ ok: false }));
  return true;
});

async function fromWebsite(origin: string, msg: { type?: string; token?: unknown }, tabId?: number) {
  if (msg.type === "logout") {
    if (origin === (await server())) await chrome.storage.session.remove(["token", "who"]);
    return { ok: true };
  }
  if (msg.type !== "session" || typeof msg.token !== "string" || msg.token.length > 2000) return { ok: false };
  const { token: current } = await chrome.storage.session.get("token");
  if (current === msg.token && origin === (await server())) return backToForm(tabId);
  // never trust a token just because it arrived: the server must accept it
  const r = await fetch(`${origin}/api/auth/me`, { headers: { Authorization: `Bearer ${msg.token}` } });
  if (!r.ok) return { ok: false };
  const user = await r.json();
  await chrome.storage.local.set({ server: origin });
  await chrome.storage.session.set({ token: msg.token, who: user?.full_name ?? user?.username ?? "" });
  return backToForm(tabId);
}

/** Signed in from the tab we opened: close it and go back to the form the person started on, mic showing. */
async function backToForm(tabId?: number) {
  const { signin } = await chrome.storage.session.get("signin");
  if (!signin || tabId === undefined || signin.tab !== tabId) return { ok: true };
  await chrome.storage.session.remove("signin");
  if (typeof signin.from === "number") {
    try {
      await chrome.tabs.update(signin.from, { active: true });
      await showMic(signin.from);
    } catch { /* that tab was closed meanwhile */ }
  }
  await chrome.tabs.remove(tabId).catch(() => {});
  return { ok: true };
}

chrome.action.onClicked.addListener(async (tab) => {
  const { token } = await chrome.storage.session.get("token");
  if (!token) return void openSignIn(tab.id);
  if (tab.id !== undefined) await showMic(tab.id);
});

type Msg = { type: "transcribe"; wav: string; lang: string } | { type: "extract"; fields: unknown[]; transcript: string; context?: string; lang: string };

chrome.runtime.onMessage.addListener((msg: Msg, sender, reply) => {
  if (sender.id !== chrome.runtime.id || !sender.tab) return false; // only our own content script
  handle(msg).then(reply, () => reply({ ok: false, error: "server" })); // fetch threw: no connection to the server
  return true;
});

async function handle(msg: Msg) {
  const base = await server();
  const { token } = await chrome.storage.session.get("token");
  if (!token) { void openSignIn(); return { ok: false, error: "login" }; }
  const auth = { Authorization: `Bearer ${token}` };
  let r: Response;
  if (msg.type === "transcribe") {
    const bytes = Uint8Array.from(atob(msg.wav), (c) => c.charCodeAt(0));
    r = await fetch(`${base}/api/webform/transcribe?lang=${encodeURIComponent(msg.lang)}`,
      { method: "POST", headers: { ...auth, "Content-Type": "audio/wav" }, body: bytes });
  } else if (msg.type === "extract") {
    r = await fetch(`${base}/api/webform/extract`, { method: "POST", headers: { ...auth, "Content-Type": "application/json" },
      body: JSON.stringify({ fields: msg.fields, transcript: msg.transcript, context: String(msg.context ?? "").slice(-2000), lang: msg.lang }) });
  } else {
    return { ok: false, error: "unknown" };
  }
  if (r.status === 401) {
    await chrome.storage.session.remove(["token", "who"]);
    void openSignIn();
    return { ok: false, error: "login" };
  }
  // the server answered but refused (4xx) is not "can't reach it": say what really happened
  if (!r.ok) return { ok: false, error: r.status === 503 ? "unavailable" : r.status < 500 ? "rejected" : "server" };
  return { ok: true, data: await r.json() };
}

