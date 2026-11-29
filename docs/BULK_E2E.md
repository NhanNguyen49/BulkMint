# Bulk card end-to-end testing

These checks exercise local detection, analysis jobs, retries, inventory saving,
listing drafts, refresh restoration, and user isolation. The browser script
replaces identification and listing generation with deterministic in-process
services. It does not make paid AI requests.

## Local prerequisites

- Start local Supabase and apply all pending local migrations, including migration
  12 (`20261128000100_idempotency_request_fingerprints.sql`):

  ```sh
  supabase start
  supabase migration up --local
  ```

- Configure `backend/.env` for the local Supabase instance. Keep the populated
  file out of Git. Install backend dependencies with `cd backend && uv sync --all-groups`.
- Run one real analysis worker from `backend/` with `uv run python analysis_worker.py`.
- Run the API from `backend/` with
  `uv run uvicorn main:app --host 127.0.0.1 --port 8001`.
- For the browser check, install frontend dependencies with `cd frontend && npm ci`,
  configure `frontend/.env.local` for the same local services, and run
  `npm run dev`. Open the frontend at `http://localhost:3000`; Next.js development
  resources may reject `127.0.0.1` as a different origin.

The test scripts require an empty pending/running analysis queue. They pause the
real worker, process only their own jobs with the mock worker, then resume the
real worker in cleanup. They create temporary local users and remove those users,
their jobs, cards, and images. Do not run the scripts against a hosted or
production Supabase instance; they reject non-loopback service URLs.

## Backend HTTP/database check

From the repository root:

```sh
cd backend
BULKMINT_E2E_MOCK=1 uv run python scripts/run_mock_batch_e2e.py
```

The check runs the annotated 9-card and 10-card fixtures through the API and
database, tests one failed job and retry, verifies duplicate requests and saves,
checks another user's access, and confirms database row counts return to baseline.

## Browser check

Install Playwright and its Chromium browser outside the repository. This version
was used for the checkpoint:

```sh
mkdir -p /tmp/bulkmint-browser-tools
npm install --prefix /tmp/bulkmint-browser-tools --no-save playwright@1.58.2
PLAYWRIGHT_BROWSERS_PATH=/tmp/bulkmint-browser-tools/browsers \
  /tmp/bulkmint-browser-tools/node_modules/.bin/playwright install chromium
```

With the local frontend running at `http://localhost:3000`, run from `backend/`:

```sh
BULKMINT_E2E_MOCK=1 \
BULKMINT_PLAYWRIGHT_MODULE=/tmp/bulkmint-browser-tools/node_modules/playwright \
PLAYWRIGHT_BROWSERS_PATH=/tmp/bulkmint-browser-tools/browsers \
uv run python scripts/run_mock_browser_e2e.py
```

The browser check saves all nine cards from the first fixture. The second fixture
detects ten candidates, but single-card preflight rejects two crops as
"Multiple cards were detected in this image"; the test verifies that only eight eligible cards are
saved. It also exercises a persisted, editable Luna listing draft using the
local deterministic service, refresh restoration, retry, review, desktop/mobile
layout, and cross-user isolation. It checks all four Smart Capture guides, a fake-camera
capture routed through normal file selection, Felix's condition evidence and manual
correction, and persistence of the corrected condition. Temporary listing drafts are included in the
cleanup baseline check. Screenshots
are written to ignored `frontend/test-artifacts/browser-batch-e2e/`. The script
prints `BROWSER E2E PASS` and `database baseline restored` on success.

## Fast checks

```sh
cd backend && uv run pytest -q tests && uv run ruff check . && uv run mypy .
cd ../frontend && npm test && npm run lint && npm run build
```

Run `npm run build` after stopping the frontend development server, then restart
the dev server before a browser E2E run.
