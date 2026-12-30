"use client";

import { useState } from "react";
import { api } from "@/lib/api";
import { Requirements, Reqs } from "./ResumeRewrite";

interface Check { label: string; ok: boolean; detail: string; lines?: string[] }
interface Result {
  score: number; label: string; next: string; pages: number;
  parts: { name: string; score: number | null; weight: number }[];
  format: Check[]; wording: Check[];
  keywords: null | (Reqs & { found: number; total: number; missing: string[]; skills_only: string[]; missing_must: string[] });
}

const TONE: Record<string, string> = { Strong: "#1F7A6C", Fair: "#9A6B00", "Needs work": "#B3261E" };

function Rows({ rows }: { rows: Check[] }) {
  return (
    <ul style={{ listStyle: "none", padding: 0, margin: "4px 0 10px" }}>
      {rows.map((c, i) => (
        <li key={i} style={{ padding: "4px 0" }}>
          <span aria-hidden="true" style={{ color: c.ok ? "#1F7A6C" : "#9A6B00", fontWeight: 700, marginRight: 6 }}>{c.ok ? "✓" : "!"}</span>
          <strong>{c.label}.</strong> <span className="muted">{c.detail}</span>
          {!c.ok && (c.lines || []).map((l, j) => <div key={j} className="hint" style={{ margin: "2px 0 0 22px" }}>“{l}”</div>)}
        </li>
      ))}
    </ul>
  );
}

