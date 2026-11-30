# December 1 MVP demonstration path

## November 29 live service startup and vision verification

From the repository root, first verify local Supabase and the secret-bearing files without displaying their contents:

```sh
supabase status
git check-ignore -v backend/.env backend/.env.local backend/.env.pre-recovery-20261129
backend/.venv/bin/python backend/scripts/start_local_api.py --check
backend/.venv/bin/python backend/scripts/start_local_analysis_worker.py --check
```

Use separate terminals for the services when they are not already running:

```sh
backend/.venv/bin/python backend/scripts/start_local_api.py
backend/.venv/bin/python backend/scripts/start_local_analysis_worker.py
cd frontend && npm run dev
```

The local launchers read `backend/.env` without printing keys, replace any stale or empty inherited `OPENAI_API_KEY` with the saved key, and obtain current **local** Supabase URL and credentials from `supabase status`. The worker launcher retains the JustTCG configuration. Run exactly one real worker. Check that `http://127.0.0.1:8001/health` responds and that the job queue is empty before restarting services; a running worker claims pending jobs and may make paid vision calls. Do not start the worker with `OPENAI_API_KEY=''`. The no-paid browser rehearsal pauses and resumes the existing process and injects its mock service only inside its own test process; it does not change the real worker environment. The `.env*` files and recovery backup are ignored by Git, with only the example templates tracked.

