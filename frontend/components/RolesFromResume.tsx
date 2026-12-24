"use client";

import { useState } from "react";
import Link from "next/link";
import { api, SearchProfile } from "@/lib/api";

type Role = { title: string; fit: "strong" | "stretch"; level: string; why: string; evidence: string[] };
type Suggested = { roles: Role[]; keywords: string[]; location: string };

/** Reads the person's resume, proposes titles it supports, and saves the ones they pick as a normal search profile. */
export default function RolesFromResume({ onCreated }: { onCreated: () => void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [found, setFound] = useState<Suggested | null>(null);
  const [picked, setPicked] = useState<Record<string, boolean>>({});
  const [where, setWhere] = useState("");
  const [score, setScore] = useState(65);
  const [done, setDone] = useState<number | null>(null);

  async function find() {
    setBusy(true); setError(""); setDone(null);
    try {
      const r = await api<Suggested>("/profiles/from-resume", { method: "POST", body: JSON.stringify({}) });
      setFound(r);
      setWhere(r.location || "");
      setPicked(Object.fromEntries(r.roles.map((x) => [x.title, x.fit === "strong"])));
    } catch (e: any) {
      setError(e.message || "Couldn't read your resume. Try again.");
    } finally {
      setBusy(false);
    }
  }

  async function start() {
    if (!found) return;
    const titles = found.roles.filter((x) => picked[x.title]).map((x) => x.title);
    if (!titles.length) { setError("Pick at least one title."); return; }
    setBusy(true); setError("");
    try {
      const body: Omit<SearchProfile, "id"> = {
        name: "From my resume",
        titles,
        locations: where.split(",").map((s) => s.trim()).filter(Boolean),
        seniority: [],
        min_match_score: score,
        exclude_companies: [],
        keywords_required: [],
        keywords_excluded: [],
        active: true,
        radius_miles: null,
      };
      await api("/profiles", { method: "POST", body: JSON.stringify(body) });
      api("/pipeline/discover", { method: "POST" }).catch(() => {});
      setDone(titles.length);
      setFound(null);
      onCreated();
    } catch (e: any) {
      setError(e.message || "Couldn't save that search. Try again.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="card">
      <h3 style={{ marginTop: 0 }}>Find roles that fit my resume</h3>
      <p className="muted" style={{ marginTop: 4 }}>
        Riseply reads your resume and lists the job titles your experience supports. You pick the ones you want, and it
        starts matching new jobs to them.
      </p>

      {done !== null && (
        <p>
          Saved. Riseply is now looking for {done} title{done === 1 ? "" : "s"}. New matches show on your{" "}
          <Link href="/dashboard">dashboard</Link> and arrive by email as set in your alerts.
        </p>
      )}

      {!found && (
        <button className="btn btn-primary" onClick={find} disabled={busy}>
          {busy ? "Reading your resume…" : done !== null ? "Find more titles" : "Find roles from my resume"}
        </button>
      )}

      {found && (
        <div>
          {found.roles.map((r) => (
            <label key={r.title} style={{ display: "block", padding: "8px 0", borderTop: "1px solid #e6e9ef" }}>
              <input
                type="checkbox"
                checked={!!picked[r.title]}
                onChange={(e) => setPicked({ ...picked, [r.title]: e.target.checked })}
              />{" "}
              <strong>{r.title}</strong>{" "}
              <span className="muted">{r.fit === "strong" ? "Strong fit" : "Stretch"}{r.level ? ` · ${r.level}` : ""}</span>
              <div className="muted" style={{ marginLeft: 22, fontSize: 14 }}>
                {r.why}
                {r.evidence.length > 0 && <> From your resume: “{r.evidence.join("”, “")}”.</>}
              </div>
            </label>
          ))}
          {found.keywords.length > 0 && (
            <p className="muted" style={{ fontSize: 14 }}>Skills it found: {found.keywords.join(", ")}</p>
          )}
          <div style={{ display: "flex", gap: 12, flexWrap: "wrap", margin: "8px 0" }}>
            <div style={{ flex: "1 1 220px" }}>
              <label>Where (comma separated, or leave empty for anywhere)</label>
              <input value={where} onChange={(e) => setWhere(e.target.value)} placeholder="Remote, Chicago" />
            </div>
            <div style={{ flex: "0 0 150px" }}>
              <label>Minimum match</label>
              <select value={score} onChange={(e) => setScore(Number(e.target.value))}>
                <option value={55}>55 (more roles)</option>
                <option value={65}>65 (balanced)</option>
                <option value={75}>75 (only close fits)</option>
              </select>
            </div>
          </div>
          <button className="btn btn-primary" onClick={start} disabled={busy}>
            {busy ? "Saving…" : "Start matching"}
          </button>{" "}
          <button className="btn" onClick={() => setFound(null)} disabled={busy}>Cancel</button>
        </div>
      )}

      {error && <p style={{ color: "#b3261e" }}>{error}</p>}
    </div>
  );
}
