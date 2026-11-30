import { SUPPORTED_GAMES } from "@/types/cards";
import type { CardAnalysisResult, DetectedGame } from "@/types/cards";
import { hasValidFelixAssessment } from "@/lib/ai-crew";

export type BulkCropForm = Pick<
  CardAnalysisResult,
  "detected_game" | "card_name" | "set" | "card_number" | "rarity" | "condition_guess"
>;

type BulkCropReviewProps = {
  result: CardAnalysisResult;
  form: BulkCropForm;
  identificationEdited: boolean;
  saving: boolean;
  saved: boolean;
  saveError: string | null;
  onUpdate: <Field extends keyof BulkCropForm>(field: Field, value: BulkCropForm[Field]) => void;
  onSave: () => void;
};

export function BulkCropReview({
  result,
  form,
  identificationEdited,
  saving,
  saved,
  saveError,
  onUpdate,
  onSave,
}: BulkCropReviewProps) {
  const warnings = result.validation_warnings ?? [];
  const reviewRequired =
    result.identification_status === "review_required" || warnings.length > 0;
  const complete = Object.values(form).every((value) => value.trim().length > 0);
  const conflictNeedsEdit = reviewRequired && !identificationEdited;
  const assessment = result.condition_assessment;

  return (
    <div className="mt-6 rounded-xl border border-zinc-800 bg-zinc-950 p-5">
      <h2 className="text-xl font-semibold">Review Selected Crop</h2>
      <p className="mt-1 text-sm text-zinc-500">
        Confirm the crop and edit inventory fields before saving. No price is saved.
      </p>

      {reviewRequired && !saved && (
        <div role="alert" className="mt-4 rounded-lg border border-amber-500 p-3 text-amber-200">
          <p className="font-semibold">Identification review required</p>
          {warnings.length > 0 && (
            <ul className="mt-2 list-disc pl-5">
              {warnings.map((warning, index) => <li key={index}>{warning}</li>)}
            </ul>
          )}
          <p className="mt-2">
            Correct the game or card number from visible evidence. The server validates
            the corrected pair before saving.
          </p>
        </div>
      )}

      <div className="mt-4 grid gap-3 md:grid-cols-2">
        <label className="text-sm">
          <span className="mb-1 block text-zinc-400">Game</span>
          <select
            value={form.detected_game}
            onChange={(event) => onUpdate("detected_game", event.target.value as DetectedGame)}
            disabled={saving || saved}
            className="w-full rounded-lg border border-zinc-700 bg-zinc-900 px-3 py-2 text-white disabled:opacity-60"
          >
            {SUPPORTED_GAMES.map((game) => <option key={game}>{game}</option>)}
          </select>
        </label>
        <Field label="Card Name" value={form.card_name} disabled={saving || saved}
          onChange={(value) => onUpdate("card_name", value)} />
        <Field label="Set" value={form.set} disabled={saving || saved}
          onChange={(value) => onUpdate("set", value)} />
        <Field label="Card Number" value={form.card_number} disabled={saving || saved}
          onChange={(value) => onUpdate("card_number", value)} />
        <Field label="Rarity" value={form.rarity} disabled={saving || saved}
          onChange={(value) => onUpdate("rarity", value)} />
        <Field label="Condition Estimate" value={form.condition_guess} disabled={saving || saved}
          onChange={(value) => onUpdate("condition_guess", value)} />
      </div>
      <p className="mt-2 text-sm text-zinc-400">Felix original suggestion: {assessment?.category ?? "Unavailable"}</p>
      <p className="mt-1 text-sm text-zinc-400">Felix confidence: {assessment?.confidence ?? result.condition_confidence ?? "unscored"}. Evidence: {assessment?.evidence ?? result.condition_explanation ?? "No visual condition evidence recorded."}</p>
      {!hasValidFelixAssessment(result) && <p className="mt-1 text-sm text-amber-300">Felix evidence needs manual review; no complete condition assessment was returned.</p>}
      <p className="mt-1 text-sm text-amber-300">Front-only photos cannot establish complete condition or a professional grade. Inspect the back and correct the estimate before listing.</p>

      {conflictNeedsEdit && (
        <p className="mt-3 text-sm text-amber-300">
          Edit the game or card number to resolve the flagged conflict.
        </p>
      )}
      {!complete && <p className="mt-3 text-sm text-amber-300">Complete every field before saving.</p>}

      <button
        type="button"
        onClick={onSave}
        disabled={saving || saved || !complete || conflictNeedsEdit}
        className="mt-5 w-full rounded-lg bg-green-500 py-2.5 font-semibold text-black transition hover:bg-green-400 disabled:bg-zinc-700 disabled:text-zinc-300"
      >
        {saving ? "Saving selected crop…" : saved ? "Saved to Inventory" : "Save Selected Crop"}
      </button>

      {saveError && <p role="alert" className="mt-3 text-sm text-red-400">{saveError}</p>}
      {saved && <p role="status" className="mt-3 text-sm text-green-400">
        The analyzed crop was saved to inventory with no AI-generated price.
      </p>}
    </div>
  );
}

function Field({
  label,
  value,
  disabled,
  onChange,
}: {
  label: string;
  value: string;
  disabled: boolean;
  onChange: (value: string) => void;
}) {
  return (
    <label className="text-sm">
      <span className="mb-1 block text-zinc-400">{label}</span>
      <input
        value={value}
        disabled={disabled}
        onChange={(event) => onChange(event.target.value)}
        className="w-full rounded-lg border border-zinc-700 bg-zinc-900 px-3 py-2 text-white disabled:opacity-60"
      />
    </label>
  );
}
