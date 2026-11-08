# Single-card analysis

`POST /analyze-card` requires the existing Supabase bearer authentication and
validated image upload. `CardAnalysisService` performs identification with
OpenAI Responses structured output (`CardIdentification`, `gpt-4.1-mini`). Its
client is injectable for tests. The synchronous SDK call runs in FastAPI's
worker thread pool, with a 45-second SDK timeout and automatic retries disabled.

The model schema has no price field. The API retains `suggested_price: "Unknown"`
for compatibility with existing single-card and bulk-crop consumers. Analysis
does not research or verify market prices. Condition remains a visual estimate.

Card creation always writes `price_amount: null`, including requests from older
clients containing a numeric `suggested_price`. Explicit inventory price edits
remain supported; they are manual values, not verified market evidence. Listing
draft generation and its separate pricing-provenance rules are unchanged.
Existing stored inventory prices are not migrated or retroactively verified.

## Identification consistency

The prompt prioritizes readable branding, exact printed numbers, and layout over
art style or character familiarity. Images request high detail. Structured
output enforces field types, not factual correctness, so a separate shared
consistency check runs after identification and before listing generation.

An exact OP##-### pattern (including case, spacing, and common dash variants)
is a One Piece consistency cue. It is not proof of a game or a card's metadata.
For example, Dragon Ball Super plus OP13-051 produces a review warning; the
application does not silently relabel the card or invent set, rarity, or price.
Plain numbers, fractions, and ambiguous/shared prefixes are not used to infer
a game. Explicit mentions of another supported game in generated copy also
require review. These conservative checks can flag legitimate crossover text.

Analysis responses add `identification_status` (`unverified` or `review_required`)
and `validation_warnings`. `unverified` means no supported consistency rule found
a conflict, not that the identification is correct. Conflicting or unknown game
results retain their proposed identity for inspection but have empty draft text.
The review UI displays warnings and disables saving. Card creation independently
rechecks fields, so omitting warning metadata does not bypass number/game checks.
Existing clients can omit the new metadata; other response fields remain intact.

Listing generation rechecks saved game/number pairs, including pre-existing
inventory records, before image retrieval or AI execution. It also checks game
mentions in newly generated listing copy before persistence. Conflicts return
422 with an identification-review message. Correct an existing inventory card's
game/number after inspecting its image, then generate a new draft. Existing
stored drafts are not rewritten; manually review or archive incorrect drafts.

No deterministic OCR, catalog lookup, or independent image classifier is added.
Unrecognized conflicts, incorrect OCR, and mutually consistent hallucinations
remain possible. The Boa Hancock / OP13-051 regression injects the observed
incorrect model response; it is not a real-image recognition benchmark.

## Bulk Scan selected-crop saving

Bulk Scan can save one selected crop at a time through the existing authenticated
`POST /cards` endpoint. Detection still returns compressed in-memory JPEG crop
previews; the exact selected crop `File` is used for both analysis and storage.
The original multi-card parent image is not persisted as the card image.

Crop analysis state is bound to the parent `File` object, crop index, crop `File`,
and request revision. Changing the upload or crop invalidates pending analysis
and save feedback, and overlapping analyses accept only the newest response.
Only one save can be active for the current crop. A failed API request permits a
retry; a successful save prevents duplicate submission.

The crop review supports game, name, set, card number, rarity, and condition
estimate edits. It has no price input, and its save payload always uses
`suggested_price: "Unknown"`; the backend independently persists a null price.
Editing any analysis field withholds the original AI listing copy. A
`review_required` result cannot be submitted until the game or card number is
edited, after which the backend runs the same consistency validation before any
inventory or image write.

The selected-crop workflow does not analyze all detections, preserve a full-size
perspective-corrected source beyond the detector's crop output, deduplicate cards
across scans, or create background jobs. Saving refreshes the current browser's
inventory list through the returned card; other clients require their normal
inventory refresh.

## Failure responses

| Status | Meaning |
| --- | --- |
| 422 | Provider refused image analysis |
| 502 | Invalid, absent, incomplete, failed, or otherwise unusable provider output; provider/connection error |
| 503 | Missing provider configuration or provider rate limit |
| 504 | Provider timeout |

Responses contain controlled messages, never raw provider error/refusal details.
Existing authentication and upload-validation responses remain unchanged.

## Image identity and saving

The frontend `AnalysisSession` tracks the exact File object plus a monotonically
increasing request revision. Selecting any image invalidates prior results and
pending callbacks, even when filenames, sizes, and timestamps match. Saving
captures the accepted result together with its analyzed File. Changing selection
during an existing save does not change that save's payload or apply its success
or error feedback to the new selection.

## Validation

Backend tests exercise the real OpenAI SDK with mocked HTTP transport, including
strict schema submission, refusal, malformed output, extra price fields,
incomplete responses, rate limits, timeouts, and persistence guards. No paid API
calls are needed. `frontend`'s `npm test` uses Node's built-in test runner for
deferred-response and stale-selection scenarios without additional dependencies.

Manual browser checks: analyze A, switch to B while A is pending, and confirm
only B's analysis can be saved; repeat with matching file metadata and an invalid
upload. Switch images during a save and confirm inventory receives the original
image/result pair. Smoke-test login, bulk-crop analysis, inventory edits, and
listing generation with configured services. Automated tests do not establish
real-model recognition accuracy or replace these browser checks.