The authorized live test used one single-card request and then the original ten failed card crops as a bounded batch: 11/11 identification jobs succeeded on their first attempt, and 11/11 returned a Felix category, confidence, and evidence. Median per-job elapsed time was 4.22 seconds (single: 5.42 seconds; ten-card total: 42.13 seconds). The provider reported 8,338 input and 1,793 output tokens. Estimated standard GPT-4.1 mini token cost is about $0.0062 using [OpenAI's published $0.40/$1.60 per-million input/output token rates](https://developers.openai.com/api/docs/models/gpt-4.1-mini); actual billing may differ. This used the entire 11-request authorization. The test account and jobs were cleaned, the original failed jobs were preserved, and one correctly configured worker was restored with an empty queue. Ollie produced card fields on all 11 calls, but several One Piece crops were labeled Dragon Ball Super, including Lulucia Kingdom, Nola, and Braham. Review the game and card number before saving or presenting a listing; successful job status does not verify identification accuracy. Felix's front-only suggestion also requires seller review.

## November 29 workflow update

Smart Capture is available above upload with a default 3×3 guide, 2×2/2×3/2×5 alternatives, portrait/landscape preview, and empty slots. The overlay is excluded from captured JPEGs; choose **Detect Cards** afterward. Normal upload still works. Felix now presents Ollie's visible-evidence condition category, confidence, and explanation during review, with manual correction and a front-only disclaimer. Rocket still has no connected market source or pricing credential; the existing editable price is labeled a **manual asking price**, not a sold comparable. Live Ollie and Luna calls remain paid and were not made for this update.

The HTTP 502 was traced to the API and worker processes still running the pre-Felix response schema. Both local Python services were restarted with an empty job queue and no database reset. The final no-paid browser rehearsal passed all four Smart Capture layouts, a fake-camera capture, Felix evidence and persisted manual category correction, retry, inventory save, Luna draft, both detection fixtures, mobile layout, and user isolation. It restored the database baseline and resumed the real worker. A physical-device camera check is still useful before the pitch.

## What is implemented now

| Crew member | Current implementation | Pitch-safe claim and gap |
|---|---|---|
| Captain Mint | Frontend orchestration/status in `frontend/app/components/ai-crew.tsx`; backend identification and listing orchestration in `backend/orchestration.py`; durable jobs in `backend/analysis_worker.py`. | Coordinates the current identification and listing workflows. It is not an independent model or a five-agent planner. The main crew panel does not receive Luna's listing state from the nested draft panel. |
| Ollie | `backend/card_analysis.py`, `/analysis-jobs`, worker, batch UI, and review/save flow. The real service uses OpenAI; the local browser test injects deterministic output. | Demonstrate crop selection, queued identification, human correction, retry, and inventory save using the no-paid-call mock. Do not claim independent holdout detection exceeds the measured 44/50 fully visible recall. |
| Felix | Ollie's existing vision call returns a cautious condition category, confidence, and evidence. The original suggestion is stored in nullable `cards.condition_assessment`; the seller-confirmed category remains `condition_guess`. | Front-only evidence is incomplete; no professional grade or separate model call is claimed. |
| Rocket | Server-only JustTCG adapter is wired into the inventory listing-draft review. It requires a key and explicit live enable switch, shows exact-match variants, and records an accepted provider market observation. | The current rehearsal has no credential and uses manual asking prices. Provider reports are not verified sold prices. Commercial use requires the appropriate provider license. |
| Luna | Authenticated listing job, worker, `backend/listing_generation.py`, persisted editable draft, and `frontend/app/components/listing-drafts/listing-draft-panel.tsx`. Real generation uses OpenAI; the local browser test injects deterministic output. | The no-paid-call browser run now proves job completion, draft persistence, and display. Human review remains required; no listing is published. |

## Verified local demonstration

The local frontend and API health endpoints returned HTTP 200, and the real worker was running. The browser E2E test at `frontend/tests/browser-batch-e2e.mjs` passed on 2026-11-29 with a deterministic in-process identification and listing service. It exercised login, nine-card detection, one intentional identification failure and retry, correction of one review-required card, nine inventory saves, Luna draft generation and display, a ten-card safety case, mobile layout, refresh restoration, and cross-user isolation. The ten-card fixture detects ten boxes, but single-card preflight rejects two detected crops as `multiple_cards_detected`; eight eligible cards are saved. The test intentionally verifies that neither rejected crop is silently saved. It creates temporary local accounts and restores the starting counts of cards, images, jobs, and listing drafts. It resumes the real worker in a `finally` block. No OpenAI request is made.

From the repository root, with the local frontend on port 3000, API on port 8001, Supabase, and the real worker running:

```sh
BULKMINT_E2E_MOCK=1 \
BULKMINT_PLAYWRIGHT_MODULE=/tmp/bulkmint-browser-tools/node_modules/playwright \
PLAYWRIGHT_BROWSERS_PATH=/tmp/bulkmint-browser-tools/browsers \
backend/.venv/bin/python backend/scripts/run_mock_browser_e2e.py
```

The runner refuses production, nonlocal service URLs, or a nonempty job queue before pausing the real worker. The Playwright module and Chromium browser must exist at the paths above. Test screenshots are local artifacts under `frontend/test-artifacts/browser-batch-e2e/`; they are not benchmark ground truth or repository assets.

## Shortest honest pitch sequence

1. Show the frozen independent holdout comparison and state its limitations: 48/57 detected cards, 3 false positives, 44/50 fully visible recall, and crop usability awaiting human scoring. Use `backend/test-artifacts/holdout-comparison-v1/side-by-side-review.html` to show identical native crops and the latency trade-off.
2. Use the known nine-card regression photograph for the working product demonstration. Show detection, selected crop review, identification progress, correction, retry, and inventory save. In the local mock run these are deterministic and paid-call-free; live Ollie identification would require an OpenAI request.
3. Open an inventory card's **Generate Draft** action. Show Luna's queued job, persisted editable draft, and human review. In the local mock run the service is deterministic; live Luna generation would require an OpenAI request. No marketplace publication occurs.
4. Show Felix's editable condition and preserved original suggestion. Open Rocket's **Check price** in a listing draft: with live access disabled it explains the manual fallback. If live access is later authorized, verify the exact variant before accepting a provider-reported market price.
5. If demonstrating the ten-card fixture, show the two preflight rejections as a safety gate and save only the eight eligible cards. Avoid presenting it as ten successful analyses.

## Immediate remaining work

- Have a human score the 44 matched fully visible holdout crop pairs; report usable-crop rate with all 50 fully visible labels in the denominator. This is evaluation, not detector tuning.
- Rehearse the exact no-paid-call browser path once on the pitch machine, including the local dependency paths and worker cleanup. Confirm the independent holdout review page and demo screenshots open locally.
- If a live paid-AI demo is desired, obtain explicit budget approval and use a small number of verified, single-card inputs. This runbook does not authorize paid calls.
- After the pitch, authorize and validate licensed JustTCG access if market pricing will be shown to users; evaluate a sold-comparable source separately if needed. Address holdout detection misses and incomplete-card safety on a new development split, then validate against a fresh independent set.

The Luna auto-start poll previously aborted during React development effect replay, leaving a completed worker job displayed as “Working.” `listing-draft-panel.tsx` now defers auto-start until after effect replay. The batch grid now uses a bounded mobile column so long preflight error text cannot expand the page horizontally. Both changes were verified in the browser E2E run.
