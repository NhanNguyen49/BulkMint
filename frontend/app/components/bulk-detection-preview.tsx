"use client";

import { useEffect, useRef, useState } from "react";

import { BulkCropReview } from "./bulk-crop-review";
import type { BulkCropForm } from "./bulk-crop-review";

import { createCard } from "@/lib/api/cards";
import {
  AnalysisJobError,
  createIdempotencyKey,
  createIdentificationJob,
  isAbortError,
  pollAnalysisJob,
  type AnalysisJob,
  type AnalysisJobState,
} from "@/lib/api/analysis-jobs";
import { detectCardsInImage } from "@/lib/api/detection";
import { errorMessage, reportUnexpectedError } from "@/lib/api/client";
import { BulkCropSession } from "@/lib/bulk-crop-session";
import { createClient } from "@/lib/supabase/client";
import {
  batchProgress,
  bulkSaveKey,
  bulkStatusLabel,
  canRestoreBatch,
  compactBatchItems,
  createBatchItems,
  createUploadId,
  expandPersistedBatchItems,
  fileSha256,
  formatBulkAnalysisError,
  mergePersistedBatchItems,
  retryBatchKey,
  isBulkSaveEligible,
  runBoundedBatch,
  shouldSubmitBatchJob,
  statusAfterBatchError,
  type BulkAnalysisItem,
  type PersistedBulkAnalysis,
} from "@/lib/bulk-analysis-batch";
import type { CardAnalysisResult, InventoryCard } from "@/types/cards";
import type {
  CardDetectionDebugStages,
  CardDetectionResponse,
} from "@/types/detection";

function cropFileFromDataUri(dataUri: string, index: number): File {
  const [metadata, encoded] = dataUri.split(",", 2);
  const contentType = metadata.match(/^data:(.*?);base64$/)?.[1] ?? "image/jpeg";
  const binary = window.atob(encoded);
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i += 1) {
    bytes[i] = binary.charCodeAt(i);
  }
  return new File([bytes], `detected-card-${index}.jpg`, { type: contentType });
}

const DEBUG_STAGE_LABELS: Array<{
  key: keyof CardDetectionDebugStages;
  label: string;
}> = [
  { key: "edge_map", label: "Edge map" },
  { key: "adaptive_threshold", label: "Adaptive threshold" },
  { key: "morphology_result", label: "Morphology result" },
  { key: "accepted_contours", label: "Accepted contours" },
  { key: "rejected_contours", label: "Rejected contours" },
];

type BulkDetectionPreviewProps = {
  selectedFile: File | null;
  selectedImage: string | null;
  onCardSaved?: (card: InventoryCard) => void;
  onBatchActivity?: (active: boolean) => void;
  onCrewUpdate?: (state: AnalysisJobState | null, analysis: CardAnalysisResult | null) => void;
};

