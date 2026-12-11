# JanVaani Voice Fill (browser extension, MVP)

Speak your answers to any web form in Marathi, Hindi or English (mixed is fine, any order). JanVaani fills the form
on the page directly. There is no preview, no side panel and no confirm step. It **never submits**: check the answers
in the site's own controls, then submit yourself.

## Build and install (developer mode)

```bash
cd extensions/browser
npm install
npm run build        # -> dist/ (load unpacked) + janvaani-extension.zip (also copied to frontend/public)
npm test             # DOM discovery / filling tests (jsdom, incl. React-controlled inputs)
```

1. Start JanVaani: `docker compose up --build` (http://localhost:8080). If you build the extension first, the app's
   **Settings → Install browser extension** offers the zip.
2. Open `chrome://extensions` (or `edge://extensions`) and turn on **Developer mode**.
3. Click **Load unpacked** and choose `extensions/browser/dist` (or the unzipped download).
4. Click the JanVaani toolbar icon. The first time, the sign-in page opens: server `http://localhost:8080`,
   login `asha / asha123` (demo). Sign-in lasts until the browser closes.
5. Open a form and click the icon: a mic appears bottom-right. Tap it, allow the microphone, speak, then tap again.
   The status line shows e.g. "5 fields populated". Clicking the icon again hides the mic.

## How it works

| Step | Where |
|---|---|
| Toolbar click injects the mic into **this tab only** (`activeTab` + `scripting`; no standing site access) | `src/background.ts` |
| Find empty, visible, editable questions: labels, `aria-labelledby`/`aria-label`, legends, Google Forms list items, Greenhouse field containers, Workday `formLabel`, placeholders | `src/discover.ts` |
| Record 16 kHz WAV for the server (Sarvam) + browser speech recognition as the fallback | `src/recorder.ts` |
| `POST /api/webform/transcribe` (Sarvam batch STT; 503 → browser transcript), `POST /api/webform/extract` (rules, then a bounded Groq call; every value verified against the transcript) | `backend/app/webform.py` |
| Fill with native setters + `input`/`change`/`blur` (React/Vue-safe) or real clicks for radios/checkboxes, then read back each control | `src/fill.ts` |
| Floating mic in a closed Shadow DOM: idle / recording / processing / success / error | `src/widget.ts` |

Only the field schema (opaque ids `f0…`, label, type, options, limits) and the transcript go to the server: no URL,
no page HTML, no existing values. The login token stays in the service worker's session storage.

**Never touched:** passwords, OTP / verification codes, card numbers / CVV / expiry, Aadhaar / PAN / account numbers,
CAPTCHAs, hidden, disabled and read-only controls, and anything already filled in. Answers that are unsure, not an
option on the page, out of range, contradicted, or not found in what was said are left blank. If the page or form
changes while JanVaani is working, nothing is filled.

## Testing without speaking

`test/harness.html` loads the real `dist/content.js` on a synthetic hiring form and stubs only the mic, speech
recognition (`?say=...`) and the extension runtime (it calls the real API as the demo ASHA):

```bash
python -m http.server 5599 --bind 127.0.0.1    # from extensions/browser
# open http://localhost:5599/test/harness.html?server=http://localhost:8080
```

## Limits (MVP)

* The mic runs in the page, so a site whose `Permissions-Policy` blocks the microphone cannot be used.
* Forms inside cross-origin iframes (e.g. a Greenhouse board embedded on a company site) are not reached: open the
  board page itself.
* Custom dropdowns that are not a `<select>` (Google Forms dropdown, Workday prompt lists, React-Select) are skipped.
* Without `GROQ_API_KEY` only the rules run: structured answers (email, phone, numbers, dates, options) and labelled
  English "my X is Y" answers. Long narrative answers and answers in Marathi/Hindi to English labels need the AI step.
* Widget messages are English only.
