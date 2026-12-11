// Service worker: injects the mic on a toolbar click and is the only place that holds the login token and talks to
// the JanVaani server. Pages never see the token (it lives in session storage, closed to content scripts).
const DEFAULT_SERVER = "http://localhost:8080";

chrome.action.onClicked.addListener(async (tab) => {
  const { token } = await chrome.storage.session.get("token");
  if (!token) return void chrome.runtime.openOptionsPage();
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
  const { server = DEFAULT_SERVER } = await chrome.storage.local.get("server");
  const { token } = await chrome.storage.session.get("token");
  if (!token) { void chrome.runtime.openOptionsPage(); return { ok: false, error: "login" }; }
  const auth = { Authorization: `Bearer ${token}` };
  let r: Response;
  if (msg.type === "transcribe") {
    const bytes = Uint8Array.from(atob(msg.wav), (c) => c.charCodeAt(0));
    r = await fetch(`${server}/api/webform/transcribe?lang=${encodeURIComponent(msg.lang)}`,
      { method: "POST", headers: { ...auth, "Content-Type": "audio/wav" }, body: bytes });
  } else if (msg.type === "extract") {
    r = await fetch(`${server}/api/webform/extract`, { method: "POST", headers: { ...auth, "Content-Type": "application/json" },
      body: JSON.stringify({ fields: msg.fields, transcript: msg.transcript, context: String(msg.context ?? "").slice(-2000), lang: msg.lang }) });
  } else {
    return { ok: false, error: "unknown" };
  }
  if (r.status === 401) {
    await chrome.storage.session.remove("token");
    void chrome.runtime.openOptionsPage();
    return { ok: false, error: "login" };
  }
  if (!r.ok) return { ok: false, error: r.status === 503 ? "unavailable" : "server" };
  return { ok: true, data: await r.json() };
}

export {};
