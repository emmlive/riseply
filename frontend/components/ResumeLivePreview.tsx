"use client";

import { useEffect, useRef, useState } from "react";
import { fetchPostBlob } from "@/lib/api";

// The resume as the PDF Riseply makes from the text on screen, edits included: the same file
// "Download PDF" gives and the extension attaches when no original file is kept. It rebuilds a
// moment after the text stops changing. Nothing is saved and no AI is used.
export default function ResumeLivePreview({ text, name }: { text: string; name: string }) {
  const [url, setUrl] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const latest = useRef(0);

  useEffect(() => {
    if (!text.trim()) { setUrl(""); setError(""); return; }
    const mine = ++latest.current;
    const t = setTimeout(async () => {
      setBusy(true); setError("");
      try {
        const blob = await fetchPostBlob("/resumes/download", { text, format: "pdf", name });
        if (mine !== latest.current) return;           // a newer edit is already on its way
        setUrl((old) => { if (old) URL.revokeObjectURL(old); return URL.createObjectURL(blob); });
      } catch (e) {
        if (mine === latest.current) setError(e instanceof Error ? e.message : "Couldn't make the preview.");
      } finally {
        if (mine === latest.current) setBusy(false);
      }
    }, 600);
    return () => clearTimeout(t);
  }, [text, name]);

  useEffect(() => () => { setUrl((old) => { if (old) URL.revokeObjectURL(old); return ""; }); }, []);

  if (!text.trim()) return <p className="muted">Add your resume text to see a preview.</p>;
  return (
    <div>
      <p className="hint" style={{ margin: "0 0 6px" }} aria-live="polite">
        {busy ? "Updating the preview…" : "This is the PDF Riseply makes from the text on the Edit tab, including edits you haven't saved."}
        {url && <> <a href={url} target="_blank" rel="noreferrer">Open it in a new tab</a>.</>}
      </p>
      {error && <p role="alert" className="error-text">{error}</p>}
      {url && (
        <iframe title="Resume preview" src={`${url}#toolbar=0&navpanes=0&view=FitH`}
                style={{ width: "100%", height: "min(80vh, 900px)", border: "1px solid var(--border, #E2E5EA)", borderRadius: 10, background: "#fff", opacity: busy ? 0.6 : 1 }} />
      )}
    </div>
  );
}
