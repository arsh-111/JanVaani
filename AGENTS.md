# Repository Guidelines

## Project Structure

- `backend/app/` contains the FastAPI REST and WebSocket entry point (`main.py`), interview logic, validation, scoring, and speech and AI providers. Backend tests live in `backend/tests/`.
- `backend/app/pdfform/` ingests and fills the official CBAC PDF. Under `backend/app/forms/`, `official/` holds the source PDF, `lexicon/` holds translations and synonyms, and `active/` holds generated artifacts. Regenerate them from `backend/` with `python -m app.pdfform ingest`.
- `frontend/src/` contains React views in `components/`, shared TypeScript logic in `lib/`, and tests alongside source files. `frontend/public/` holds PWA assets, including the manifest, icons, and service worker.

## Build, Test, and Development Commands

- `docker compose up --build` builds and starts both services at `http://localhost:8080`. Mock mode works without API keys.
- For host development, create and activate a Python 3.12 virtual environment. From the root, run `pip install -r backend/requirements.txt`, then `cd backend && python -m uvicorn app.main:app --reload --port 8000`.
- In a separate terminal, run `cd frontend && npm ci && npm run dev` with Node 22. Vite serves port 5173 and proxies API and WebSocket requests. From `frontend/`, `npm run build` checks TypeScript and bundles the app.

## Coding Style

Use four spaces and `snake_case` for Python modules and functions. Use two spaces, `PascalCase` for React components and their files, and `camelCase` for TypeScript helpers. Reuse Tailwind theme tokens in `frontend/src/theme.css` and update Marathi, Hindi, and English strings together. Keep validation and scoring deterministic.

## Testing

- Backend pytest tests use `test_*.py` files and `test_*` functions. From the root, run `docker compose run --rm -e AI_MODE=mock backend python -m pytest -q`.
- Frontend tests use Vitest and React Testing Library. Name files `*.test.ts` or `*.test.tsx` and run `cd frontend && npm test`.
- Cover changed behavior, using mock providers and synthetic records. The test configuration sets no numeric coverage threshold.

## Commits and Pull Requests

Use a feature branch and write short, descriptive commit subjects. History uses plain subjects and optional prefixes such as `fix:` or `Deploy:`. In pull requests, explain the behavior change, report verification, link related issues when available, and include screenshots for visible changes.

## Configuration

Use `.env.example` as the reference for local settings. Keep credentials in the ignored `.env` and out of commits. See [DEPLOY.md](DEPLOY.md) for deployment settings.