// Is this resume ready for an applicant tracking system and a recruiter's first scan?
// The check is free. The fixes change layout only (free) or reword without adding facts (one rewrite).
export default function AtsCheck({ text, onChange }: { text: string; onChange: (text: string, note: string) => void }) {
  const [posting, setPosting] = useState("");
  const [res, setRes] = useState<Result | null>(null);
  const [checkedText, setCheckedText] = useState("");
  const [busy, setBusy] = useState<"" | "check" | "fix" | "ai">("");
  const [before, setBefore] = useState<string | null>(null);
  const [error, setError] = useState("");
  const [msg, setMsg] = useState("");

  const ready = text.trim().length >= 80;

  async function check(t = text) {
    setError("");
    const r = await api<Result>("/resumes/ats-check", { method: "POST", body: JSON.stringify({ resume_text: t, posting: posting.trim() }) });
    setRes(r); setCheckedText(t);
  }

  async function run(kind: "check" | "fix" | "ai") {
    if (busy || !ready) return;
    setBusy(kind); setError(""); setMsg("");
    try {
      if (kind === "check") {
        await check();
      } else if (kind === "fix") {
        const out = await api<{ text: string; changes: string[] }>("/resumes/ats-fix", { method: "POST", body: JSON.stringify({ resume_text: text }) });
        if (!out.changes.length) { setMsg("Nothing to fix in the layout. The words themselves are what's left to improve."); }
        else {
          setBefore(text); onChange(out.text, "Fixed the layout. " + out.changes.join(" ") + " Check it, then press Save resume.");
          setMsg(out.changes.join(" "));
          await check(out.text);
        }
      } else {
        const out = await api<{ resume_text: string }>("/resumes/rewrite", {
          method: "POST", body: JSON.stringify({ ats: true, resume_text: text, posting: posting.trim(), keep: "all" }),
        });
        setBefore(text); onChange(out.resume_text, "Made it ATS-ready. Read every line, then press Save resume. Undo is in the ATS check above.");
        setMsg("Rewritten to the screening standard.");
        await check(out.resume_text);
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : "Couldn't do that. Try again.");
    } finally {
      setBusy("");
    }
  }

  async function undo() {
    if (before === null) return;
    const t = before; setBefore(null); setMsg("Put back what you had.");
    onChange(t, "Put back what you had.");
    try { await check(t); } catch { /* the old result stays */ }
  }

  const kw = res?.keywords;
  const stale = res && checkedText !== text;

  return (
    <section className="field" style={{ marginBottom: 12 }} aria-label="ATS check">
      <h3 style={{ margin: "0 0 4px", fontSize: "1rem" }}>ATS check</h3>
      <p className="hint" style={{ margin: "0 0 8px" }}>
        Most employers run your resume through an applicant tracking system first. It reads your sections, dates and key words, then filters and
        ranks. A recruiter then scans what is left for results. This checks all of that on the text below, for free, and never adds a fact you didn&rsquo;t give.
      </p>
      <details>
        <summary style={{ cursor: "pointer" }}>Check it against a job posting (optional)</summary>
        <textarea rows={5} maxLength={12000} value={posting} onChange={(e) => setPosting(e.target.value)} aria-label="Job posting"
                  placeholder="Paste the job description to check its key words, must-haves and requirements." style={{ marginTop: 6 }} />
      </details>
      <div style={{ display: "flex", gap: 8, flexWrap: "wrap", margin: "8px 0" }}>
        <button className="btn btn-primary btn-sm" onClick={() => run("check")} disabled={!!busy || !ready}>{busy === "check" ? "Checking…" : "Check ATS readiness (free)"}</button>
        {res && <button className="btn btn-ghost btn-sm" onClick={() => run("fix")} disabled={!!busy}>{busy === "fix" ? "Fixing…" : "Fix the layout (free)"}</button>}
        {res && <button className="btn btn-ghost btn-sm" onClick={() => run("ai")} disabled={!!busy}>{busy === "ai" ? "Rewriting…" : "Make it ATS-ready with AI"}</button>}
        {before !== null && <button className="btn btn-ghost btn-sm" onClick={undo} disabled={!!busy}>Undo the last fix</button>}
      </div>
      {!ready && <p className="hint">Add your resume text below first.</p>}
      {error && <p className="error-text" role="alert">{error}</p>}
      {msg && <p style={{ color: "var(--accent)", margin: "0 0 8px" }}>{msg}</p>}

      {res && (
        <div style={{ border: "1px solid var(--border, #E2E5EA)", borderRadius: 10, padding: 12 }}>
          {stale && <p className="hint" style={{ color: "#9A6B00", margin: "0 0 8px" }}>You&rsquo;ve changed the text since this check. Check again for a fresh score.</p>}
          <div style={{ display: "flex", gap: 14, alignItems: "baseline", flexWrap: "wrap" }}>
            <span style={{ fontSize: "2rem", fontWeight: 700, color: TONE[res.label] }}>{res.score}</span>
            <span><strong style={{ color: TONE[res.label] }}>{res.label}</strong> <span className="muted">· about {res.pages} page{res.pages === 1 ? "" : "s"}</span></span>
          </div>
          <p style={{ margin: "4px 0 6px" }}>{res.next}</p>
          <p className="hint" style={{ margin: "0 0 10px" }}>
            {res.parts.filter((p) => p.score !== null).map((p) => `${p.name} ${p.score}`).join(" · ")}. An estimate for key word and filter screening, not a prediction for any one employer&rsquo;s system.
          </p>

          <h4 style={{ margin: "6px 0 0" }}>Format</h4>
          <Rows rows={res.format} />
          <h4 style={{ margin: "6px 0 0" }}>Wording and achievements</h4>
          <Rows rows={res.wording} />

          {kw ? (
            <>
              <h4 style={{ margin: "6px 0 4px" }}>Key words from the posting <span className="hint">· {kw.found} of {kw.total} on your resume</span></h4>
              {kw.missing.length > 0 && (
                <p style={{ margin: "0 0 6px" }}><strong>Not on your resume:</strong> {kw.missing.join(", ")}. <span className="muted">Add one only if it&rsquo;s true: use Add an achievement or Update my resume above. Never claim what you haven&rsquo;t done.</span></p>
              )}
              {kw.skills_only.length > 0 && (
                <p style={{ margin: "0 0 6px" }}><strong>Only in your skills list:</strong> {kw.skills_only.join(", ")}. <span className="muted">If you used them in a job, say so in that job&rsquo;s bullets. Recruiters trust a skill more when it&rsquo;s shown in use.</span></p>
              )}
              <Requirements reqs={kw} title="Must-haves and nice-to-haves, against your resume" />
            </>
          ) : (
            <p className="hint" style={{ margin: "6px 0 0" }}>Paste a job posting above to check its key words, must-haves and hard requirements too.</p>
          )}
        </div>
      )}
    </section>
  );
}
