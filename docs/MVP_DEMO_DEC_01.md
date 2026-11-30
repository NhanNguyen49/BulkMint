# December 1 BulkMint MVP pitch runbook

## Current working state (November 29)

| Step | Verified behavior | Pitch caveat |
| --- | --- | --- |
| Smart Capture | One camera guide supports 2×2, 2×3, 3×3 (default), and 2×5 layouts in portrait or landscape. Empty slots are allowed; captured JPEGs contain no overlay. Normal upload remains available. | Camera hardware should be checked on the pitch device. There is no live alignment detection. |
| Captain Mint and Ollie | The final-v2 OpenCV detector feeds durable identification jobs. A live single-card request and then ten original failed crops completed **11/11 jobs on the first attempt** after the worker configuration fix. | Job success does not mean card identity is correct. At least three One Piece crops were labeled Dragon Ball Super; sellers must check game, name, and number. |
| Felix | The same live vision response returned category, confidence, and evidence **11/11 times**. Review displays the suggestion and supports manual correction; the original AI assessment is preserved in inventory. | Front-only images cannot establish full condition or professional grade. |
| Rocket | The server-side JustTCG adapter is enabled locally with a backend-only key. The real browser/API flow retrieved an exact Laboon OP15-035 Near Mint/Normal/English provider-reported market quote of **$0.16 USD**, accepted it into a Luna draft, then saved a **$0.25 USD** manual asking-price override that survived refresh. | This is provider-reported market pricing, not a verified sold price. The free-tier prototype is noncommercial; commercial use needs the proper license. Manual asking price remains available. |
| Luna | Authenticated jobs create persisted, editable, review-only listing drafts; the no-paid browser rehearsal verified draft display and refresh. | Live Luna generation has not been paid-call verified. No marketplace listing is published. |

The independent holdout detector result is **48/57 labeled cards detected, 3 false positives, and 44/50 fully visible cards detected**. Crop usability awaits human scoring; do not claim it from box IoU. The ten-card regression fixture has two crops rejected by the single-card safety check, leaving eight eligible saves. Preserve those rejections in the demo.

## Reliable local startup

Run from the repository root. Keep the API, frontend, Supabase, and **one** real analysis worker running. Inspect service status and configuration first:

```sh
supabase status
backend/.venv/bin/python backend/scripts/start_local_api.py --check
backend/.venv/bin/python backend/scripts/start_local_analysis_worker.py --check
git check-ignore -v backend/.env backend/.env.local backend/.env.pre-recovery-20261129
```

If a service is not already running, start each in its own terminal:

```sh
backend/.venv/bin/python backend/scripts/start_local_api.py
backend/.venv/bin/python backend/scripts/start_local_analysis_worker.py
cd frontend && npm run dev
```

The launchers load `backend/.env` without printing credentials, replace a stale or empty inherited vision-key override, and obtain the **current local** Supabase URL and keys from `supabase status`. They retain the JustTCG setting. Check `http://127.0.0.1:8001/health`; ensure API and worker point to the same local stack. Check the job queue before stopping or restarting the worker: a pending job can make a paid vision call as soon as a real worker starts. Never restart it with `OPENAI_API_KEY=''`. The `.env*` files and recovery backup are ignored by Git.

## Safe no-paid browser rehearsal

The existing browser runner pauses the real worker, injects deterministic Ollie/Felix/Luna services in its own process, and resumes the same real worker in a `finally` block. Its browser test intercepts **only** the Rocket market-price request to exercise the manual fallback without calling JustTCG. It requires an empty queue and local endpoints. From the repository root, with the services above already running:

```sh
BULKMINT_E2E_MOCK=1 \
BULKMINT_PLAYWRIGHT_MODULE=/tmp/bulkmint-browser-tools/node_modules/playwright \
PLAYWRIGHT_BROWSERS_PATH=/tmp/bulkmint-browser-tools/browsers \
backend/.venv/bin/python backend/scripts/run_mock_browser_e2e.py
```

The Playwright module and Chromium browser must be present at those local paths. Screenshots under `frontend/test-artifacts/browser-batch-e2e/` are temporary rehearsal artifacts. The runner creates and deletes its own accounts, cards, images, jobs, and drafts. No AI or market-provider call is made by the rehearsal.

## Pitch sequence

1. Show Smart Capture's 3×3 guide and optional layouts. Capture a photograph without overlay graphics or upload the known nine-card fixture, then show detected crops and the review gate.
2. Show Ollie and Felix processing states, the identification fields, condition evidence, front-only warning, and seller correction. Use the no-paid rehearsal for a repeatable live presentation. If showing a real vision call, obtain a new paid-call authorization first; the prior **11-request budget is exhausted**.
3. Show review, retry, save to inventory, and the preserved seller-confirmed condition. Do not save a visibly wrong game or number without correction.
4. Show Rocket's verified Laboon quote evidence and its source/variant/condition/timestamp, then the editable manual asking-price override in Luna's draft. A fresh JustTCG lookup consumes a provider request; the no-paid rehearsal intentionally uses the manual fallback.
5. Show Luna's persisted editable draft and refresh. Say clearly that it is review-only and that live Luna AI generation was not part of the paid verification.

## Known issues and next actions

- Ollie mislabeled at least Lulucia Kingdom, Nola, and Braham as Dragon Ball Super in the live crop test. Seller review is mandatory; investigate identification quality after the pitch without spending unapproved API calls.
- The original ten failed jobs remain failed historical records. New idempotency keys permit safe retry; the isolated live retest created no inventory cards and cleaned its temporary jobs.
- The final-v2 detector remains provisional. Holdout crop usability and incomplete-card safety need human review; no detector tuning is planned for this pitch.
- Verify the physical camera on the pitch device. Confirm the local worker count is one, the queue is empty before rehearsals, and Rocket's exact variant/condition before accepting a price.
- Obtain separate authorization for any new paid OpenAI request. Do not present provider-reported market quotes as sold transactions or use the JustTCG prototype commercially without the proper license.

The live vision test took 5.42 seconds for one card and 42.13 seconds for the following ten jobs, with a 4.22-second median across all 11. OpenAI reported 8,338 input and 1,793 output tokens. Estimated standard GPT-4.1 mini token cost is **$0.0062 USD** at [published model rates](https://developers.openai.com/api/docs/models/gpt-4.1-mini); actual billing may differ. The temporary test account was removed, the original failed jobs were preserved, and one correctly configured real worker remained running with an empty queue.
