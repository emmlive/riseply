"use client";

import { useEffect, useState } from "react";
import { ScreenshotInfo, screenshotUrl } from "@/lib/api";

// A real screenshot the coach chose from the Screenshot Library, shown right
// after the sentence that introduces it. Click (or press Enter) to enlarge so
// small interface text is readable; Esc closes.
export default function CoachScreenshot({ shot }: { shot: ScreenshotInfo }) {
  const [src, setSrc] = useState("");
  const [failed, setFailed] = useState(false);
  const [big, setBig] = useState(false);

  useEffect(() => {
    let live = true;
    screenshotUrl(shot.id).then((u) => live && setSrc(u)).catch(() => live && setFailed(true));
    return () => { live = false; };
  }, [shot.id]);

  useEffect(() => {
    if (!big) return;
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") setBig(false); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [big]);

  if (failed) return null;                      // a missing image never breaks the lesson text around it
  return (
    <figure className="cc-shot" aria-label={shot.title}>
      <button type="button" className="cc-shot-btn" onClick={() => setBig(true)} aria-label={`Enlarge screenshot: ${shot.title}`}>
        {src
          ? <img src={src} alt={shot.alt_text || shot.title} width={shot.width || undefined} height={shot.height || undefined} loading="lazy" />
          : <span className="cc-shot-wait" style={{ aspectRatio: shot.width && shot.height ? `${shot.width} / ${shot.height}` : "16 / 10" }}>Loading screenshot…</span>}
      </button>
      <figcaption>
        <strong>{shot.title}</strong>
        {shot.application && <span className="cc-shot-app">{shot.application}</span>}
        <span className="cc-shot-real">Real screenshot</span>
      </figcaption>
      {big && src && (
        <div className="cc-shot-modal" role="dialog" aria-modal="true" aria-label={shot.title} onClick={() => setBig(false)}>
          <img src={src} alt={shot.alt_text || shot.title} />
          <button type="button" className="btn btn-sm" onClick={() => setBig(false)}>Close</button>
        </div>
      )}
    </figure>
  );
}
