"use client";

import { useEffect, useRef, useState } from "react";

const LAYOUTS = {
  "2x2": [2, 2],
  "2x3": [2, 3],
  "3x3": [3, 3],
  "2x5": [2, 5],
} as const;
type Layout = keyof typeof LAYOUTS;

export function SmartCapture({ onCapture }: { onCapture: (file: File) => void }) {
  const videoRef = useRef<HTMLVideoElement>(null);
  const streamRef = useRef<MediaStream | null>(null);
  const [open, setOpen] = useState(false);
  const [layout, setLayout] = useState<Layout>("3x3");
  const [orientation, setOrientation] = useState<"portrait" | "landscape">("portrait");
  const [error, setError] = useState<string | null>(null);
  const [ready, setReady] = useState(false);

  useEffect(() => {
    if (!open) return;
    if (!navigator.mediaDevices?.getUserMedia) {
      queueMicrotask(() => setError("Camera access is unavailable. Use normal photo upload instead."));
      return;
    }
    let cancelled = false;
    navigator.mediaDevices.getUserMedia({ video: { facingMode: { ideal: "environment" } }, audio: false })
      .then((stream) => {
        if (cancelled) { stream.getTracks().forEach((track) => track.stop()); return; }
        streamRef.current = stream;
        if (videoRef.current) {
          videoRef.current.srcObject = stream;
          void videoRef.current.play().then(() => setReady(true)).catch(() => setError("Camera preview could not start."));
        }
      })
      .catch(() => setError("Camera access is unavailable. Use normal photo upload instead."));
    return () => {
      cancelled = true;
      streamRef.current?.getTracks().forEach((track) => track.stop());
      streamRef.current = null;
      setReady(false);
    };
  }, [open]);

  function capture() {
    const video = videoRef.current;
    if (!video || !video.videoWidth || !video.videoHeight) return;
    const canvas = document.createElement("canvas");
    const sourceRatio = video.videoWidth / video.videoHeight;
    const frameRatio = video.clientWidth / video.clientHeight;
    const sourceWidth = sourceRatio > frameRatio ? Math.round(video.videoHeight * frameRatio) : video.videoWidth;
    const sourceHeight = sourceRatio > frameRatio ? video.videoHeight : Math.round(video.videoWidth / frameRatio);
    canvas.width = sourceWidth;
    canvas.height = sourceHeight;
    const context = canvas.getContext("2d");
    if (!context) { setError("Camera capture is unavailable."); return; }
    // Only video pixels are drawn. The guide exists solely in the DOM overlay.
    context.drawImage(video, (video.videoWidth - sourceWidth) / 2, (video.videoHeight - sourceHeight) / 2, sourceWidth, sourceHeight, 0, 0, sourceWidth, sourceHeight);
    canvas.toBlob((blob) => {
      if (!blob) { setError("Camera capture failed. Try again."); return; }
      onCapture(new File([blob], `bulk-capture-${Date.now()}.jpg`, { type: "image/jpeg" }));
      setOpen(false);
    }, "image/jpeg", 0.92);
  }

  const [columns, rows] = LAYOUTS[layout];
  return (
    <div className="mt-4 rounded-xl border border-zinc-700 p-4">
      <button type="button" onClick={() => { setError(null); setOpen((value) => !value); }} className="rounded-lg border border-green-500 px-4 py-2 font-semibold text-green-300">
        {open ? "Close camera" : "Smart Capture"}
      </button>
      {open && <>
        <div className="mt-3 flex flex-wrap gap-3 text-sm">
          <label>Grid <select aria-label="Capture grid" value={layout} onChange={(event) => setLayout(event.target.value as Layout)} className="ml-2 rounded bg-zinc-800 p-2">
            {Object.keys(LAYOUTS).map((value) => <option key={value}>{value}</option>)}
          </select></label>
          <label>Orientation <select aria-label="Capture orientation" value={orientation} onChange={(event) => setOrientation(event.target.value as "portrait" | "landscape")} className="ml-2 rounded bg-zinc-800 p-2">
            <option value="portrait">Portrait</option><option value="landscape">Landscape</option>
          </select></label>
        </div>
        <div className={`relative mx-auto mt-3 max-w-full overflow-hidden rounded-lg bg-black ${orientation === "portrait" ? "aspect-[3/4] max-w-md" : "aspect-[4/3] max-w-2xl"}`}>
          <video ref={videoRef} autoPlay playsInline muted aria-label="Live camera preview" className="h-full w-full object-cover" />
          <div aria-hidden="true" data-testid="capture-grid" className="pointer-events-none absolute inset-[6%] grid gap-[2%]" style={{ gridTemplateColumns: `repeat(${columns}, minmax(0, 1fr))`, gridTemplateRows: `repeat(${rows}, minmax(0, 1fr))` }}>
            {Array.from({ length: columns * rows }, (_, index) => <div data-testid="capture-slot" key={index} className="mx-auto h-full max-w-full aspect-[63/88] rounded-[5%] border-2 border-dashed border-green-300/80 shadow-[0_0_3px_black]" />)}
          </div>
        </div>
        <p className="mt-2 text-sm text-zinc-400">Place cards inside the guides; slots may stay empty. Review the photo before running Bulk Scan.</p>
        <button type="button" onClick={capture} disabled={!ready} className="mt-3 rounded-lg bg-green-500 px-5 py-2 font-semibold text-black disabled:opacity-50">Capture photo</button>
      </>}
      {error && <p role="alert" className="mt-2 text-sm text-red-400">{error}</p>}
    </div>
  );
}
