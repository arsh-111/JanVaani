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

/** The server address from the form, checked, with permission to reach it (asked on the person's click). */
async function serverFromForm(): Promise<string | null> {
  let server: string;
  try {
    const url = new URL($<HTMLInputElement>("server").value.trim());
    if (url.protocol !== "https:" && !["localhost", "127.0.0.1"].includes(url.hostname)) {
      status("Use an https:// server address (http is only allowed for localhost).");
      return null;
    }
    server = url.origin;
  } catch {
    status("Enter the server address, e.g. http://localhost:8080");
    return null;
  }
  if (!(await chrome.permissions.request({ origins: [`${server}/*`] }))) {
    status("Permission to reach that server was not given.");
    return null;
  }
  return server;
}

async function signedIn(server: string, token: string, user: { full_name?: string; username?: string } | undefined) {
  await chrome.storage.local.set({ server });
  await chrome.storage.session.set({ token, who: user?.full_name ?? user?.username ?? "" });
  $<HTMLInputElement>("password").value = "";
  status("Signed in. Open a form and click the JanVaani icon.");
}

$("login").addEventListener("submit", async (e) => {
  e.preventDefault();
  const server = await serverFromForm();
  if (!server) return;
  status("Signing in…");
  try {
    const r = await fetch(`${server}/api/auth/login`, { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ username: $<HTMLInputElement>("username").value, password: $<HTMLInputElement>("password").value }) });
    if (!r.ok) return status(r.status === 429 ? "Too many wrong passwords. Try again in 15 minutes." : "Wrong login ID or password.");
    const { token, user } = await r.json();
    await signedIn(server, token, user);
  } catch {
    status("Can't reach the JanVaani server at that address.");
  }
  void show();
});

const GOOGLE_ERRORS: Record<string, string> = {
  google_not_registered: "This Google account is not registered. Ask your supervisor to add its email address.",
  google_cancelled: "Google sign-in was cancelled.",
  google_disabled: "Google sign-in is not set up on this server.",
  google_bad_client: "This copy of the extension is not allowed to sign in with Google on that server.",
};

// The server runs the whole Google flow and hands back a one-time code in the #fragment of our chromiumapp.org
// page (only for extension IDs the server allows); the code is swapped for the usual JanVaani token.
$("google").addEventListener("click", async () => {
  const server = await serverFromForm();
  if (!server) return;
  status("Continue in the Google window…");
  let back: string | undefined;
  try {
    back = await chrome.identity.launchWebAuthFlow({ interactive: true,
      url: `${server}/api/auth/google/start?ext=${encodeURIComponent(chrome.runtime.id)}` });
  } catch {
    return status("Google sign-in was cancelled.");
  }
  const frag = new URLSearchParams(new URL(back ?? "about:blank").hash.slice(1));
  const code = frag.get("google_code");
  if (!code) return status(GOOGLE_ERRORS[frag.get("google_error") ?? ""] ?? "Google sign-in did not work. Please try again.");
  try {
    const r = await fetch(`${server}/api/auth/google/exchange`, { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ code }) });
    if (!r.ok) return status("Google sign-in took too long. Please try again.");
    const { token, user } = await r.json();
    await signedIn(server, token, user);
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
