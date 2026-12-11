// Hands the website's login to the JanVaani browser extension, so signing in here (Google or password) signs the
// extension in too, and logging out logs it out. `chrome.runtime` only exists on this page when an installed
// extension lists this site in its externally_connectable; otherwise this does nothing.
const EXTENSION_ID = (import.meta.env.VITE_EXTENSION_ID as string | undefined) || "admccjkmockfdflocgggjfgdacdodkdf";

type Runtime = { sendMessage: (id: string, msg: unknown, cb: () => void) => void; lastError?: unknown };

function post(msg: { type: "session"; token: string } | { type: "logout" }) {
  const rt = (globalThis as { chrome?: { runtime?: Runtime } }).chrome?.runtime;
  if (!rt?.sendMessage) return;
  try {
    rt.sendMessage(EXTENSION_ID, msg, () => void rt.lastError); // reading lastError: "not installed" is not an error here
  } catch { /* extension not installed or reloading */ }
}

export const extension = {
  signIn: (token: string) => post({ type: "session", token }),
  signOut: () => post({ type: "logout" }),
};
