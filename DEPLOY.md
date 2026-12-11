# Deploying JanVaani

JanVaani is two containers: **frontend** (nginx: the web app, security headers, forwards `/api` and `/ws`) and
**backend** (FastAPI: interviews, database, PDFs; talks to Sarvam, Groq and Gmail). Locally and on any server with
Docker, `docker compose up -d --build` runs both. This guide covers **Railway**.

Every setting below has a default that reproduces `docker compose`, so the same code runs locally and on Railway.

| Setting | Where | Default (compose) | On Railway |
|---|---|---|---|
| `PORT` | frontend | `80` | set by Railway |
| `BACKEND_URL` | frontend | `http://backend:8000` | `http://backend.railway.internal:8000` |
| `BACKEND_IPV6` | frontend | `off` | leave unset (see "Older Railway projects") |
| `HOST` | backend | `0.0.0.0` | leave unset |
| `PORT` | backend | not used | `8000` (tells Railway's health check where to look) |

## 1. Before you start

* The code to deploy is on GitHub `main` (Railway builds from it, and rebuilds on every push to `main`).
* A Railway account signed in with GitHub, with access to the `JanVaani` repository.
* Your keys from your local `.env` (never commit `.env`).

## 2. Create the project and the backend service

1. Railway → **New Project → Deploy from GitHub repo →** `JanVaani`.
2. Open the new service → **Settings**:
   * **Service name:** `backend` (its private address becomes `backend.railway.internal`).
   * **Source → Root Directory:** `/backend` (Railway finds `backend/Dockerfile`).
   * **Region:** Southeast Asia (Singapore), the closest to India.
   * **Deploy → Healthcheck Path:** `/api/health`.
   * **Networking:** no public domain (the backend is reached only through the frontend).
   * **Serverless / App Sleeping:** off (an interview is one long WebSocket connection).
   * **Replicas:** 1 (open interviews are kept in the backend's memory; the database is one SQLite file).
3. **Volume:** right-click the service (or **+ New → Volume**), attach it to `backend`, mount path **`/data`**.
   Database, uploaded official PDFs and the spoken-question cache live there; without it every deploy wipes them.
4. **Variables** (backend):

   ```
   PORT=8000
   APP_ENV=production
   SECRET_KEY=<new random value, see below>
   DATABASE_URL=sqlite:////data/JanVaani.db
   FORM_STORE=/data/forms
   AI_MODE=real
   STT_PROVIDER=sarvam
   TTS_PROVIDER=sarvam
   SARVAM_API_KEY=<from your .env>
   LLM_PROVIDER=groq
   GROQ_API_KEY=<from your .env>
   SMTP_USER=<from your .env>
   SMTP_PASSWORD=<from your .env>
   GOOGLE_CLIENT_ID=<from your .env>
   GOOGLE_CLIENT_SECRET=<from your .env>
   GOOGLE_REDIRECT_URI=https://<frontend domain>/api/auth/google/callback
   ```

   **Sign in with Google (optional, ASHAs only).** Google Cloud Console → Credentials → OAuth client ID →
   *Web application*. Authorised JavaScript origin: `https://<frontend domain>`; authorised redirect URI: the
   `GOOGLE_REDIRECT_URI` above (the frontend domain: its nginx passes `/api` to the backend privately). While the
   consent screen is in *Testing*, add each ASHA's Gmail as a test user. Only addresses a supervisor added under
   ASHA emails can sign in; supervisors always use their password. Without these variables the button is hidden.

   Copy any other lines you use from your `.env` too (Sarvam model / voice settings, `EMAIL_PROVIDER`, ...).
   `SECRET_KEY` signs every login token: make a new one, never reuse the development value:
   `python -c "import secrets; print(secrets.token_urlsafe(48))"`.

## 3. The frontend service

5. In the same project: **+ New → GitHub Repo →** `JanVaani` again → **Settings**:
   * **Service name:** `frontend`, **Root Directory:** `/frontend`, **Region:** same as the backend.
6. **Variables** (frontend):

   ```
   BACKEND_URL=http://backend.railway.internal:8000
   APP_ENV=production
   ```

7. **Networking → Generate Domain.** If Railway asks for a port, choose the one in the frontend's `PORT` variable
   (Railway sets it; nginx listens on it). You get `https://<name>.up.railway.app`; HTTPS is required for the
   microphone.
8. Wait until both services show **Active**. The frontend log shows
   `configure-nginx: listening on <port>, /api and /ws -> http://backend.railway.internal:8000`.

## 4. First checks

* Open the domain, log in as **supervisor** and **change or remove the demo users** (their passwords are public in
  this repository).
* Run one interview on a phone: Start, answer a few questions, Stop, Resume. Check the microphone, Sarvam's voice
  and that a messy answer ("my name is …") is cleaned.
* `https://<domain>/api/health` shows the active providers (`stt: sarvam`, `llm: groq`, `tts: sarvam`).

## Afterwards

* **Updates:** push or merge to `main`; Railway rebuilds and redeploys (a short interruption while the backend restarts).
* **Backups:** download the `/data` volume regularly (or use Railway volume backups if your plan has them). It holds
  health records.
* **Costs:** Railway bills by usage (set a usage limit in the account settings); Sarvam and Groq bill separately.
* **Custom domain:** frontend → Settings → Networking → Custom Domain, then add the DNS record Railway shows.
* **Data location:** the closest Railway region is Singapore. For data kept in India, run the same
  `docker compose up -d --build` on an India-region server; no code changes are needed.
* **Uploading other forms:** the image includes Tesseract OCR (build arg `WITH_OCR`, default `true`), which reads
  scanned PDFs and forms drawn without a text layer such as the Census household schedule. Reading one of those
  takes 1–2 minutes per upload.
* **Translating uploaded forms (optional, 100% local):** install the two IndicTrans2 models on the volume once,
  from the backend service shell: `HF_TOKEN=hf_... python -m app.mt setup all` (they go to
  `/data/models/indictrans2-en-indic` and `/data/models/indictrans2-indic-en`; `MT_MODEL_DIR` / `MT_INDIC_EN_DIR`
  change that). The Hugging Face account must have accepted the IndicTrans2 terms. Translation then runs inside the
  backend, one model in memory at a time, and no wording is sent to any external service; without the models,
  supervisors type the translations in the review screen.

## Troubleshooting

| Symptom | Cause / fix |
|---|---|
| Page loads, but login / interviews fail with **502** | Frontend `BACKEND_URL` wrong, or the backend is not Active. The backend's service name must match the address (`backend` → `backend.railway.internal`). |
| Backend deploy fails its health check | Backend variable `PORT=8000` missing, or Healthcheck Path not `/api/health`. |
| Frontend does not start, log says `BACKEND_URL must look like http://host:port` | Include `http://` and `:8000`, no path. |
| Interviews / users disappear after a deploy | No volume at `/data`, or `DATABASE_URL` / `FORM_STORE` not pointing into `/data`. |
| Microphone does not work | Use the `https://` address. |
| **Older Railway projects** (created before mid-October 2025) with an IPv6-only private network | Backend `HOST=::` and frontend `BACKEND_IPV6=on`. Not needed for new projects. |
