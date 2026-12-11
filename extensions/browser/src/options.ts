// Sign in to a JanVaani server. A server other than the local defaults needs host permission, asked for right here
// (on the person's click), so the extension holds no standing access to any other site.
const DEFAULT_SERVER = "http://localhost:8080";

const $ = <T extends HTMLElement>(id: string) => document.getElementById(id) as T;
const status = (text: string) => { $("status").textContent = text; };

async function show() {
  const { server = DEFAULT_SERVER, lang = "auto" } = await chrome.storage.local.get(["server", "lang"]);
  const { token, who } = await chrome.storage.session.get(["token", "who"]);
  $<HTMLInputElement>("server").value = server;
  $<HTMLSelectElement>("lang").value = lang;
  $("login").hidden = !!token;
  $("signed").hidden = !token;
  $("who").textContent = who ?? "";
  $("where").textContent = server;
}

$("login").addEventListener("submit", async (e) => {
  e.preventDefault();
  let server: string;
  try {
    const url = new URL($<HTMLInputElement>("server").value.trim());
    if (url.protocol !== "https:" && !["localhost", "127.0.0.1"].includes(url.hostname)) {
      return status("Use an https:// server address (http is only allowed for localhost).");
    }
    server = url.origin;
  } catch {
    return status("Enter the server address, e.g. http://localhost:8080");
  }
  if (!(await chrome.permissions.request({ origins: [`${server}/*`] }))) return status("Permission to reach that server was not given.");
  status("Signing in…");
  try {
    const r = await fetch(`${server}/api/auth/login`, { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ username: $<HTMLInputElement>("username").value, password: $<HTMLInputElement>("password").value }) });
    if (!r.ok) return status(r.status === 429 ? "Too many wrong passwords. Try again in 15 minutes." : "Wrong login ID or password.");
    const { token, user } = await r.json();
    await chrome.storage.local.set({ server });
    await chrome.storage.session.set({ token, who: user?.full_name ?? user?.username ?? "" });
    $<HTMLInputElement>("password").value = "";
    status("Signed in. Open a form and click the JanVaani icon.");
  } catch {
    status("Can't reach the JanVaani server at that address.");
  }
  void show();
});

$("logout").addEventListener("click", async () => {
  await chrome.storage.session.remove(["token", "who"]);
  status("Signed out.");
  void show();
});

$("lang").addEventListener("change", () => void chrome.storage.local.set({ lang: $<HTMLSelectElement>("lang").value }));

void show();

export {};
