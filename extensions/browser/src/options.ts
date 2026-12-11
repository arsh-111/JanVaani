// The extension's page: shows who is signed in. Signing in happens on the JanVaani website, which hands its login to
// the extension (see background.ts). "Change server" is for developers: another server needs host permission, asked
// for right here on the person's click, so the extension holds no standing access to any other site.
import { DEFAULT_SERVER } from "./config";

const $ = <T extends HTMLElement>(id: string) => document.getElementById(id) as T;
const status = (text: string) => { $("status").textContent = text; };

async function show() {
  const { server = DEFAULT_SERVER, lang = "auto" } = await chrome.storage.local.get(["server", "lang"]);
  const { token, who } = await chrome.storage.session.get(["token", "who"]);
  $<HTMLInputElement>("server").value = server;
  $<HTMLSelectElement>("lang").value = lang;
  $("out").hidden = !!token;
  $("signed").hidden = !token;
  $("who").textContent = who ?? "";
}

$("signin").addEventListener("click", async () => {
  const { server = DEFAULT_SERVER } = await chrome.storage.local.get("server");
  await chrome.tabs.create({ url: `${server}/?extension=signin` });
});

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
  await chrome.storage.local.set({ server });
  const username = $<HTMLInputElement>("username").value, password = $<HTMLInputElement>("password").value;
  if (!username || !password) {
    await chrome.storage.session.remove(["token", "who"]);
    status("Server saved. Sign in on its website.");
    return void show();
  }
  status("Signing in…");
  try {
    const r = await fetch(`${server}/api/auth/login`, { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ username, password }) });
    if (!r.ok) return status(r.status === 429 ? "Too many wrong passwords. Try again in 15 minutes." : "Wrong login ID or password.");
    const { token, user } = await r.json();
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
  status("Signed out of the extension.");
  void show();
});

$("lang").addEventListener("change", () => void chrome.storage.local.set({ lang: $<HTMLSelectElement>("lang").value }));

// the website may sign the extension in or out while this page is open
chrome.storage.onChanged.addListener((_, area) => { if (area === "session") void show(); });

void show();
