import type { CardAnalysisResult } from "@/types/cards";
import { hasValidFelixAssessment } from "@/lib/ai-crew";

type AnalysisReviewProps = {
  result: CardAnalysisResult;
  saving: boolean;
  saved: boolean;
  saveError: string | null;
  onSave: () => void;
  onConditionChange?: (value: string) => void;
  showSaveAction?: boolean;
};

export function AnalysisReview({
  result,
  saving,
  saved,
  saveError,
  onSave,
  onConditionChange,
  showSaveAction = true,
}: AnalysisReviewProps) {
  const warnings = result.validation_warnings ?? [];
  const reviewRequired =
    result.identification_status === "review_required" || warnings.length > 0;
  const assessment = result.condition_assessment;
  return (
    <div className="mt-6 bg-zinc-950 border border-zinc-800 rounded-xl p-5">
      <h2 className="text-xl font-semibold mb-1">Review Analysis</h2>
      <p className="mb-3 text-sm text-zinc-500">
        Confirm these details before saving.
      </p>
      {reviewRequired && (
        <div role="alert" className="mb-4 rounded-lg border border-amber-500 p-3 text-amber-200">
          <p className="font-semibold">Identification review required</p>
          <ul className="mt-2 list-disc pl-5">
            {warnings.map((warning, index) => <li key={index}>{warning}</li>)}
          </ul>
          <p className="mt-2">
            The game below is an unconfirmed model suggestion. Draft text is withheld.
            Re-analyze a clearer image showing branding and the card number before saving.
          </p>
        </div>
      )}
      <p>
        <span className="text-zinc-400">Game:</span> {result.detected_game}
      </p>
      <p>
        <span className="text-zinc-400">Card:</span> {result.card_name}
      </p>
      <p>
        <span className="text-zinc-400">Set:</span> {result.set}
      </p>
      <p>
        <span className="text-zinc-400">Rarity:</span> {result.rarity}
      </p>
      <p>
        <span className="text-zinc-400">Price:</span>{" "}
        Not researched. Add a price manually after saving.
      </p>
      <p>
        <span className="text-zinc-400">Card Number:</span>{" "}
        {result.card_number}
      </p>
      <p className="text-sm text-zinc-400">Felix original suggestion: {assessment?.category ?? "Unavailable"}</p>
      <label className="block"><span className="text-zinc-400">Seller condition (editable):</span>{" "}
        {onConditionChange ? <input aria-label="Condition suggestion" value={result.condition_guess} onChange={(event) => onConditionChange(event.target.value)} disabled={saving || saved} className="rounded border border-zinc-700 bg-zinc-900 px-2 py-1" /> : result.condition_guess}
      </label>
      <p className="text-sm text-zinc-400">Felix confidence: {assessment?.confidence ?? result.condition_confidence ?? "unscored"}. Evidence: {assessment?.evidence ?? result.condition_explanation ?? "No visual condition evidence recorded."}</p>
      {!hasValidFelixAssessment(result) && <p className="text-sm text-amber-300">Felix evidence needs manual review; no complete condition assessment was returned.</p>}
      <p className="text-sm text-amber-300">Front-only photos cannot establish complete condition. This is not a professional grade; check the back and correct the suggestion before listing.</p>

      {!reviewRequired && <div className="mt-5 border-t border-zinc-800 pt-4">
        <h3 className="font-semibold mb-2">eBay Draft</h3>
        <p>
          <span className="text-zinc-400">Title:</span> {result.ebay_title}
        </p>
        <p className="mt-2">
          <span className="text-zinc-400">Description:</span>{" "}
          {result.ebay_description}
        </p>
      </div>}

      {showSaveAction && (
        <button
          type="button"
          onClick={onSave}
          disabled={saving || saved || reviewRequired}
          className="mt-5 w-full rounded-lg bg-green-500 py-2.5 font-semibold text-black transition hover:bg-green-400 disabled:bg-zinc-700 disabled:text-zinc-300"
        >
          {saving ? "Saving…" : saved ? "Saved" : "Save to Inventory"}
        </button>
      )}

      {showSaveAction && saveError && (
        <p role="alert" className="mt-3 text-sm text-red-400">
          {saveError}
        </p>
      )}
      {showSaveAction && saved && (
        <p className="mt-3 text-sm text-green-400">Card saved to inventory.</p>
      )}
    </div>
  );
}
