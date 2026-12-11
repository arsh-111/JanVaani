# JanVaani · जनवाणी

JanVaani is a voice assistant that helps ASHA workers fill the **Community Based Assessment Checklist (CBAC)** for early detection of NCDs and TB (NHM, MoHFW, D.O. T-18012/03/2018-TB). It listens to the conversation between the ASHA worker and the family, converts speech to text, and maps each answer to the right form field. It validates each answer and re-asks with text-to-speech when an answer is missing or wrong. The ASHA worker then reviews and edits the answers, and JanVaani produces the filled PDF.

> JanVaani **assists**; the ASHA worker confirms every value. It does **not** diagnose or decide eligibility. It is **not** integrated with any government system. The demo uses synthetic data only.

**Deploying** (Railway or any server with Docker): see [DEPLOY.md](DEPLOY.md).

## Quick start (no API keys needed)

```bash
docker compose up --build
# open http://localhost:8080
```

The app starts with `AI_MODE=mock`. Click **Log in**, choose **Demo ASHA** (`asha / asha123`), then click **Start**. Supervisor login: `supervisor / super123`.

### Local development

```bash
python -m venv .venv && .venv/Scripts/pip install -r backend/requirements.txt   # (bin/ on Linux/macOS)
cd backend && PYTHONUTF8=1 ../.venv/Scripts/python -m uvicorn app.main:app --port 8000
cd frontend && npm install && npm run dev          # http://localhost:5173 (proxies /api and /ws)
```

The microphone needs **HTTPS or localhost**.

## Environment variables (`.env.example`)