export function BulkDetectionPreview({
  selectedFile,
  selectedImage,
  onCardSaved,
  onBatchActivity,
  onCrewUpdate,
}: BulkDetectionPreviewProps) {
  const [result, setResult] = useState<CardDetectionResponse | null>(null);
  const [selectedDetectionIndex, setSelectedDetectionIndex] = useState<number | null>(
    null,
  );
  const [analysisResult, setAnalysisResult] = useState<CardAnalysisResult | null>(
    null,
  );
  const [analysisForm, setAnalysisForm] = useState<BulkCropForm | null>(null);
  const [detectedParentFile, setDetectedParentFile] = useState<File | null>(null);
  const [detecting, setDetecting] = useState(false);
  const [analyzing, setAnalyzing] = useState(false);
  const [analysisJobState, setAnalysisJobState] = useState<AnalysisJobState | null>(null);
  const [saving, setSaving] = useState(false);
  const [saved, setSaved] = useState(false);
  const [formEdited, setFormEdited] = useState(false);
  const [identificationEdited, setIdentificationEdited] = useState(false);
  const [batchItems, setBatchItems] = useState<BulkAnalysisItem[]>([]);
  const [batchSelectedIndex, setBatchSelectedIndex] = useState<number | null>(null);
  const [batchRunning, setBatchRunning] = useState(false);
  const [batchSaving, setBatchSaving] = useState(false);
  const batchRevision = useRef(0);
  const batchController = useRef<AbortController | null>(null);
  const batchLastAnalysis = useRef<CardAnalysisResult | null>(null);
  const batchHadFailure = useRef(false);
  const batchStorageKey = "bulkmint-bulk-analysis";
  const uploadId = useRef<string | null>(null);
  const sourceSha256 = useRef<string | null>(null);
  const ownerId = useRef<string | null>(null);
  const firstSelection = useRef(true);
  const [identityReady, setIdentityReady] = useState(false);
  const [showDetectorDebug, setShowDetectorDebug] = useState(false);
  const [detectionError, setDetectionError] = useState<string | null>(null);
  const [analysisError, setAnalysisError] = useState<string | null>(null);
  const [saveError, setSaveError] = useState<string | null>(null);
  const selectedFileRef = useRef<File | null>(selectedFile);
  const detectionRevision = useRef(0);
  const analysisController = useRef<AbortController | null>(null);
  const cropSession = useRef(new BulkCropSession<CardAnalysisResult>());

  const hasStaleResult = result !== null && detectedParentFile !== selectedFile;

  useEffect(() => {
    analysisController.current?.abort();
    analysisController.current = null;
    batchController.current?.abort();
    batchController.current = null;
    selectedFileRef.current = selectedFile;
    cropSession.current.selectParent(selectedFile);
    detectionRevision.current += 1;
    // A parent-image change invalidates detection, crop analysis, and save feedback.
    setResult(null);
    setDetectedParentFile(null);
    setSelectedDetectionIndex(null);
    setAnalysisResult(null);
    setAnalysisForm(null);
    setDetectionError(null);
    setAnalysisError(null);
    setAnalysisJobState(null);
    setSaveError(null);
    setDetecting(false);
    setAnalyzing(false);
    setSaving(false);
    setSaved(false);
    setBatchSaving(false);
    setFormEdited(false);
    setIdentificationEdited(false);
    setBatchItems([]);
    setBatchSelectedIndex(null);
    setBatchRunning(false);
    onBatchActivity?.(false);
    batchRevision.current += 1;
  }, [onBatchActivity, selectedFile]);

  useEffect(() => {
    if (!selectedFile || typeof window === "undefined") return;
    let active = true;
    const mayRestore = firstSelection.current;
    firstSelection.current = false;
    uploadId.current = createUploadId();
    sourceSha256.current = null;
    ownerId.current = null;
    setIdentityReady(false);
    void Promise.all([
      fileSha256(selectedFile),
      createClient().auth.getSession(),
    ]).then(([digest, sessionResult]) => {
      if (!active || selectedFileRef.current !== selectedFile) return;
      sourceSha256.current = digest;
      ownerId.current = sessionResult.data.session?.user.id ?? null;
      let saved: PersistedBulkAnalysis | null = null;
      try {
        const raw = window.sessionStorage.getItem(batchStorageKey);
        saved = raw ? JSON.parse(raw) as PersistedBulkAnalysis : null;
      } catch {
        // Invalid or obsolete session state is discarded below.
      }
      if (mayRestore && canRestoreBatch(saved, digest, ownerId.current)) {
        uploadId.current = saved.uploadId;
        setResult((current) => current ?? saved.result);
        setDetectedParentFile((current) => current ?? selectedFile);
        setBatchItems((current) => mergePersistedBatchItems(current, expandPersistedBatchItems(saved)));
      } else {
        window.sessionStorage.removeItem(batchStorageKey);
      }
      setIdentityReady(true);
    }).catch(() => {
      if (active) setDetectionError("Unable to read the selected image.");
    });
    return () => { active = false; };
  }, [selectedFile]);

  useEffect(() => {
    if (
      typeof window === "undefined" ||
      !selectedFile ||
      !identityReady ||
      !uploadId.current ||
      !sourceSha256.current ||
      !ownerId.current ||
      !result ||
      detectedParentFile !== selectedFile ||
      !batchItems.length
    ) return;
    try {
      window.sessionStorage.setItem(batchStorageKey, JSON.stringify({
        ownerId: ownerId.current,
        uploadId: uploadId.current,
        sourceSha256: sourceSha256.current,
        result,
        items: compactBatchItems(batchItems),
      }));
    } catch {
      return;
    }
  }, [batchItems, detectedParentFile, identityReady, result, selectedFile]);

  async function detectCards() {
    const parentFile = selectedFile;
    if (!parentFile || !identityReady) {
      setDetectionError("Upload an image above before detecting cards.");
      return;
    }

    setDetecting(true);
    setDetectionError(null);
    setAnalysisError(null);
    setResult(null);
    setSelectedDetectionIndex(null);
    setAnalysisResult(null);
    setDetectedParentFile(null);
    setAnalysisForm(null);
    setSaveError(null);
    setSaving(false);
    setSaved(false);
    setBatchSaving(false);
    setBatchItems([]);
    setBatchSelectedIndex(null);
    batchController.current?.abort();
    batchController.current = null;
    batchRevision.current += 1;
    uploadId.current = createUploadId();
    onBatchActivity?.(false);
    const requestRevision = ++detectionRevision.current;

    try {
      const detectionResult = await detectCardsInImage(parentFile, {
        debug: showDetectorDebug,
      });
      if (
        requestRevision !== detectionRevision.current ||
        selectedFileRef.current !== parentFile
      ) return;
      setResult(detectionResult);
      setDetectedParentFile(parentFile);
      setBatchItems(createBatchItems(detectionResult.detections, uploadId.current!));
    } catch (error) {
      if (requestRevision !== detectionRevision.current) return;
      reportUnexpectedError("Bulk detection error:", error);
      setDetectionError(errorMessage(error, "Unable to detect cards."));
    } finally {
      if (requestRevision === detectionRevision.current) setDetecting(false);
    }
  }

  function clearResults() {
    window.sessionStorage.removeItem(batchStorageKey);
    analysisController.current?.abort();
    analysisController.current = null;
    batchController.current?.abort();
    batchController.current = null;
    detectionRevision.current += 1;
    cropSession.current.selectParent(selectedFile);
    setResult(null);
    setSelectedDetectionIndex(null);
    setAnalysisResult(null);
    setDetectedParentFile(null);
    setAnalysisForm(null);
    setDetectionError(null);
    setAnalysisError(null);
    setAnalysisJobState(null);
    setSaveError(null);
    setDetecting(false);
    setAnalyzing(false);
    setSaving(false);
    setSaved(false);
    setFormEdited(false);
    setIdentificationEdited(false);
    setBatchItems([]);
    setBatchSelectedIndex(null);
    batchRevision.current += 1;
  }

  function selectDetection(index: number, cropImage: string) {
    if (!selectedFile || detectedParentFile !== selectedFile) return;
    try {
      analysisController.current?.abort();
      analysisController.current = null;
      const cropFile = cropFileFromDataUri(cropImage, index);
      if (!cropSession.current.selectCrop(selectedFile, index, cropFile)) return;
      setSelectedDetectionIndex(index);
      setAnalysisError(null);
      setAnalysisJobState(null);
      setAnalysisResult(null);
      setAnalysisForm(null);
      setSaveError(null);
      setAnalyzing(false);
      setSaving(false);
      setSaved(false);
      setBatchSelectedIndex(index);
      setFormEdited(false);
      setIdentificationEdited(false);
      onCrewUpdate?.(null, null);
      const batchItem = batchItems.find((item) => item.index === index);
      if (
        batchItem?.analysis &&
        (batchItem.status === "completed" || batchItem.status === "review_required")
      ) {
        const form = batchItem.form ?? {
          detected_game: batchItem.analysis.detected_game,
          card_name: batchItem.analysis.card_name,
          set: batchItem.analysis.set,
          card_number: batchItem.analysis.card_number,
          rarity: batchItem.analysis.rarity,
          condition_guess: batchItem.analysis.condition_guess,
        };
        setAnalysisResult(batchItem.analysis);
        onCrewUpdate?.(batchItem.status, batchItem.analysis);
        setAnalysisForm(form);
        setIdentificationEdited(batchItem.identificationEdited);
        setSaved(batchItem.saveStatus === "saved");
      }
    } catch (error) {
      reportUnexpectedError("Crop preparation error:", error);
      setAnalysisError("Unable to prepare the selected crop.");
    }
  }

  async function analyzeSelectedCard() {
    const request = cropSession.current.beginAnalysis();
    if (!request) {
      setAnalysisError("Select a detected crop before analyzing.");
      return;
    }

    setAnalyzing(true);
    setAnalysisJobState("queued");
    onCrewUpdate?.("queued", null);
    setAnalysisError(null);
    setAnalysisResult(null);
    setAnalysisForm(null);
    setSaveError(null);
    setSaved(false);

    const controller = new AbortController();
    analysisController.current?.abort();
    analysisController.current = controller;
    try {
      const job = await createIdentificationJob(request.cropFile, createIdempotencyKey());
      const completed = await pollAnalysisJob(job, {
        signal: controller.signal,
        onUpdate: (updated) => {
          setAnalysisJobState(updated.state);
          if (updated.state === "queued" || updated.state === "running") onCrewUpdate?.(updated.state, null);
        },
      });
      const data = completed.result?.analysis;
      if (!data) throw new Error("The analysis job returned no identification result.");
      if (!cropSession.current.completeAnalysis(request, data)) return;
      setAnalysisResult(data);
      onCrewUpdate?.(completed.state, data);
      setAnalysisForm({
        detected_game: data.detected_game,
        card_name: data.card_name,
        set: data.set,
        card_number: data.card_number,
        rarity: data.rarity,
        condition_guess: data.condition_guess,
      });
      setFormEdited(false);
      setIdentificationEdited(false);
    } catch (error) {
      if (!cropSession.current.isCurrent(request)) return;
      if (isAbortError(error)) return;
      setAnalysisJobState("failed");
      onCrewUpdate?.("failed", null);
      reportUnexpectedError("Selected crop analysis error:", error);
      setAnalysisError(
        error instanceof AnalysisJobError
          ? error.message
          : errorMessage(error, "Unable to analyze selected crop."),
      );
    } finally {
      if (cropSession.current.isCurrent(request)) setAnalyzing(false);
      if (analysisController.current === controller) analysisController.current = null;
    }
  }

  async function runBatchItem(item: BulkAnalysisItem, revision: number) {
    const update = (values: Partial<BulkAnalysisItem>) => {
      if (batchRevision.current !== revision) return;
      setBatchItems((current) => current.map((entry) =>
        entry.index === item.index ? { ...entry, ...values } : entry,
      ));
    };
    let stage: "prepare" | "submit" | "poll" | "result" = "prepare";
    let submittedJob: AnalysisJob | null = item.job;
    const diagnostic = (job: AnalysisJob | null, state?: string) => {
      if (process.env.NODE_ENV !== "production") {
        console.debug("[Bulk Scan] batch job", {
          crop: item.index,
          job: job?.id.slice(-8) ?? null,
          stage,
          state: state ?? job?.state ?? null,
        });
      }
    };
    try {
      if (batchRevision.current !== revision || !batchController.current) return;
      const signal = batchController.current.signal;
      const retryKey = item.job?.state === "failed"
        ? retryBatchKey(uploadId.current!, item.index)
        : item.idempotencyKey;
      update({ status: "queued", error: null, idempotencyKey: retryKey });
      const cropFile = cropFileFromDataUri(item.cropImage, item.index);
      stage = "submit";
      const job = shouldSubmitBatchJob(item)
        ? await createIdentificationJob(cropFile, retryKey)
        : item.job!;
      submittedJob = job;
      diagnostic(job, job.state);
      update({ job, status: job.state });
      stage = "poll";
      const completed = await pollAnalysisJob(job, {
        signal,
        onUpdate: (updated) => {
          submittedJob = updated;
          diagnostic(updated, updated.state);
          update({ job: updated, status: updated.state });
        },
      });
      stage = "result";
      const analysis = completed.result?.analysis;
      if (!analysis) throw new Error("The analysis job returned no identification result.");
      batchLastAnalysis.current = analysis;
      update({ job: completed, status: completed.state, analysis, error: null });
      update({
        form: {
          detected_game: analysis.detected_game,
          card_name: analysis.card_name,
          set: analysis.set,
          card_number: analysis.card_number,
          rarity: analysis.rarity,
          condition_guess: analysis.condition_guess,
        },
      });
    } catch (error) {
      if (batchRevision.current !== revision || isAbortError(error)) return;
      batchHadFailure.current = true;
      if (error instanceof AnalysisJobError) submittedJob = error.job;
      diagnostic(submittedJob, submittedJob?.state);
      update({
        status: statusAfterBatchError(submittedJob, stage),
        job: submittedJob,
        error: error instanceof AnalysisJobError
          ? `Analysis job failed (${error.job.error?.code ?? "unknown"}): ${error.message}`
          : formatBulkAnalysisError(error, stage),
      });
    }
  }

  async function analyzeAllCards() {
    if (!result || hasStaleResult || batchRunning || result.detections.length === 0) return;
    const revision = ++batchRevision.current;
    batchController.current?.abort();
    batchController.current = new AbortController();
    const sourceItems = batchItems.length === result.detections.length
      ? batchItems
      : createBatchItems(result.detections, uploadId.current!);
    const queue = sourceItems.filter((item) =>
      item.status === "idle" || item.status === "failed" || item.status === "stalled" || item.status === "queued" || item.status === "running"
    );
    if (!queue.length) return;
    setBatchItems(sourceItems.map((item) => item.status === "failed"
      ? { ...item, status: "idle", error: null }
      : item));
    setBatchRunning(true);
    batchLastAnalysis.current = null;
    batchHadFailure.current = false;
    onCrewUpdate?.("running", null);
    onBatchActivity?.(true);
    // A previous single-crop review is not a result for this batch attempt.
    setAnalysisResult(null);
    setAnalysisForm(null);
    setAnalysisError(null);
    setAnalysisJobState(null);
    setSelectedDetectionIndex(null);
    setBatchSelectedIndex(null);
    await runBoundedBatch(queue, (item) => runBatchItem(item, revision), 2);
    if (batchRevision.current === revision) {
      const last = batchLastAnalysis.current as CardAnalysisResult | null;
      onCrewUpdate?.(
        last ? (batchHadFailure.current ? "review_required" : last.identification_status === "review_required" ? "review_required" : "completed") : "failed",
        last,
      );
      setBatchRunning(false);
      batchController.current = null;
      onBatchActivity?.(false);
    }
  }

  function updateAnalysisForm<Field extends keyof BulkCropForm>(
    field: Field,
    value: BulkCropForm[Field],
  ) {
    setAnalysisForm((current) => current ? { ...current, [field]: value } : current);
    if (selectedDetectionIndex !== null) {
      setBatchItems((current) => current.map((item) => item.index === selectedDetectionIndex
        ? {
            ...item,
            form: {
              detected_game: item.form?.detected_game ?? item.analysis?.detected_game ?? "",
              card_name: item.form?.card_name ?? item.analysis?.card_name ?? "",
              set: item.form?.set ?? item.analysis?.set ?? "",
              card_number: item.form?.card_number ?? item.analysis?.card_number ?? "",
              rarity: item.form?.rarity ?? item.analysis?.rarity ?? "",
              condition_guess: item.form?.condition_guess ?? item.analysis?.condition_guess ?? "",
              [field]: value,
            } as BulkCropForm,
            identificationEdited: item.identificationEdited || field === "detected_game" || field === "card_number",
          }
        : item));
    }
    setFormEdited(true);
    if (field === "detected_game" || field === "card_number") {
      setIdentificationEdited(true);
    }
    setSaveError(null);
  }

  async function saveSelectedCrop() {
    if (!analysisResult || !analysisForm) return;
    const reviewedResult: CardAnalysisResult = {
      ...analysisResult,
      ...analysisForm,
      suggested_price: "Unknown",
      identification_status: "unverified",
      validation_warnings: [],
      ebay_title: formEdited ? "" : analysisResult.ebay_title,
      ebay_description: formEdited ? "" : analysisResult.ebay_description,
    };
    const request = cropSession.current.beginSave(reviewedResult);
    if (!request) return;
    setSaving(true);
    setSaveError(null);
    try {
      const card = await createCard(
        request.result,
        request.cropFile,
        selectedDetectionIndex === null || !uploadId.current
          ? undefined
          : bulkSaveKey(uploadId.current, selectedDetectionIndex),
      );
      if (!cropSession.current.completeSave(request)) return;
      setSaving(false);
      setSaved(true);
      onCardSaved?.(card);
      if (selectedDetectionIndex !== null) {
        setBatchItems((current) => current.map((item) => item.index === selectedDetectionIndex
          ? { ...item, saveStatus: "saved", savedCardId: card.id, saveError: null }
          : item));
      }
    } catch (error) {
      if (!cropSession.current.failSave(request)) return;
      setSaving(false);
      reportUnexpectedError("Selected crop save error:", error);
      setSaveError(errorMessage(error, "Unable to save the selected crop."));
    }
  }

  async function saveAllCards(onlyFailed = false) {
    if (!selectedFile || batchSaving || batchRunning) return;
    const revision = batchRevision.current;
    const parent = selectedFile;
    const saveUploadId = uploadId.current;
    if (!saveUploadId) return;
    const eligible = batchItems.filter((item) =>
      isBulkSaveEligible(item) && (!onlyFailed || item.saveStatus === "failed"),
    );
    if (!eligible.length) return;
    if (typeof window !== "undefined" && !window.confirm(
      `Save ${eligible.length} analyzed card${eligible.length === 1 ? "" : "s"} to inventory? AI identification is unverified and will be saved as a draft.`,
    )) return;
    setBatchSaving(true);
    const eligibleIndexes = new Set(eligible.map((item) => item.index));
    setBatchItems((current) => current.map((item) => {
      if (eligibleIndexes.has(item.index)) {
        return { ...item, saveStatus: "saving", saveError: null };
      }
      if (item.analysis && item.saveStatus !== "saved") {
        return { ...item, saveStatus: "skipped" };
      }
      return item;
    }));
    await runBoundedBatch(eligible, async (item) => {
      if (batchRevision.current !== revision || selectedFileRef.current !== parent) return;
      if (!item.form || !item.analysis || item.saveStatus === "saved") return;
      const reviewed: CardAnalysisResult = {
        ...item.analysis,
        ...item.form,
        suggested_price: "Unknown",
        identification_status: "unverified",
        validation_warnings: [],
        ebay_title: "",
        ebay_description: "",
      };
      try {
        const card = await createCard(
          reviewed,
          cropFileFromDataUri(item.cropImage, item.index),
          bulkSaveKey(saveUploadId, item.index),
        );
        if (batchRevision.current !== revision || selectedFileRef.current !== parent) return;
        setBatchItems((current) => current.map((entry) => entry.index === item.index
          ? { ...entry, saveStatus: "saved", savedCardId: card.id, saveError: null }
          : entry));
        if (selectedDetectionIndex === item.index) setSaved(true);
        onCardSaved?.(card);
      } catch (error) {
        if (batchRevision.current !== revision || selectedFileRef.current !== parent) return;
        setBatchItems((current) => current.map((entry) => entry.index === item.index
          ? { ...entry, saveStatus: "failed", saveError: errorMessage(error, "Unable to save this crop.") }
          : entry));
      }
    }, 2);
    if (batchRevision.current === revision && selectedFileRef.current === parent) {
      setBatchSaving(false);
    }
  }

  return (
    <section
      id="bulk-scan"
      className="mt-8 rounded-2xl border border-zinc-800 bg-zinc-950/50 p-5"
    >
      <div>
        <h2 className="text-2xl font-bold">Bulk Scan Beta</h2>
        <p className="mt-1 text-sm text-zinc-400">
          Detection is local and deterministic. Choose a crop to analyze it alone,
          or use Analyze All Cards to process the batch.
        </p>
      </div>

      <div className="mt-4 rounded-xl border border-zinc-800 bg-zinc-900/70 p-4">
        {selectedImage ? (
          // Local object URLs are generated from the selected file before upload.
          // eslint-disable-next-line @next/next/no-img-element
          <img
            src={selectedImage}
            alt="Selected card source for bulk scan"
            className="mx-auto max-h-80 rounded-xl border border-zinc-700"
          />
        ) : selectedFile ? (
          <>
            <p className="text-lg font-medium">Selected: {selectedFile.name}</p>
            <p className="mt-2 text-sm text-zinc-500">
              A normalized JPEG will be sent for deterministic detection.
            </p>
          </>
        ) : (
          <div className="rounded-lg border border-dashed border-zinc-700 bg-zinc-950/60 p-5 text-center">
            <p className="text-lg font-medium">Upload an image above to use Bulk Scan.</p>
            <p className="mt-2 text-sm text-zinc-500">
              The same uploaded image powers single-card analysis and bulk
              detection.
            </p>
          </div>
        )}
      </div>

      <div className="mt-4 flex flex-wrap gap-3">
        <button
          type="button"
          onClick={() => void detectCards()}
          disabled={!selectedFile || !identityReady || detecting || analyzing || saving}
          className="rounded-xl bg-green-500 px-5 py-3 font-semibold text-black transition hover:bg-green-400 disabled:bg-zinc-600 disabled:text-zinc-300"
        >
          {detecting ? "Detecting…" : "Detect Cards"}
        </button>
        <button
          type="button"
          onClick={clearResults}
          disabled={detecting || analyzing || saving || (!result && !analysisResult)}
          className="rounded-xl border border-zinc-700 px-5 py-3 font-semibold text-zinc-200 transition hover:border-zinc-500 hover:text-white disabled:opacity-60"
        >
          Clear Results
        </button>
      </div>

      <label className="mt-4 flex w-fit items-center gap-2 rounded-lg border border-zinc-800 bg-zinc-950/70 px-3 py-2 text-sm text-zinc-300">
        <input
          type="checkbox"
          checked={showDetectorDebug}
          onChange={(event) => setShowDetectorDebug(event.target.checked)}
          disabled={detecting || analyzing}
          className="h-4 w-4 rounded border-zinc-600 bg-zinc-900 text-green-500"
        />
        Show detector debug
      </label>

      {detectionError && (
        <p role="alert" className="mt-3 text-sm text-red-400">
          {detectionError}
        </p>
      )}

      {hasStaleResult && (
        <p className="mt-3 text-sm text-amber-300">
          The uploaded image changed. Run Detect Cards again for the current
          image.
        </p>
      )}

      {result && !hasStaleResult && (
        <div className="mt-5 rounded-xl border border-zinc-800 bg-zinc-900 p-4">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <h3 className="text-lg font-semibold">Detection Result</h3>
              <p className="text-sm text-zinc-400">
                {result.count} candidate{result.count === 1 ? "" : "s"} detected
                in {result.image_width} × {result.image_height}
              </p>
              <p className="mt-1 text-xs text-zinc-500">
                Crop previews are compressed to a maximum 768 px edge and are
                not intended as final listing images.
              </p>
            </div>
          </div>

          {/* Debug preview is generated in-memory by the backend. */}
          {/* eslint-disable-next-line @next/next/no-img-element */}
          <img
            src={result.debug_image}
            alt="Detected card candidates with bounding boxes"
            className="mt-4 max-h-[42rem] w-full rounded-lg border border-zinc-700 object-contain"
          />

          {showDetectorDebug && result.debug && (
            <div className="mt-5 rounded-xl border border-amber-800/70 bg-amber-950/10 p-4">
              <div>
                <h4 className="text-base font-semibold text-amber-200">
                  Developer diagnostics
                </h4>
                <p className="mt-1 text-xs text-amber-100/70">
                  Temporary detector debug output for comparing processing stages
                  and rejection reasons. Hidden by default.
                </p>
              </div>

              <div className="mt-4 grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
                <div className="rounded-lg border border-zinc-800 bg-zinc-950 p-3">
                  <p className="text-xs uppercase tracking-wide text-zinc-500">
                    contours found
                  </p>
                  <p className="mt-1 text-xl font-semibold text-zinc-100">
                    {result.debug.counts.contours_found}
                  </p>
                </div>
                <div className="rounded-lg border border-zinc-800 bg-zinc-950 p-3">
                  <p className="text-xs uppercase tracking-wide text-zinc-500">
                    plausible candidates
                  </p>
                  <p className="mt-1 text-xl font-semibold text-zinc-100">
                    {result.debug.counts.plausible_candidates}
                  </p>
                </div>
                <div className="rounded-lg border border-zinc-800 bg-zinc-950 p-3">
                  <p className="text-xs uppercase tracking-wide text-zinc-500">
                    accepted candidates
                  </p>
                  <p className="mt-1 text-xl font-semibold text-zinc-100">
                    {result.debug.counts.accepted_candidates}
                  </p>
                </div>
                <div className="rounded-lg border border-zinc-800 bg-zinc-950 p-3">
                  <p className="text-xs uppercase tracking-wide text-zinc-500">
                    suppressed candidates
                  </p>
                  <p className="mt-1 text-xl font-semibold text-zinc-100">
                    {result.debug.counts.suppressed_candidates}
                  </p>
                </div>
              </div>

              <div className="mt-4 grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
                {DEBUG_STAGE_LABELS.map((stage) => (
                  <figure
                    key={stage.key}
                    className="rounded-lg border border-zinc-800 bg-zinc-950 p-3"
                  >
                    <figcaption className="mb-2 text-sm font-medium text-zinc-200">
                      {stage.label}
                    </figcaption>
                    {/* Detector debug images are backend-generated JPEG data URIs. */}
                    {/* eslint-disable-next-line @next/next/no-img-element */}
                    <img
                      src={result.debug?.stages[stage.key]}
                      alt={`Detector debug stage: ${stage.label}`}
                      className="max-h-80 w-full rounded border border-zinc-800 object-contain"
                    />
                  </figure>
                ))}
              </div>

              <div className="mt-4 overflow-x-auto rounded-lg border border-zinc-800">
                <table className="w-full text-left text-xs">
                  <thead className="bg-zinc-950 uppercase tracking-wide text-zinc-400">
                    <tr>
                      <th className="px-3 py-2">id</th>
                      <th className="px-3 py-2">pass</th>
                      <th className="px-3 py-2">status</th>
                      <th className="px-3 py-2">reason</th>
                      <th className="px-3 py-2">area</th>
                      <th className="px-3 py-2">aspect</th>
                      <th className="px-3 py-2">rect</th>
                      <th className="px-3 py-2">confidence</th>
                      <th className="px-3 py-2">x</th>
                      <th className="px-3 py-2">y</th>
                      <th className="px-3 py-2">width</th>
                      <th className="px-3 py-2">height</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-zinc-800">
                    {result.debug.diagnostics.length > 0 ? (
                      result.debug.diagnostics.map((diagnostic, index) => (
                        <tr key={`${diagnostic.candidate_id}-${diagnostic.reason}-${index}`}>
                          <td className="px-3 py-2 text-zinc-200">
                            {diagnostic.candidate_id}
                          </td>
                          <td className="px-3 py-2 text-zinc-300">
                            {diagnostic.source}
                          </td>
                          <td className="px-3 py-2 text-zinc-300">
                            {diagnostic.status}
                          </td>
                          <td className="px-3 py-2 text-zinc-200">
                            {diagnostic.reason}
                          </td>
                          <td className="px-3 py-2 text-zinc-300">
                            {diagnostic.area?.toFixed(0) ?? "—"}
                          </td>
                          <td className="px-3 py-2 text-zinc-300">
                            {diagnostic.aspect_ratio?.toFixed(2) ?? "—"}
                          </td>
                          <td className="px-3 py-2 text-zinc-300">
                            {diagnostic.rectangularity?.toFixed(2) ?? "—"}
                          </td>
                          <td className="px-3 py-2 text-zinc-300">
                            {diagnostic.confidence?.toFixed(2) ?? "—"}
                          </td>
                          <td className="px-3 py-2 text-zinc-300">
                            {diagnostic.x ?? "—"}
                          </td>
                          <td className="px-3 py-2 text-zinc-300">
                            {diagnostic.y ?? "—"}
                          </td>
                          <td className="px-3 py-2 text-zinc-300">
                            {diagnostic.width ?? "—"}
                          </td>
                          <td className="px-3 py-2 text-zinc-300">
                            {diagnostic.height ?? "—"}
                          </td>
                        </tr>
                      ))
                    ) : (
                      <tr>
                        <td
                          colSpan={12}
                          className="px-3 py-4 text-center text-zinc-500"
                        >
                          No rejection diagnostics returned.
                        </td>
                      </tr>
                    )}
                  </tbody>
                </table>
              </div>
            </div>
          )}

          {result.detections.length > 0 ? (
            <>
              <div className="mt-4 grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
                {result.detections.map((detection) => {
                  const selected = selectedDetectionIndex === detection.index;
                  return (
                    <button
                      key={detection.index}
                      type="button"
                      onClick={() => selectDetection(detection.index, detection.crop_image)}
                      disabled={saving}
                      aria-pressed={selected}
                      className={`rounded-xl border p-3 text-left transition focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-green-400 ${
                        selected
                          ? "border-green-400 bg-green-950/30"
                          : "border-zinc-700 bg-zinc-950 hover:border-zinc-500"
                      }`}
                    >
                      {/* Crop previews are compressed in-memory JPEG data URIs. */}
                      {/* eslint-disable-next-line @next/next/no-img-element */}
                      <img
                        src={detection.crop_image}
                        alt={`Detected card crop ${detection.index}`}
                        className="h-56 w-full rounded-lg border border-zinc-800 object-contain"
                      />
                      <div className="mt-3 flex items-center justify-between gap-2">
                        <p className="font-medium text-zinc-100">
                          Crop {detection.index}
                        </p>
                        {selected && (
                          <span className="rounded-full bg-green-500 px-2 py-0.5 text-xs font-semibold text-black">
                            Selected
                          </span>
                        )}
                      </div>
                      <p className="mt-1 text-xs text-zinc-400">
                        Confidence {detection.confidence.toFixed(2)}
                      </p>
                      <p className="mt-1 text-xs text-zinc-500">
                        x {detection.x}, y {detection.y}, {detection.width} ×{" "}
                        {detection.height}
                      </p>
                    </button>
                  );
                })}
              </div>

              <div className="mt-4 overflow-x-auto rounded-lg border border-zinc-800">
                <table className="w-full text-left text-sm">
                  <thead className="bg-zinc-950 text-xs uppercase tracking-wide text-zinc-400">
                    <tr>
                      <th className="px-3 py-2">#</th>
                      <th className="px-3 py-2">x</th>
                      <th className="px-3 py-2">y</th>
                      <th className="px-3 py-2">width</th>
                      <th className="px-3 py-2">height</th>
                      <th className="px-3 py-2">heuristic confidence</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-zinc-800">
                    {result.detections.map((detection) => (
                      <tr key={detection.index}>
                        <td className="px-3 py-2 text-zinc-200">
                          {detection.index}
                        </td>
                        <td className="px-3 py-2 text-zinc-300">{detection.x}</td>
                        <td className="px-3 py-2 text-zinc-300">{detection.y}</td>
                        <td className="px-3 py-2 text-zinc-300">
                          {detection.width}
                        </td>
                        <td className="px-3 py-2 text-zinc-300">
                          {detection.height}
                        </td>
                        <td className="px-3 py-2 text-zinc-300">
                          {detection.confidence.toFixed(2)}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>

              <div className="mt-4 grid gap-3 sm:grid-cols-2">
                <button
                  type="button"
                  onClick={() => void analyzeSelectedCard()}
                  disabled={selectedDetectionIndex === null || analyzing || detecting || saving || batchRunning || batchSaving}
                  className="w-full rounded-xl bg-green-500 py-3 font-semibold text-black transition hover:bg-green-400 disabled:bg-zinc-600 disabled:text-zinc-300"
                >
                  {analyzing ? "Analyzing selected card…" : "Analyze Selected Card"}
                </button>
                <button
                  type="button"
                  onClick={() => void analyzeAllCards()}
                  disabled={analyzing || detecting || saving || batchRunning || batchSaving || hasStaleResult}
                  className="w-full rounded-xl border border-emerald-500/70 bg-emerald-950/30 py-3 font-semibold text-emerald-200 transition hover:bg-emerald-900/40 disabled:border-zinc-700 disabled:text-zinc-500"
                >
                  {batchRunning
                    ? `Analyzing ${batchProgress(batchItems).completed}/${batchItems.length} cards…`
                    : `Analyze All Cards (${result.detections.length})`}
                </button>
              </div>

              {batchItems.length > 0 && (
                <div className="mt-4 rounded-xl border border-zinc-800 bg-zinc-950/60 p-4">
                  {(() => {
                    const progress = batchProgress(batchItems);
                    return (
                      <>
                        <div className="flex flex-wrap items-center justify-between gap-2">
                          <h4 className="font-semibold text-zinc-100">Batch analysis</h4>
                          <p className="text-sm text-zinc-400">
                            {progress.completed}/{progress.total} completed · {progress.processing} processing
                            {progress.failed ? ` · ${progress.failed} failed` : ""}
                            {progress.stalled ? ` · ${progress.stalled} stalled` : ""}
                            {progress.needsReview ? ` · ${progress.needsReview} needs review` : ""}
                          </p>
                        </div>
                        <div className="mt-3 grid min-w-0 grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-3">
                          {batchItems.map((item) => {
                            const selected = batchSelectedIndex === item.index;
                            const label = item.analysis?.card_name || `Crop ${item.index}`;
                            return (
                              <button
                                key={item.index}
                                type="button"
                                onClick={() => {
                                  setBatchSelectedIndex(item.index);
                                  selectDetection(item.index, item.cropImage);
                                }}
                                className={`flex min-w-0 items-center gap-3 rounded-lg border p-2 text-left ${selected ? "border-emerald-400 bg-emerald-950/30" : "border-zinc-800 bg-zinc-900"}`}
                              >
                                {/* Local data URI previews do not use Next image optimization. */}
                                {/* eslint-disable-next-line @next/next/no-img-element */}
                                <img src={item.cropImage} alt={`Crop ${item.index}`} className="h-16 w-12 rounded object-cover" />
                                <span className="min-w-0 flex-1">
                                  <span className="block truncate text-sm font-medium text-zinc-100">{label}</span>
                                  <span className="block text-xs text-zinc-400">
                                    {item.analysis?.set || item.analysis?.card_number || item.status}
                                  </span>
                                  {item.error && <span className="block truncate text-xs text-red-300">{item.error}</span>}
                                  {item.saveError && <span className="block truncate text-xs text-red-300">{item.saveError}</span>}
                                </span>
                                {item.saveStatus === "saved" ? (
                                  <span className="text-xs text-emerald-300">Saved</span>
                                ) : item.saveStatus === "saving" ? (
                                  <span className="text-xs text-amber-200">Saving…</span>
                                ) : item.saveStatus === "failed" ? (
                                  <span className="text-xs text-red-300">Save failed</span>
                                ) : item.saveStatus === "skipped" ? (
                                  <span className="text-xs text-amber-200">Skipped</span>
                                ) : item.status === "failed" ? (
                                  <span className="text-xs text-red-300">Retry</span>
                                ) : item.status === "stalled" ? (
                                  <span className="text-xs text-amber-200">Resume</span>
                                ) : (
                                  <span className="text-xs text-zinc-500">{bulkStatusLabel(item.status)}</span>
                                )}
                              </button>
                            );
                          })}
                        </div>
                        {(() => {
                          const saveEligible = batchItems.filter(isBulkSaveEligible).length;
                          const savedCount = batchItems.filter((item) => item.saveStatus === "saved").length;
                          const savingCount = batchItems.filter((item) => item.saveStatus === "saving").length;
                          const failedSaveCount = batchItems.filter((item) => item.saveStatus === "failed").length;
                          const skippedCount = batchItems.filter((item) =>
                            item.analysis !== null && item.saveStatus !== "saved" && !isBulkSaveEligible(item),
                          ).length;
                          return (
                            <div className="mt-4 border-t border-zinc-800 pt-4">
                              <div className="flex flex-wrap items-center justify-between gap-2">
                                <p className="text-sm text-zinc-400">
                                  {savedCount} saved · {savingCount} saving · {failedSaveCount} failed · {skippedCount} skipped
                                </p>
                                <button
                                  type="button"
                                  onClick={() => void saveAllCards()}
                                  disabled={batchSaving || batchRunning || saveEligible === 0}
                                  className="rounded-lg bg-emerald-500 px-3 py-2 text-sm font-semibold text-black transition hover:bg-emerald-400 disabled:bg-zinc-700 disabled:text-zinc-400"
                                >
                                  {batchSaving ? "Saving cards…" : `Save All Cards (${saveEligible})`}
                                </button>
                              </div>
                              {failedSaveCount > 0 && (
                                <button
                                  type="button"
                                  onClick={() => void saveAllCards(true)}
                                  disabled={batchSaving || batchRunning}
                                  className="mt-2 rounded-lg border border-red-400/50 px-3 py-2 text-sm font-semibold text-red-200 disabled:opacity-50"
                                >
                                  Retry Failed Saves ({failedSaveCount})
                                </button>
                              )}
                            </div>
                          );
                        })()}
                        {batchItems.some((item) => item.status === "failed") && (
                          <button
                            type="button"
                            onClick={() => void analyzeAllCards()}
                            disabled={batchRunning || analyzing || saving || batchSaving}
                            className="mt-3 rounded-lg border border-red-400/50 px-3 py-2 text-sm font-semibold text-red-200 disabled:opacity-50"
                          >
                            Retry Failed Cards ({progress.failed})
                          </button>
                        )}
                      </>
                    );
                  })()}
                </div>
              )}
            </>
          ) : (
            <p className="mt-4 text-sm text-zinc-500">
              No rectangular card candidates were found.
            </p>
          )}

          {analysisError && (
            <p role="alert" className="mt-3 text-sm text-red-400">
              {analysisError}
            </p>
          )}
          {analysisJobState && !analysisError && analysisJobState !== "completed" && analysisJobState !== "review_required" && (
            <p role="status" className="mt-3 text-sm text-zinc-300">
              {analysisJobState === "queued" ? "Analysis queued…" : "Analysis running…"}
            </p>
          )}
          {analysisJobState === "failed" && analysisError && (
            <p role="status" className="mt-1 text-sm text-red-400">Analysis failed.</p>
          )}

          {analysisResult && analysisForm && (
            <BulkCropReview
              result={analysisResult}
              form={analysisForm}
              identificationEdited={identificationEdited}
              saving={saving}
              saved={saved}
              saveError={saveError}
              onUpdate={updateAnalysisForm}
              onSave={() => void saveSelectedCrop()}
            />
          )}
        </div>
      )}
    </section>
  );
}
