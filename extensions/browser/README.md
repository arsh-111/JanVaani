# JanVaani Voice Fill (browser extension, MVP)

Speak your answers to any web form in Marathi, Hindi or English (mixed is fine, any order). JanVaani fills the form
on the page directly. There is no preview, no side panel and no confirm step. It **never submits**: check the answers
in the site's own controls, then submit yourself.

## Build and install (developer mode)

```bash
cd extensions/browser
npm install
npm run build        # -> dist/ (load unpacked) + janvaani-extension.zip (also copied to frontend/public)
# commit frontend/public/janvaani-extension.zip after changing the extension: the hosted app serves that file
npm test             # DOM discovery / filling tests (jsdom, incl. React-controlled inputs)
```

1. Start JanVaani: `docker compose up --build` (http://localhost:8080). If you build the extension first, the app's
   **Settings → Install browser extension** offers the zip.
2. Open `chrome://extensions` (or `edge://extensions`) and turn on **Developer mode**.
3. Click **Load unpacked** and choose `extensions/browser/dist` (or the unzipped download).
4. Sign in on the JanVaani website (Google or login ID): the site hands its login to the extension, so there is no
   separate extension sign-in. If you are not signed in, clicking the toolbar icon on a form opens the website; once
   you are signed in there, that tab closes and the mic appears on your form.
   The extension talks to the hosted app (`https://frontend-production-25a39ee5.up.railway.app`) by default; for local
   work, sign in at `http://localhost:8080` (the extension follows the site you signed in on) or use **Change server**
   on the extension's options page. The manifest's public `key` gives the extension the same ID everywhere
   (`apkmpfpmjmajiafdaidbjiloddjmbmhg`); the website sends its login only to that ID (`VITE_EXTENSION_ID` overrides),
   and the extension accepts it only from the sites in `externally_connectable`, after checking it with the server.
5. Open a form and click the icon: a mic appears bottom-right. Tap it, allow the microphone and speak. Each answer
   is written into the page a moment after you pause, while you keep talking; the field glows briefly. Tap again to
   stop: the status line shows e.g. "5 fields populated". Clicking the icon again hides the mic.
   For a long answer, click into its box first, then tap the mic: everything you say is added to that box as you
   speak (no matching to questions), with a live word count against the box's limit ("up to 150 words").
   Without a selected box you can also name the question: "for the second question, …".

## How it works

| Step | Where |
|---|---|
| Toolbar click injects the mic into **this tab only** (`activeTab` + `scripting`; no standing site access) | `src/background.ts` |
| Find empty, visible, editable questions: labels, `aria-labelledby`/`aria-label`, legends, Google Forms list items, Greenhouse field containers, Workday `formLabel`, placeholders | `src/discover.ts` |
| Record and cut at pauses into 16 kHz WAV phrases for the server (Sarvam) + browser speech recognition as the fallback | `src/recorder.ts` |
| `POST /api/webform/transcribe` (Sarvam batch STT; 503 → browser transcript), `POST /api/webform/extract` (rules, then a bounded Groq call; every value verified against the transcript) | `backend/app/webform.py` |
| Fill with native setters + `input`/`change`/`blur` (React/Vue-safe) or real clicks for radios/checkboxes, then read back each control | `src/fill.ts` |
| Floating mic in a closed Shadow DOM: idle / recording / processing / success / error | `src/widget.ts` |

Only the field schema (opaque ids `f0…`, label, type, options, limits, and a `filled` flag) and the transcript go to
the server: no URL, no page HTML, no existing values. The login token stays in the service worker's session storage.

**Never touched:** passwords, OTP / verification codes, card numbers / CVV / expiry, Aadhaar / PAN / account numbers,
CAPTCHAs, hidden, disabled and read-only controls. Answers that are unsure, not an option on the page, out of range,
contradicted, or not found in what was said are left blank. If the page or form changes while JanVaani is working,
nothing is filled.

## Live filling

While the mic is on, the recording is cut into phrases at pauses (about 0.5 s of quiet after speech, or every 10 s of
non-stop talk; sounds shorter than 0.5 s, like a cough or a click, are ignored). A phrase is sent the moment it is
cut, even while the one before it is still being filled; answers are still written in the order they were said. Each phrase goes to `POST /api/webform/transcribe` (Sarvam, on
JanVaani's own server) and its text to `POST /api/webform/extract` straight away, with the phrase before it as `context`
(so "actually, 4" knows which question it corrects; answers already taken from the context are not repeated), and
its answers are written into the page in about a second. Fields are looked up again before every phrase, so a
question that has just been answered, by you or by JanVaani, counts as answered. Each phrase is one undo step.

If the server has no speech provider (503, e.g. local mock mode), the browser's own speech recognition (Chrome /
Edge) gives the phrases instead. Once the server has transcribed a phrase, browser recognition is switched off, so
the voice goes only to JanVaani's server. Tapping stop sends just the last phrase. If nothing was heard live, the
whole recording is sent once, as before.

**Sarvam usage.** Sarvam bills per second of audio, so only speech is sent: no silence between answers, and just
0.2 s of each pause. Each user may send `WEBFORM_STT_DAILY_SECONDS` (default 1800, i.e. 30 min) a day, counted in
India time; after that the server answers 503 `stt_quota` and the browser's recognition takes over.

## Conversational corrections

Answered fields are kept: a plain answer never overwrites them. Only a clear spoken command changes one.

| Intent | Example | Effect |
|---|---|---|
| Populate | "My current location is Pune." | fills an empty field |
| Correct | "Actually, my location is Mumbai." / "नाही नाही, चार वर्षे." | overwrites the answer |
| Replace | "Replace my expected salary with 12 LPA." / "मेरी salary बदलो 15 LPA" | overwrites the answer |
| Append | "Also mention that I have worked with Docker." / "यह भी लिखो …" | adds to text or ticks more boxes |
| Clear | "Remove the answer to the notice period question." / "… हटा दो" | empties the field |
| Undo | "Undo the last change." / "मागचा बदल रद्द करा" | restores everything the last phrase (or recording) changed |

* **Within one recording** the later answer wins only after a correction word: "three years … actually, make that
  four years" gives 4. "Sorry, 4." corrects the question answered just before. Two answers without one stay blank.
* **The intent is decided in code** from cue phrases (Marathi, Hindi, English) in the clause holding the answer, or
  in a cue-only clause just before it ("Actually, …"). The AI only maps answers to fields; it cannot turn an answer
  into a command. A bare "change" or "also" is not a command ("I want a career change", "I also know Python").
* **Your own edits win:** each control's value is noted when recording starts. A correction, append, clear or undo
  only proceeds if the control still holds that value (or what JanVaani itself just wrote). Anything you typed or
  clicked meanwhile, or after JanVaani's change, is left as it is.
* **Undo** keeps JanVaani's changes on the current page in memory, one step per phrase (live) or recording; saying it again goes a
  step further back. Leaving or reloading the page forgets them. Undo is spoken only: there is no undo button.

## Testing without speaking

`test/harness.html` loads the real `dist/content.js` on a synthetic hiring form and stubs only the mic, speech
recognition (`?say=...` heard at the end, or `window.harnessLive = [...]` for one phrase every 1.5 s while
recording) and the extension runtime (it calls the real API as the demo user):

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