| Var | Default | Meaning |
|---|---|---|
| `AI_MODE` | `mock` | `mock` uses deterministic providers. `real` uses the providers set below. |
| `STT_PROVIDER` | `mock` | `sarvam` \| `wispr` \| `browser` \| `mock` |
| `TTS_PROVIDER` | `browser` | `browser` (speechSynthesis) \| `sarvam` (bulbul:v3, through `/api/tts`) |
| `SARVAM_TTS_SPEAKER_MR` / `_HI` / `_EN` | *(unset)* | Optional Sarvam voice per language; unset = Sarvam's default bulbul:v3 voice. `SARVAM_TTS_PACE_<LANG>` and `SARVAM_TTS_TEMPERATURE` are optional too |
| `STT_SEND_SILENCE_FILTER` | `true` | Send mic audio to STT only around speech (adaptive-threshold gate in the browser). Pauses are not streamed; Sarvam bills per second received. `false` = stream everything, as before. Timings: `STT_PRE_ROLL_MS` (400, audio before speech is sent first), `STT_HANGOVER_MS` (1000, kept ≥ `SARVAM_SILENCE_MS`+200 so Sarvam still hears the silence that ends an utterance), `STT_TAIL_SILENCE_MS` (300), `STT_KEEPALIVE_S` (20, ping Sarvam during pauses; it drops a stream after 60 s without audio). Each interview logs `stt audio captured_s / sent_s / saved_pct` (seconds only) |
| `TTS_CACHE_ENABLED` | `true` | Fixed spoken sentences (each question, its lead-ins, fixed re-asks, the manual-entry and "could not hear" prompts) are synthesised once per language/voice and reused from `TTS_CACHE_DIR` (default `<data>/tts-cache`, i.e. `/data/tts-cache` in Docker). Key = hash of text + language + model + voice settings + format, so a new official PDF or voice never plays stale audio. Anything else (names, values, re-asks with details) is live and never stored. Optional warm-up with a real key: `docker compose exec backend python -m app.ttscache warm` (or `warm mr`). Logs hit/miss counts and characters sent to Sarvam. `false` = live TTS as before |
| `SARVAM_API_KEY` | – | Sarvam STT (realtime WS, `saaras:v4`) and TTS |
| `SARVAM_STT_MODEL` / `SARVAM_STT_MODE` | `saaras:v4` / `codemix` | Override if the Sarvam docs change |
| `WISPR_API_KEY` | – | Optional Wispr Flow adapter (experimental, exclusive access) |
| `LLM_PROVIDER` | `mock` | `groq` (recommended: small, fast answer extractor), `anthropic`, or `mock` (rules only) |
| `GROQ_API_KEY` / `GROQ_MODEL` | – / `openai/gpt-oss-20b` | Groq key (free plan) and model for answer extraction |
| `GROQ_FORM_MODEL` / `FORM_AI` | `openai/gpt-oss-120b` / `on` | Form AI for supervisors (`app/pdfform/formai.py`): after a PDF upload, and on "Tidy with AI", Groq suggests cleaned labels, natural spoken questions in en/hi/mr, translations, interviewer questions, and leaves out stray text (switched off, never deleted). Every suggestion is checked (labels only from the PDF's words, no new questions or options, scored questions untouched, nothing the supervisor edited) and marked AI for review. Only the blank form's wording is sent. Off in mock mode, without a key or with `FORM_AI=off`; consider Groq's Zero Data Retention setting |
| `AI_REFINE_TIMEOUT_S` | `3` | Longest wait for the AI clean-up; after that the rule result stays, marked "needs a look" |
| `LLM_API_KEY` / `LLM_MODEL` | – / `claude-opus-5-5` | Only for `LLM_PROVIDER=anthropic` |
| `WITH_OCR` (build) / `OCR_ENABLED` / `OCR_LANGUAGES` | `true` / `auto` / `eng+hin+mar` | Builds the backend with Tesseract (English, Hindi, Marathi; ~100 MB) so scanned form PDFs and forms drawn without a text layer (Census household schedule) can be read. `WITH_OCR=false` builds a smaller image without it; `OCR_ENABLED=false` switches it off at runtime |
| `MT_MODEL_DIR` / `MT_INDIC_EN_DIR` / `HF_TOKEN` | `/data/models/indictrans2-en-indic` / `/data/models/indictrans2-indic-en` / – | Local IndicTrans2 models (CTranslate2, int8) for the one-time translation of uploaded forms: English → Marathi/Hindi and Marathi/Hindi → English; Marathi ↔ Hindi goes through English. Only one model is loaded at a time (1 GB RAM target). Install once: `docker compose exec -e HF_TOKEN=hf_... backend python -m app.mt setup all` (the models are gated: the Hugging Face account must accept the IndicTrans2 terms). IndicTrans2 runs on this server; when form AI is on, wording it could not translate goes to Groq (blank-form text only). A model already installed under the older `/data/mt/...` folder is still found |
| `SECRET_KEY` | dev value | Signs login tokens. Change it in production. |

Keys are read only on the server; the browser never receives them. A missing key never crashes the app: `/api/health` reports "key not set" (for developers; the UI does not show configuration warnings to users), and the app falls back (see below).

**Security headers (nginx, `frontend/docker/security-headers.sh`, generated at container start):**
* On every response: `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, `X-Frame-Options: DENY`, `Permissions-Policy: microphone=(self), camera=(), geolocation=(), payment=()`, `Cross-Origin-Opener-Policy: same-origin`.
* `Content-Security-Policy`: `default-src 'self'; script-src 'self'; style-src 'self'` (no `unsafe-inline`/`unsafe-eval`: the build has no inline scripts or style tags; React sets styles through the DOM, which CSP allows), `img-src 'self' data: blob:`, `font-src 'self'`, `media-src 'self' blob: data:` (spoken questions play from a blob URL), `connect-src 'self' ws://<host> wss://<host>` (our API and live-interview WebSocket only; Sarvam/Anthropic are called by the server, never the browser), `frame-src 'self'` (PDF preview iframe), `object-src 'none'`, `base-uri 'self'`, `form-action 'self'`, `frame-ancestors 'none'`, reports to `/api/csp-report` (logged without paths, queries or samples).
* PDFs (`/api/records/{id}/pdf`, `/api/forms/official/*.pdf`) get `X-Frame-Options: SAMEORIGIN` and `frame-ancestors 'self'` instead, so only our own preview can frame them.
* `SECURITY_CSP_MODE=off|report-only|enforce` (default: `enforce` when `APP_ENV=production`, otherwise `report-only`). `Strict-Transport-Security` only when `APP_ENV=production` (run that behind HTTPS).
* Fonts are self-hosted (Fraunces, DM Sans, Noto Sans Devanagari via `@fontsource`, OFL): the app makes no request to Google or any other third party.
* **No tokens in logs:** the live-interview WebSocket is authenticated by a first `{"type": "auth", "token"}` message instead of `?token=` in its URL (the query parameter still works for older clients). Query strings are stripped from nginx's access log (`JanVaani_safe` format) and from uvicorn's access/WebSocket lines (`?<redacted>`), so PDF-link tokens and `/api/tts` text never reach the logs either.

## Architecture

```mermaid
flowchart LR
  subgraph Browser [React + TS + Vite + Tailwind]
    MIC[Mic -> AudioWorklet<br/>16 kHz PCM16] -->|binary| WS
    WSTT[Web Speech API<br/>browser STT] -->|text| WS
    MOCK[Mock utterance box] -->|text| WS
    WS((WebSocket<br/>/ws/session/id))
    UI[Progress · Conversation · Re-ask dialog · Review · PDF iframe]
    IDB[(IndexedDB<br/>drafts, outbox, audio)]
    TTS[speechSynthesis / Sarvam TTS]
  end
  subgraph Backend [FastAPI]
    SESS[InterviewSession<br/>current_question_id pointer]
    STT[STTProvider<br/>sarvam / wispr / browser / mock]
    EXT[Rule extractor<br/>numbers, yes/no, synonyms mr/hi/en]
    LLM[LLMProvider optional<br/>Claude, JSON schema]
    VAL[Pydantic v2 model<br/>built from the form read from the PDF]
    SCORE[Scoring + referral rules<br/>code only]
    OFF[(Official CBAC PDF)] -->|PyMuPDF: tables, words,<br/>exact boxes| FORM[form.json + layout.json]
    FORM --> SESS
    PDF[PyMuPDF fill of the official PDF<br/>text in cells, ovals on digits/words]
    DB[(SQLite: users, records, transcripts,<br/>extracted_answers, confirmed_answers,<br/>corrections, audit_log)]
  end
  WS <--> SESS
  SESS --> STT --> SESS
  SESS --> EXT -->|unsure| LLM
  EXT --> VAL
  LLM --> VAL
  VAL -->|fail: reask event| WS --> TTS --> MIC
  VAL -->|pass| SCORE --> PDF
  SESS --> DB
```

**Pipeline:** mic stream → streaming STT → (optional LLM) → field mapping → Pydantic validation. If validation fails, JanVaani re-asks with TTS and returns to the mic. If it passes, the ASHA worker reviews and edits, then the final PDF is generated and submitted.

### Mapping text to a field

The questions come in a fixed order, so the **conversation state** decides which field an answer belongs to, not guesswork:

* The backend keeps a `pointer` (`current_question_id`). Every *final* transcript received while the pointer is on question Q is the answer candidate for Q.
* **Answer extraction for free-text answers (names, village, sub-centre, PHC, address)** keeps only the answer, not the sentence around it ("my name is Abhi" -> "Abhi"):
  1. Rules first, instantly: lead-in phrases in mr / hi / en, romanised and Devanagari-script English ("Mazha poorn naav …", "माय नेम इज …", "I live in …"), a repeated / corrected name keeps the last version, and "don't know" (माहीत नाही, पता नहीं, …) is never stored as an answer (a required field goes to review).
  2. If what is left still looks like a sentence (pronouns, verbs, fillers, too many words), the value is shown at once but amber, the interview moves on, and a small AI model (Groq, `openai/gpt-oss-20b`) is asked in the background for the answer copied **exactly** from the transcript. The server checks the words are really in the transcript (an invented answer is refused), then replaces the value (`answer_refined` event, usually within a second).
  3. Timeout, no key, rate limit or a refused answer: the rule value stays, marked "needs a look" for the review. Structured answers (numbers, yes/no, choices, phone, dates) never use the AI.
  * The AI only receives the question and the transcript text (never audio). `docker compose exec backend python -m app.aibench` measures accuracy and speed on the transcripts already in the database.
* The rule extractor (`app/extraction.py`) reads numbers (digits, Devanagari digits, and Marathi/Hindi/English number words) and matches the synonym lists for Q only. Code-switching is accepted. If synonyms from two different options appear, JanVaani asks one clarification (at most 2). Weak cues such as "आहे" count only when nothing stronger matches. A product without a frequency ("गुटखा") triggers a clarification; JanVaani never guesses.
* The LLM runs only when the rules are unsure. Its reply must match a JSON schema built from Q's options and is validated with Pydantic. Invalid JSON is retried once, then the field goes to **needs review**. Scores are never computed by the LLM.
* "next / पुढचा / अगला" advances the pointer. Optional fields count as skipped; required ones come back at the end. If the ASHA worker is heard asking a different question (fuzzy match against all prompts), the pointer jumps to that question.
* Answers that were not stated stay `null`.

### Two interview modes

| | 👂 **Listen** (manual, default) | 🗣 **JanVaani asks** (automatic) |
|---|---|---|
| Who asks | the ASHA, in her own words, in any order | JanVaani, aloud (TTS), in form order |
| What JanVaani does | listens to the ASHA ↔ family conversation, works out **who said what**, maps each answer to the question the ASHA asked | asks, listens, re-asks aloud if needed |
| Problems | silent hint card for the ASHA (never interrupts the visit) | re-ask dialog + spoken re-ask |
| Between questions | "waiting for the ASHA's question" + suggested next + remaining list (tap to pick) | next question is spoken |

You can switch modes mid-interview. Answers collected so far are kept.

**How Listen mode tells the ASHA from the family** (`app/dialogue.py`; streaming STT has no speaker diarization):

1. **Split the segment into turns.** One STT segment may hold both people ("वय किती तुमचं? 52 वर्षे."), so it is split at question marks. Consecutive statements stay together.
2. **Classify each turn:**
   * **ASHA** if the turn is a question or request (`?`, final का, क्या/काय/किती, do you…, सांगा/बताइए/tell me).
   * Which CBAC question it is comes from topic words (IDF-weighted, with Marathi/Hindi/English/romanised paraphrase hints) or from close wording. Paraphrases and any order work: "तुमचं वय किती?", "आपकी उम्र क्या है", "How old are you?" all mean *age*.
   * **Filler**: greetings and "ठीक आहे / OK / अच्छा" are ignored.
   * **Family**: everything else. The turn is mapped to the open question.
   * If no question is open, it is mapped only when it is self-evident: personal details ("माझं वय बावन्न"), or a measurement with a unit ("92 cm"). A remark like "मला शुगर पण आहे" (my own sugar) is **not** filed as *family history of diabetes*.
   * A statement that names a CBAC topic but answers nothing is taken as the ASHA's question with its question form lost by STT ("दारू पिता का?" heard as "दारू पिटका.").
3. **Fix a wrong label.** Every bubble's speaker label (ASHA ⇄ / Family ⇄) can be tapped to flip it. The turn is then re-processed.

**Live result (2026-11-27):** a two-voice Sarvam conversation (ASHA = *priya*, respondent = *aditya*; Marathi, Hindi, English) went through the real browser mic path. All 8 question/answer pairs were labelled and mapped correctly, and JanVaani spoke 0 times.

### Languages: screen vs conversation, and code-switching

There are two independent selectors in the header:

| Selector | What it controls | Options |
|---|---|---|
| 🖥 **Screen** | the language the ASHA *reads*: buttons, labels, review table, PDF action text, translations | मराठी · हिन्दी · English |
| 🗣 **Conversation** | the language JanVaani *asks, re-asks (TTS) and listens* in | **Auto-detect** (default) · मराठी · हिन्दी · English |

* Every question, re-ask and extracted value is sent in all three languages. JanVaani speaks in the conversation language, and when the two selectors differ the screen shows a translation (`↳ …`).
* **Auto-detect** starts in the screen language and then follows the respondent. `app/langdetect.py` tags every utterance (MR / HI / EN, or e.g. `HI+EN` for code-mixed speech). It uses Devanagari and romanised marker words (`aahe`, `haan`, `mujhe` …) and words that appear in only one language's prompts or synonyms; digits and words shared by Hindi and Marathi don't count.
* **When it switches:**
  * a full sentence with ≥3 marker words switches at once;
  * otherwise it switches after **2 consecutive** answers in the new language, so a lone "no" or "OK" doesn't flip a Marathi interview to English.
  * A banner tells the ASHA when it switches.
* **A fixed choice** (मराठी / हिन्दी / English) never auto-switches. The ASHA can change it mid-interview, and the current question is re-asked in the new language.
* **What happens to the code-switching itself:**
  * **Extraction** always matches synonyms and number words from all three languages, so the language switch never loses an answer ("मेरी age 52 years है" → 52, "yes, वडिलांना BP आहे" → Yes, "firewood आणि गॅस" → firewood + LPG).
  * **Sarvam STT** gets `language_code=auto` and `mode=codemix` in Auto mode, and its detected language is used when the text alone is undecided.
  * **Browser STT** (one language at a time) restarts in the newly detected language.
  * **Wispr** is given all three languages.

### The questionnaire comes from the official PDF

JanVaani does not hard-code the CBAC questions. It reads them, and where every answer goes, from the government PDF (`backend/app/forms/official/cbac_official.pdf`, the document from `document/`) with **PyMuPDF**:

* **Read (`app/pdfform/analyze.py`)**
  * Covering-letter pages are scanned images with no text layer. They are reported and skipped, and kept unchanged in the output.
  * On the form pages, `page.find_tables()` recovers the ruled grid and `get_text("words")` / `search_for()` give character-exact boxes. From these the analyser classifies:
    * label cells with their free writing area;
    * `(Y/N) ____` blanks;
    * the identifier choices "(Aadhar Card, UID, Voter ID)";
    * Part A rows (option text, the score digit under *Circle Any*, the *Write Score* cell, and the Female/Male waist sub-columns);
    * *Total Score*;
    * the Yes/No symptom grid;
    * the un-ruled *Circle all that apply* lines, with each option word's box.
* **Build (`app/pdfform/build.py`)**
  * The PDF decides which questions exist and their order, sections and wording.
  * It also supplies the options and their scores, the age and waist bands, and "a score **above 4**" → high risk.
  * "B2: Women **only**" → asked only for women; `*` / `**` footnotes → sputum / family-tracing actions.
  * `forms/lexicon/cbac_lexicon.json` is only a *translation memory*. Each PDF question is matched to its closest concept there to get a stable id, the spoken Marathi/Hindi/English prompts, synonyms and validation ranges. On the official CBAC all 44 questions match.
  * A question the lexicon does not know still becomes a field, with an English prompt generated from the PDF text. Marathi/Hindi come from the translation memory (wording a supervisor translated before), then, on request, from the local IndicTrans2 model and then Groq (form AI, blank-form wording only); the supervisor edits them in the review screen and can delete a question that is not one. Lexicon concepts missing from the PDF are dropped.
* **Other forms (not only the CBAC).** The reader tries, per page: **fillable fields** (AcroForm widgets: text, checkbox → yes/no, radio group / combo box → choice, filled back by field name; Devanagari text is drawn on the page because PDF form fonts cannot show it), **ruled tables** (as above), a **blank ruled grid** rebuilt from the drawn lines (PyMuPDF's table finder skips a table whose answer column is empty), and **"Label: ______" lines**. A **fully scanned** PDF is read with **OCR**; scanned cover pages inside a digital form (the CBAC's) are never OCR'd. Question types for unknown labels come from the label (date, email, PIN code, phone, Aadhaar/ID, numbers, and the kind of text: person name, place, facility, address).
* **Forms drawn without a text layer (e.g. Census 2011 Household Schedule).** Every letter is a vector shape, so `app/pdfform/roster.py` renders the page, OCRs it with Tesseract and reads the geometry: white answer boxes, the black question-number badges, the dotted column separators, the repeating person rows (8 per sheet) and the code lists printed in the column heads and the page footer (`Male...1 Female...2`). Each column becomes one question with its answer kind: one digit per box, a date in DD MM YYYY boxes, a code box (+ the option name beside it), several ruled lines, or free text. Columns a later page repeats (serial number, name) become extra places for the same answer. Everything read this way is flagged *needs review* for the supervisor.
* **Per-person questions.** Such a form gets a `household_size` question and a `member` group: the per-person questions are asked for person 1, 2, ... up to that number, written on row k of the sheet, and on a second copy of the form after the eighth person. The serial number is written by the app.
* **Form rules are data, not code.** `form.json` declares everything the engine applies: `applies_if` conditions (`equals`, `not_equals`, `in`, `gte`/`lte`, `answered`, combined with `all`/`any`/`not`), derived scores (`derived_from` + `bands`), bands chosen by another answer (`bands_by`, e.g. CBAC waist by sex), non-blocking warnings (`validation.warn_below`), and `scoring` (`enabled`, threshold, `actions` with their mr/hi/en texts). The CBAC's own rules (target-group warning, referral actions, short title) live in its lexicon and apply only when the PDF *is* the CBAC; any other form borrows just wording, prompts and synonyms. A form without scoring has no score card. New answer types: `pincode`, `email`; Aadhaar numbers are checked with the Verhoeff check digit.
* **Output:** `forms/active/{form.json, layout.json, report.json, template.pdf}`. `python -m app.pdfform ingest [pdf]` regenerates it; the Docker build runs this.
* **Upload in the app (supervisor):** *Official form PDF → Upload official PDF* → **draft → review → publish**.
  * The upload is read into a **draft** (`FORM_STORE/draft`); interviews keep using the current form. The supervisor checks each question and can edit its label and spoken prompts (mr/hi/en), answer type, kind of text, required, options, or leave it out, then **publishes** it (`FORM_STORE/active`, which survives restarts) or discards it. Publishing is refused while a kept question depends on a left-out one. Edits and publishing are audited.
  * The panel lists every question read (page, options, scores, women-only, new-to-lexicon) and links to:
    * the official PDF, a sample fill on synthetic data,
    * an **alignment overlay** (every detected box drawn and labelled),
    * a **coordinate grid** (red labels every 50 pt).
  * A scanned PDF without a text layer is rejected with an explanation. *Use the bundled CBAC PDF* reverts to the bundled form.
* **Calibration:** drop `overrides.json` next to `layout.json` to nudge a field (`{"_shift": {"name": [2, 1]}}`) or replace a box (`{"phc": {"rect": [x0, y0, x1, y1]}}`). It survives re-uploads.

The coordinate-file / grid workflow (`coords.py`, `oval_coords.py`, `grids.py`, `test.py`) maps onto this as:

| Hand-made workflow | Here |
|---|---|
| `coords.py` (page 3/4 text positions) | `layout.json` text boxes, measured from the PDF cells |
| `oval_coords.py` (identifier ovals) | `layout.json` `id_types`, score-digit ovals and Part C option rings |
| `grids.py` → `grid_reference.pdf` | `python -m app.pdfform grid out.pdf` (and `overlay`) |
| `test.py` → `cbac_form_filled.pdf` | `python -m app.pdfform sample cbac_form_filled.pdf` |

### Validation and re-ask loop

`app/validation.py` builds the `CBACRecord` model with `create_model` from the generated `forms/active/form.json`. It checks for:

* missing required fields
* type errors (`age="hello"` → `invalid`)
* out-of-range values (age 0–110, waist 40–200, phone 10 digits starting 6–9, Aadhaar 12 digits)
* values that are not one of the field's options
* cross-field rules: the waist band depends on sex, Part B2 applies only to women, and the A1 band must match the age

Each problem becomes a `ValidationIssue{field_id, code: missing|invalid|out_of_range|contradiction, message}`. An age under 30 shows a **warning** but does not block the form.

For each issue the server sends `validation_failed` and then `reask`. The re-ask uses the phrase template for the chosen language and is spoken with TTS. The mic opens again, and the dialog closes when a valid answer arrives. After **3 re-asks** the field switches to **manual entry**. Confidence below 0.60 is never extracted; JanVaani asks the speaker to repeat.

### Scoring and referral rules (`app/scoring.py`)

All numbers below are read from the PDF, not coded.

* **Part A scores:**
  * A1: 30–39 → 0, 40–49 → 1, ≥50 → 2.
  * A2: never 0 / past or sometimes 1 / daily 2.
  * A3: 0/1.
  * A4 waist by sex: F ≤80/81–90/>90; M ≤90/91–100/>100.
  * A5: 0/1. A6: 0/2.
* **Total > 4:** "may be at risk, prioritise for the weekly NCD day".
* **Any B1/B2 Yes:** refer to the Medical Officer.
* **Any `*` item Yes:** sputum collection.
* **Any `**` item Yes:** tracing of family members by ANM/MPW.

### PDF: the official form, filled in place (`app/pdfform/fill.py`)

The output is **the official PDF itself**: all 4 pages, with the covering letter untouched. Each answer is written into the box measured from that PDF:

* **Text answers:** written in the cell's free area after the printed label, vertically centred and shrunk to fit. The date is dd/mm/yyyy; the identifier is masked (`XXXX 9012`).
* **Insurance:** "Y"/"N" on the `(Y/N) ____` blank.
* **Identifier type:** Aadhar Card / UID / Voter ID is ringed.
* **Part A:** the score digit under *Circle Any* is circled, the number goes in *Write Score*, and the sum in *Total Score*. The measured waist ("92 cm") is noted under the question.
* **Part B:** "Yes" / "No" in each Yes/No cell. B2 stays empty for men.
* **Part C:** ellipses ring the printed option words. An answer the paper does not print ("LPG / none of these", "None") is written in the blank space after the last option on that line and ringed, as it would be by hand.
* **Fonts:** Devanagari is shaped by PyMuPDF's HTML engine with the bundled **Noto Sans Devanagari** / Noto Sans (OFL, `app/fonts`). Fonts are subset, so a filled PDF is about 0.9 MB, the template's size.
* **Footer:** a small grey line at the bottom of the last form page gives the record id and who confirmed it, and says it is not a diagnosis.
* `GET /api/records/{id}/pdf` refills from the current answers; the UI `<iframe>` reloads after every accepted answer.

## Export to government health systems (`app/export/`)

* **What can leave:** only records the ASHA *submitted*, whose family agreed at the start of the interview to the
  check-up (`screening`) **and** to sharing (`share`). The consent, the notice version and the language are stored on
  the record (DPDP Act 2023 / Rules 2025). Everything else is refused (`409`) or, in a bulk export, skipped and counted.
* **Who:** supervisors only. Every export is written to the audit log (`/api/exports/log`).
* **Privacy in every format:** Aadhaar and other government ids are masked (`XXXX 9012`), also inside free text and
  inside the filled PDF; spoken transcripts and per-answer AI metadata are never exported. ABHA numbers / addresses
  are kept: they are how health systems link a record.
* **Formats:** `json` (canonical record, `janvaani.record/1`), `csv` (zip: records + codebook per form version +
  manifest), `fhir` (generic HL7 FHIR R4 `Questionnaire` + `QuestionnaireResponse` + `Patient`, for any form),
  `abdm` (NRCeS ABDM FHIR IG document bundles: `WellnessRecord` with coded observations, and `HealthDocumentRecord`
  carrying the masked filled PDF; health forms only).
* **Standards mapping:** CBAC has a built-in mapping (LOINC / SNOMED CT where the meaning is certain; everything else a
  JanVaani local code). Uploaded forms are mapped in the review screen's *Map to standards* step; LOINC codes are
  checked for shape and SNOMED CT ids for their check digit. Facility HFR id: the answer, else the ASHA's profile
  `hfr_id`, else `DEFAULT_HFR_ID` (a placeholder is fine for testing; no live HFR / ABDM sandbox is needed).
* **Validation:** the tests (`backend/tests/test_gov_export.py`) check the bundles' structure, NRCeS profile URLs and
  section titles, references, consent gating, masking and the absence of transcripts, all in plain pytest: no Java
  and no external validator binary. Official HL7 / NRCeS profile validation with `validator_cli.jar` is
  **intentionally not required or bundled** (it needs Java and several hundred MB, beyond the 1 GB server target).
  `test_bundles_pass_the_hl7_validator` stays skipped unless you point `FHIR_VALIDATOR_JAR` at your own copy on a
  dev machine (with `java` on the PATH; `FHIR_IG` defaults to `ndhm.in#6.5.0`). Run it before connecting to a real
  ABDM / HIE-CM environment.

## Browser extension: fill any web form by voice (`extensions/browser/`)

A Chrome/Edge Manifest V3 extension. Click its toolbar icon on any form (Google Forms, Greenhouse, Workday, plain HTML),
tap the floating mic and speak the answers in any order and language: each answer goes straight into the page's own
controls a moment after you pause, while you keep talking (browser live speech; without it, all at once when you tap
again). No preview or confirm step, and it never submits. Build, install and
limits: [extensions/browser/README.md](extensions/browser/README.md). The app's **Settings → Install browser
extension** offers the zip and the developer-mode steps.

* `POST /api/webform/extract` (any logged-in user): `{fields: [{id, label, type, options, required, min, max,
  maxlength, filled}], transcript, context, lang}` (`context`: the previous live phrase, used only to understand
  this one; answers found only in it are dropped) → `{results: [{op, field_id, value, evidence, method}], unresolved,
  ambiguous}`, in the order spoken. The schema lives for that request only and never touches the active PDF form
  (`app/webform.py`).
  * Conversational intents: `op` is `populate`, `correct`, `replace`, `append`, `clear` or `undo`, decided in code from
    Marathi/Hindi/English cue phrases ("actually", "replace … with", "also mention", "remove the answer", "undo",
    "नाही नाही", "बदलो", "हटा दो", "मागचा बदल रद्द करा"). A `filled` field changes only on correct / replace /
    append / clear; within one recording a later answer wins only after a correction cue. Details:
    [extensions/browser/README.md](extensions/browser/README.md#conversational-corrections).
  * Rules first: the only email / phone field gets the only email / phone said; labelled clauses give numbers,
    dates, options, yes/no and short "my X is Y" text; an option only one choice field offers ("I am female").
  * Then one bounded Groq structured-output call (`extract_webform`) maps the rest semantically and may lightly tidy
    narrative answers. Page text is sent as data only.
  * Every value, rule or AI, is checked in code: its evidence must be copied from the transcript (`verify_span`);
    choices must be a page option; numbers, dates, emails and phones must be in the evidence; min/max/maxlength
    hold; tidied text may only use the speaker's own words (no translation, no new facts). Conflicting answers, or
    rules and AI disagreeing on a structured answer, stay unresolved.
* `POST /api/webform/transcribe?lang=` (raw `audio/wav`, ≤ 12 MB): Sarvam batch STT (`SARVAM_BATCH_STT_URL`,
  `SARVAM_BATCH_STT_MODEL`, default `saaras:v4` with `SARVAM_STT_MODE` (default `codemix`), 25 s pieces). `503 stt_unavailable` (mock mode, no key, error)
  → the extension uses the browser's speech recognition.
* Audit: one `webform_extract` line per call with counts only; transcripts are never logged or stored.

## API

| Method | Path | |
|---|---|---|
| POST | `/api/auth/login` | Role-based login (asha / supervisor). Audited. |
| POST | `/api/sessions` | Create a record and session (ASHA only) |
| WS | `/ws/session/{id}?token=` | Audio (binary PCM) or JSON in, events out |
| GET/PATCH | `/api/records/{id}` | Read; edit with validation (writes `corrections` and the audit log) |
| POST | `/api/records/{id}/submit` | Final validation, then `confirmed_answers`, lock, audit |
| GET | `/api/records/{id}/pdf` | The official PDF, filled |
| GET | `/api/forms/official` | Questions, options, scores and pages read from the official PDF |
| POST/DELETE | `/api/forms/official` | Upload a form PDF into a draft (raw `application/pdf` body, supervisor) / revert to bundled |
| GET/DELETE | `/api/forms/draft` | Supervisor: the draft read from an upload / discard it |
| PATCH | `/api/forms/draft/fields/{id}` | Supervisor: edit a draft question (`label`, `prompts`, `type`, `kind`, `required`, `options`, `include`) |
| POST | `/api/forms/draft/publish` | Supervisor: the reviewed draft becomes the active form |
| GET | `/api/forms/official/{template,sample,overlay,grid}.pdf` | The PDF, a synthetic sample fill, the alignment overlay, the coordinate grid |
| POST | `/api/records/{id}/review` | Supervisor: `{field_id, action: confirm|correct, value}` on an answer that needs a look (also after submit); audited, correction logged |
| DELETE | `/api/records/{id}` | Supervisor: remove an interview permanently (answers, transcripts, corrections, saved audio); refused while it is open on an ASHA's device; audited without content |
| GET | `/api/records?view=review|all|drafts` | Records with a `to_review` count; abandoned drafts (in progress > 24 h) only under `drafts` |
| GET | `/api/records/{id}/pages`, `/api/records/{id}/pages/{n}.png` | Filled form pages as images (phones without an inline PDF viewer) |
| GET | `/api/status/speech` | Supervisor: speech recognition / spoken questions state (`ok`, `out_of_credits`, `key_rejected`, `unavailable`, …) |
| POST | `/api/records/{id}/consent` | ASHA: record the family's consent (`screening`, `share`, `notice_version`, `language`); after submit only withdrawing `share` is allowed |
| GET | `/api/records/{id}/export?format=json\|csv\|fhir\|abdm` | Supervisor: one submitted, consented record in a standard format; audited |
| GET | `/api/exports?format=&form_id=&from=&to=` | Supervisor: bulk export (skipped records are counted in the manifest); audited |
| GET | `/api/exports/log` | Supervisor: who exported what, when |
| GET/PUT | `/api/forms/{id}/versions/{v}/standards` | Supervisor: a form's mapping to standards (roles, LOINC / SNOMED CT codes); drafts only for PUT |
| POST | `/api/webform/extract`, `/api/webform/transcribe` | Browser extension: map a transcript onto a web form's fields / transcribe a WAV clip (login required) |
| GET | `/api/form`, `/api/health`, `/api/i18n/{lang}`, `/api/mock/fixtures`, `/api/tts` (login required; cached question audio with `ETag`), `/api/audit`, `/api/records?flagged=1` | |

**WebSocket events:** `session`, `state`, `question`, `partial_transcript`, `final_transcript`, `answer_extracted`, `validation_failed`, `reask`, `manual_entry`, `noise`, `progress`, `pdf_updated`, `done`, `stt_error`, `provider_warning`.

**Client messages:** `utterance`, `browser_transcript`, `speech_end`, `manual`, `skip`, `goto`, `lang`, `finish`.

## Demo script (about 3 minutes, mock mode)

1. `docker compose up --build` and open http://localhost:8080. Point out the welcome screen, the screen-language buttons (मराठी default) and the disclaimer.
2. Click **Log in**, then **Demo ASHA**, then **Start**. General information is prefilled from the ASHA profile (6 of 43).
3. Open **Demo tools** and tap the sample answers ("speak") for name, identifier ("skip"), and so on. The conversation shows grey partials that turn solid, ✓ extracted values with green or amber confidence badges, and the PDF preview filling in.
4. At **age**, tap **✗ hello**. The **re-ask dialog** opens with the question, speaker icon, TTS and a pulsing mic. Tap the correct answer and the dialog closes.
5. *(optional)* At **A2** tap **✗ गुटखा**. JanVaani asks one clarification ("how often?") instead of guessing.
6. Or tick **Auto-play demo** to run the rest, including the scripted wrong answers.
7. In the **Review** modal, show the score, checklist actions, transcript vs value, and confidence badges. Click **Modify**, change the address, then **Save** (this logs a correction). Click **Regenerate PDF**, then **Submit** (the record locks and the audit log is written). Then **Download PDF**: the file downloads and the app returns to the start screen for the next interview.
8. Log in as **supervisor** to see the flagged records (noisy / manual_entry / contradiction / needs_review) and the audit log.

## Running with real Sarvam speech (live demo)

1. Put the key in **`.env`** (git-ignored), not `.env.example`. Set `AI_MODE=real`, `STT_PROVIDER=sarvam`, `TTS_PROVIDER=sarvam` and `SARVAM_API_KEY=…`.
2. Run `docker compose up -d --build`, then open **http://localhost:8080** in Chrome or Edge. Localhost counts as a secure origin, so the microphone works without HTTPS. Allow the microphone.
3. Click **Log in → Demo ASHA → Start** and speak.
   * The conversation box shows grey live partials and then each final transcript with its language tag (MR / HI / EN / HI+EN) and confidence.
   * Next come ✓ extracted values (green or amber).
   * A wrong answer opens the re-ask dialog, spoken by **Sarvam's voice** (bulbul:v3).
   * Language switches show a banner, and the PDF fills in live.

**How STT language is handled (measured live, 2026-11-27):**

* With Sarvam's own `language_code=auto`, Marathi came back romanised and tagged `en-IN` ("Mazha vay 52 varsha aahe").
* Pinning the stream to `mr-IN`/`hi-IN` with `mode=codemix` returned clean Devanagari with English words kept as-is. All 10 test utterances were extracted correctly.
* So JanVaani **pins Sarvam to the active conversation language**. In Auto mode it detects a switch from the transcript text and **reconnects the stream in the new language** (mr → hi → en seen live).
* Trade-off: a stream pinned to Marathi sometimes renders short Hindi answers in Marathi ("मैं महिला हूँ" → "मी महिला आहे"). A switch to Hindi may therefore take one or two extra answers. If the family clearly speaks Hindi throughout, choose हिन्दी as the conversation language.
* `SARVAM_STT_LANGUAGE=auto` switches back to Sarvam's own detection. `LOG_LEVEL=DEBUG` logs every Sarvam event.

## Providers, costs and fallbacks

| Layer | Primary | Fallback chain |
|---|---|---|
| STT | Sarvam realtime WS `wss://api.sarvam.ai/speech-to-text-realtime/ws` (`saaras:v4`, mr-IN/hi-IN/en-IN, 16 kHz linear16, base64 `audio_input`) | key missing / provider error → **browser Web Speech** (Chrome, keyless, needs internet) → **manual entry screen** (also used when the mic is denied) |
| STT (optional) | Wispr Flow WS (dictation-oriented, exclusive access; one socket per utterance, commit on end of speech) | same as above |
| Extraction | Deterministic rules (free, offline) | LLM only when unsure; if the LLM is missing or fails → field marked *needs review* |
| TTS | Browser speechSynthesis (free; uses mr-IN/hi-IN voices if the device has them) | Sarvam `bulbul:v3` via `/api/tts` if enabled (Sarvam's default voice). In *JanVaani asks* mode each question is spoken with a natural lead-in in its language (a greeting first; then e.g. "बरं.", "अच्छा जी।", "Alright, next one."; "let's continue in Hindi" after a switch). The screen and the form keep the plain wording |
| Network | – | Offline banner. Drafts, queued messages and offline audio go to IndexedDB and sync on reconnect (`/api/records/{id}/audio`). |

**Cost control:**

* The LLM is called only for unsure answers, never for every turn.
* STT is billed by audio duration, so audio streams only during a session and pauses while JanVaani speaks.
* Check current Sarvam and Anthropic pricing before a pilot. Prices are not hard-coded here.

The LLM call sends the `server-side-fallback` beta header with `fallbacks: "default"`; remove both in `app/providers/llm.py` if they are not wanted.

**Live-verified:** the Sarvam realtime endpoint was contacted with a deliberately invalid key, and it returned the documented `{"event":"error"}` message and a 1003 close. JanVaani then switched to browser STT.

**Not verified:** Sarvam and Wispr with *valid* keys, and the Claude LLM path. No keys were available, so these adapters follow the docs but have not been exercised end to end.

## Accounts: sign-up and forgotten password by email code

* **Supervisor first:** *ASHA email addresses* (supervisor screen) lists the addresses allowed to sign up. Only these addresses can create an account, once.
* **Sign up (ASHA):** *Create account* → email address → **one** code by email → choose a login ID + password + confirm → back to *Log in*.
* **Forgot password:** email address → **one** code by email → new password + confirm → a "password changed" email → *Log in*. It never reveals whether an address has an account, and it logs out the ASHA's other devices.
* **Log in** is by **login ID** + password only (not the email address). 5 wrong passwords lock that login ID for 15 minutes.
* **Password rules:** at least 8 characters, a letter and a number, not a common password, not containing the login ID or the email name (live checklist; the server enforces the same rules). Stored with PBKDF2-SHA256, 600k iterations.
* **Codes:** 6 digits, valid 5 min, 5 tries, 45 s before resending, 5 per hour per address, per-IP limit; a new code cancels the old one; only an HMAC of the code is stored. Emails are in English, Hindi and Marathi.
* **Email:** free through Gmail SMTP (about 500 emails a day). Put `SMTP_USER` (the Gmail address) and `SMTP_PASSWORD` (a Gmail *App Password*: 2-Step Verification on → Google Account → Security → App passwords) in `.env`; recreate the backend (`docker compose up -d --force-recreate backend`). Without them, `EMAIL_PROVIDER` falls back to `mock` (server log only, development) which is refused when `APP_ENV=production`. Codes can land in spam at first: ask ASHAs to mark them "not spam".
* API: `POST /api/auth/otp {email, purpose: signup|reset}`, `POST /api/auth/otp/verify` → `{ticket}`, `POST /api/auth/signup {ticket, login_id, password, confirm}`, `POST /api/auth/password-reset {ticket, password, confirm}`; supervisor: `GET/POST /api/asha-emails`, `DELETE /api/asha-emails/{id}` (only addresses without an account).
* **Sign in with Google (ASHAs only):** `GET /api/auth/providers` → `{google}`; `GET /api/auth/google/start` → Google (OpenID Connect code flow with PKCE, state and nonce in a signed HttpOnly cookie; scopes `openid email profile`); `GET /api/auth/google/callback` → back to `/#google_code=…`; `POST /api/auth/google/exchange {code}` → `{token, user}` (code: single use, 60 s). Only supervisor-registered addresses with a Google-verified email; the first sign-in creates the ASHA account from the supervisor's entry and binds it to that Google account; supervisors never. Settings: `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `GOOGLE_REDIRECT_URI` ([DEPLOY.md](DEPLOY.md)). The browser extension signs in through the website: the site hands its login to the extension (`externally_connectable`, `frontend/src/lib/extension.ts`).

## In the field

* **Stop** asks once: *Review now* marks every unanswered question for review and opens the review (submit still needs the required answers; fill them in with *Modify*), or *Continue interview*.
* **Names** are stored without the sentence around them ("माझं पूर्ण नाव … आहे" → the name); greetings and questions are never taken as a name; odd leftovers are marked *needs a look*.
* **Remaining questions** are grouped under the form's translated section titles with per-section progress and a search box.
* **Supervisor review queue:** *Needs review / All / Abandoned drafts*; each record has *Review*, *Open PDF* and *Remove* (asks first; permanent). Review lists each unsure answer with what was heard, *Confirm* or *Correct*. Plus a speech-service status card (e.g. *Out of credits*).
* **Phones:** installable app (manifest + service worker caching only the app shell, never `/api` or `/ws`; opens without signal), the screen stays on while recording, and phones without an inline PDF viewer (Android Chrome) see the form as page images.

## Tests

```bash
docker compose run --rm -e AI_MODE=mock backend python -m pytest -q   # ~290 tests (PyMuPDF available in the image)
cd frontend && npm test -- --run                                      # ~112 tests
```

Neither suite needs Java, `validator_cli.jar`, a translation model or any API key: the one HL7-validator test is skipped
unless `FHIR_VALIDATOR_JAR` is set, and translation tests use a stand-in for the local model (one test fails if
translation ever opens a network connection).

PyMuPDF's native library can be blocked by Windows Application Control. If so, run backend tests in Docker as above. A host run skips the PDF tests.

* **Official-PDF tests (`test_official_pdf.py`):**
  * reading the 4-page PDF (scanned pages detected; 13 text, 6 scored, 23 Yes/No, 2 circle items);
  * character-exact boxes;
  * every score, band, threshold, flag and women-only rule coming from the PDF;
  * an edited PDF producing a different questionnaire (removed question, new question, changed score and threshold);
  * the filled PDF having the answers inside the measured boxes and ovals centred on the right digits and words, with the source untouched;
  * upload API (roles, non-PDF, scanned-only, audit, reset);
  * `overrides.json`.
* **pytest:** validation (incl. `age="hello"`), ranges, Aadhaar, cross-field rules, scoring, waist by sex, B2 skip logic, the >4 threshold, referral rules, mr/hi/en synonym and number extraction, and commands / question detection. Integration tests run a **complete mock WebSocket session** with a wrong answer → re-ask → fix → done → PATCH edit → PDF → submit → lock → supervisor audit, plus 3 re-asks → manual entry and low-confidence → repeat.
* **Language tests:** detection of mr/hi/en and romanised speech, extraction from code-mixed answers, auto-switch with hysteresis, fixed mode never switching, and the ASHA changing language mid-session.
* **vitest:** progress bar (en/mr, clamp) and the UI state machine (connecting/listening, partial→final, re-ask open/close, manual, done/review, banners, badges).

## Repo layout

```
backend/app/forms/official/cbac_official.pdf   the government CBAC PDF (questionnaire source + fill template)
backend/app/forms/active/              generated from it: form.json, layout.json, report.json, template.pdf
backend/app/forms/lexicon/cbac_lexicon.json    translation memory: mr/hi/en prompts, synonyms, validation per concept
backend/app/pdfform/                   analyze (PyMuPDF) -> build -> fill; debug (grid, overlay); store (upload)
backend/app/forms/mock_fixtures.json   canned utterances + demo script
backend/app/i18n/{mr,hi,en}.json       system phrases (re-ask, silence, noise, referral text)
backend/app/{session,extraction,validation,scoring,pdf,db,auth,main}.py
backend/app/providers/                 base, mock, sarvam, wispr, llm
frontend/src/                          App, components/, lib/ (sessionMachine, audio, speech, offline, i18n)
```

## Known limitations

* Speaker labels are best effort. A transcript is labelled ASHA if it matches a question prompt; there is no diarization.
* The number words cover 0–100 in mr/hi/en. Larger spoken numbers should come out of STT as digits.
* Browser STT and TTS quality for Marathi depends on the device and Chrome.
* Questions the lexicon does not know get generated prompts. They are understandable, but less natural than the hand-written Marathi/Hindi ones.
* Records keep their answers by field id. Uploading a different form re-renders older records on the new template, so do it between survey rounds.
* The consent notice (`ConsentDialog`, `notice_version` `2026-12-v1`) and the built-in CBAC code mapping are drafts: have them reviewed (legal / DPDP and a terminology expert) before a production rollout.
* The Marathi/Hindi → English model download (`MT_INDIC_EN_ARCHIVE_URL`, default AI4Bharat's `indic-en-dist.tar.gz` in the BPCC dataset) has not been exercised here; if the file moves, point the variable at the distilled indic-en CTranslate2 checkpoint.
