JanVaani (जनवाणी)

Voice-first, multilingual (Marathi, Hindi, English — freely code-mixed) form-filling assistant for field workers. Currently configured for the Indian government CBAC (Community Based Assessment Checklist for NCD & TB) form (NHM, MoHFW), evolving toward form-agnostic PDF ingestion, standards-ready data export (FHIR/ABDM), and a cohesive human-crafted UI.

Core Principles (Non-Negotiable)

Human-in-the-loop: The field worker always has the final say (edit, type, skip, pause, resume, or confirm any field at any time). Never auto-submit a record.

Deterministic logic over AI: Scores, risk thresholds, referrals, and cross-field validations MUST be computed by deterministic code—never delegated to an LLM.

Zero-hallucination extraction: Rule-based extraction (extraction.py) runs first. LLM cleanup (openai/gpt-oss-20b via Groq) is used only for messy free-text fields and MUST pass extraction.verify_span (extracted value must exist verbatim/inflected in the transcript).

Vendor resilience: Every external AI/speech dependency must degrade gracefully (Sarvam STT -> Web Speech API -> manual typing, Sarvam TTS -> browser speechSynthesis, Groq -> rule value flagged "needs a look").

Privacy & security: Never log auth tokens, OTPs, spoken transcripts, or raw identifiers. Mask government IDs (Aadhaar/UID/Voter ID) as XXXX 9012 on screen and in generated PDFs. Keep all API keys server-side.

Collaboration & Git Flow Convention

Maintain this flow whenever we work on a feature or task:

Ask clarifying questions first: Whenever anything is ambiguous, underspecified, or doubtful, ask clear questions before writing code.

Propose a plan & get approval: Before making edits, propose a concise plan and wait for user approval (unless the user explicitly asks to jump straight in).

Create a dedicated feature branch: Before starting implementation on any feature (e.g., P1, P2), create and switch to a new branch for it (e.g., git checkout -b feat/p1-form-agnostic-engine) rather than working directly on main.

Execute & report what was done: After completing the work and running tests, clearly summarize what was changed/done and the verification results—without dumping unrequested limitations.

Architecture & Repository Layout

Frontend (frontend/src/): React 19, TypeScript, Vite, Tailwind CSS v4 (@theme tokens in theme.css), offline-capable PWA (IndexedDB sync queue, wake-lock, shell-only service worker).

App.tsx — Main interview workspace, dock, WebSocket client (/ws/session/{id}).

lib/sessionMachine.ts — Core interview state reducer.

lib/vad.ts & lib/audio.ts — Client-side silence gate (only speech frames stream over WS).

components/ — UI views (Welcome, Conversation, AnswerInput, ReviewModal, Supervisor*, OfficialForm, etc.).

Backend (backend/app/): Python 3.12, FastAPI, Pydantic v2, SQLAlchemy 2, SQLite (/data/janwani.db), PyMuPDF.

main.py — REST routes and authenticated WebSocket endpoint (first message {"type":"auth"}).

session.py — Interview state machine, turn handling, re-asks, pause/resume, background AI cleanup.

extraction.py, dialogue.py, langdetect.py, textnorm.py — Turn splitting, question fuzzy-matching, rule extractors, span verification.

validation.py & scoring.py — Pydantic schema generation, cross-field rules, CBAC scoring/referrals.

pdfform/ — analyze.py (geometry/table parser), build.py (lexicon-to-schema), fill.py (on-demand PDF rendering with Noto Sans Devanagari/Noto Sans shaping; filled PDFs are never persisted to disk), store.py, translate.py.

providers/ — sarvam.py (STT saaras:v4 / TTS bulbul:v3), groq.py, llm.py, mock.py.

Infrastructure: Two-container Docker setup (frontend nginx reverse-proxy with security headers + backend uvicorn) deployed on Railway (DEPLOY.md).

Commands & Verification

Always run relevant tests before finishing a task:

Run full stack locally (mock AI mode, no API keys required):
docker compose up --build (serves at http://localhost:8080; demo logins: asha / asha123, supervisor / super123)

Local non-Docker dev:
Backend: cd backend && PYTHONUTF8=1 ../.venv/Scripts/python -m uvicorn app.main:app --port 8000
Frontend: cd frontend && npm install && npm run dev (http://localhost:5173)

Backend tests (pytest):
docker compose run --rm -e AI_MODE=mock backend python -m pytest -q (or docker compose exec backend pytest; note: Windows Application Control may block PyMuPDF on host runs)

Frontend tests (Vitest):
docker compose exec frontend npm test (or cd frontend && npm test -- --run)

AI extraction benchmark & TTS cache warm-up:
docker compose exec backend python -m app.aibench
docker compose exec backend python -m app.ttscache warm

CLI PDF ingestion & diagnostics:
docker compose exec backend python -m app.pdfform ingest <path/to/form.pdf>
docker compose exec backend python -m app.pdfform grid out.pdf / sample cbac_form_filled.pdf

Areas We Want to Work On (Priority Order)

Work through these items one by one on dedicated branches:

P1 — Form-Agnostic PDF & Schema Engine: Decouple scoring, validation rules, conditional sections, and field IDs (a1_age, B2) into declarative form definitions/plugins so non-CBAC forms work without hard-coded assumptions. Add AcroForm widget reading (page.widgets()), scanned-PDF OCR fallback, and supervisor review/editing for newly parsed forms.

P2 — Human-Crafted Post-Login UI: Refine the post-login experience away from generic AI/card templates by using a single consistent icon set instead of raw emojis, clear visual hierarchy around the active question, Devanagari-friendly typography, and cohesive design across interview, review, and supervisor screens.

P3 — Indian Government & Health Interoperability: Build structured export formats (HL7 FHIR R4 QuestionnaireResponse / Bundle, JSON, CSV), standard code mappings (LGD, HFR, HPR, SNOMED CT, ICD-10, MDDS), webhooks/export endpoints, ABDM/ABHA readiness, and DPDP Act 2023 consent/data-minimization compliance.

P4 — Speech & Multi-Instance Scaling: Continue tuning Sarvam STT language pinning/auto-switching, offline-first sync workflows, and multi-instance/India-region deployment readiness when needed.