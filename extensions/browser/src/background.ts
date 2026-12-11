// Service worker: injects the mic on a toolbar click and is the only place that holds the login token and talks to
// the JanVaani server. Pages never see the token (it lives in session storage, closed to content scripts).
// Sign-in happens on the JanVaani website: while someone is logged in there, the site hands its login to this
// extension (externally_connectable: only the JanVaani origins in the manifest can send it).
import { DEFAULT_SERVER } from "./config";

async function server(): Promise<string> {
  const { server = DEFAULT_SERVER } = await chrome.storage.local.get("server");
  return server;
}

/** Not signed in: open the JanVaani website, where signing in (Google or password) also signs in the extension. */
async function openSignIn() {
  await chrome.tabs.create({ url: `${await server()}/?extension=signin` });
}

chrome.runtime.onMessageExternal.addListener((msg: { type?: string; token?: unknown }, sender, reply) => {
  const origin = sender.origin ?? (sender.url ? new URL(sender.url).origin : "");
  if (!origin) return false;
  fromWebsite(origin, msg).then(reply, () => reply({ ok: false }));
  return true;
});

async function fromWebsite(origin: string, msg: { type?: string; token?: unknown }) {
  if (msg.type === "logout") {
    if (origin === (await server())) await chrome.storage.session.remove(["token", "who"]);
    return { ok: true };
  }
  if (msg.type !== "session" || typeof msg.token !== "string" || msg.token.length > 2000) return { ok: false };
  const { token: current } = await chrome.storage.session.get("token");
  if (current === msg.token && origin === (await server())) return { ok: true };
  // never trust a token just because it arrived: the server must accept it
  const r = await fetch(`${origin}/api/auth/me`, { headers: { Authorization: `Bearer ${msg.token}` } });
  if (!r.ok) return { ok: false };
  const user = await r.json();
  await chrome.storage.local.set({ server: origin });
  await chrome.storage.session.set({ token: msg.token, who: user?.full_name ?? user?.username ?? "" });
  return { ok: true };
}

chrome.action.onClicked.addListener(async (tab) => {
  const { token } = await chrome.storage.session.get("token");
  if (!token) return void openSignIn();
  if (tab.id === undefined) return;
  try {
    await chrome.scripting.executeScript({ target: { tabId: tab.id }, files: ["content.js"] });
  } catch {
    // chrome:// pages, the Web Store and PDFs cannot be scripted: nothing to fill there
  }
});

type Msg = { type: "transcribe"; wav: string; lang: string } | { type: "extract"; fields: unknown[]; transcript: string; context?: string; lang: string };

chrome.runtime.onMessage.addListener((msg: Msg, sender, reply) => {
  if (sender.id !== chrome.runtime.id || !sender.tab) return false; // only our own content script
  handle(msg).then(reply, () => reply({ ok: false, error: "server" }));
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
  if (!r.ok) return { ok: false, error: r.status === 503 ? "unavailable" : "server" };
  return { ok: true, data: await r.json() };
}

