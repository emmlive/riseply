"use client";

import { useEffect, useRef, useState } from "react";
import { api, SavedResume } from "@/lib/api";
import ResumeLivePreview from "@/components/ResumeLivePreview";
import ResumeRewrite, { Requirements, Reqs } from "@/components/ResumeRewrite";
import ResumeDownload from "@/components/ResumeDownload";
import AtsCheck from "@/components/AtsCheck";

export default function ResumePage() {
  const [resumes, setResumes] = useState<SavedResume[]>([]);
  const [activeId, setActiveId] = useState<number | null>(null);
  const [label, setLabel] = useState("");
  const [resumeText, setResumeText] = useState("");
  const [loaded, setLoaded] = useState(false);
  const [saved, setSaved] = useState(false);
  // "Change a name or word" panel: the pairs applied since the last save, so Save can carry them to the Autofill profile.
  const [findText, setFindText] = useState("");
  const [replText, setReplText] = useState("");
  const [renames, setRenames] = useState<{ find: string; repl: string }[]>([]);
  const [note, setNote] = useState("");
  const [view, setView] = useState<"edit" | "preview">("edit");
  // "Update my resume": plain words in, a preview of exact changes out, nothing applied until approved.
  type Change = { id: number; kind: "rename" | "replace" | "remove" | "add"; find?: string; replace?: string; count?: number;
    examples?: { before: string; after: string }[]; lines?: string[]; risky?: boolean; fact?: boolean;
    bullet?: string; points?: { label: string }[]; suggested?: number | null; tip?: string; place?: number };
  const [updReq, setUpdReq] = useState("");
  const [upd, setUpd] = useState<{ changes: Change[]; problems: string[]; used_ai: boolean } | null>(null);
  const [updOn, setUpdOn] = useState<Record<number, boolean>>({});
  const [updBusy, setUpdBusy] = useState(false);
  const [updError, setUpdError] = useState("");
  // A pasted job posting in the same box: check it free, then update the text below for the job (with Undo).
  const [jdReqs, setJdReqs] = useState<{ reqs: Reqs; title: string } | null>(null);
  const [jdBusy, setJdBusy] = useState<"" | "check" | "update">("");
  const [jdBefore, setJdBefore] = useState<string | null>(null);
  const [seed, setSeed] = useState<{ key: number; posting: string }>({ key: 0, posting: "" });
  const looksLikePosting = (t: string) => t.trim().length >= 300 && (t.trim().split("\n").length >= 4 || /requirements|qualifications|responsibilities|must[- ]have|nice to have|preferred|you will|we are looking/i.test(t));
  const isPosting = looksLikePosting(updReq);
  // "Add an achievement": a rough note becomes one bullet the person approves and places.
  const [achNote, setAchNote] = useState("");
  const [ach, setAch] = useState<{ bullet: string; points: { label: string }[]; suggested: number | null; tip: string } | null>(null);
  const [achPlace, setAchPlace] = useState(0);
  const [achBusy, setAchBusy] = useState(false);
  const [achError, setAchError] = useState("");
  const [saving, setSaving] = useState(false);
  const [parsing, setParsing] = useState(false);
  const [error, setError] = useState("");
  const [loadError, setLoadError] = useState("");
  const [dragActive, setDragActive] = useState(false);
  const fileInputRef = useRef<HTMLInputElement>(null);
  // The file the person just dropped. It is kept with the resume when they press Save, so the extension can attach it.
  const [pendingFile, setPendingFile] = useState<File | null>(null);

  useEffect(() => {
    api<SavedResume[]>("/resumes").then((list) => {
      setResumes(list);
      const active = list.find((r) => r.is_default) || list[0];
      if (active) {
        setActiveId(active.id);
        setLabel(active.label);
        setResumeText(active.resume_text);
      }
      setLoaded(true);
    }).catch((e) => {
      setLoadError(e instanceof Error ? e.message : "Couldn't load your resumes.");
      setLoaded(true);
    });
  }, []);

  // After a new resume is saved elsewhere on this page: refresh the list only,
  // leaving whatever is being edited alone.
  async function reloadList() {
    try { setResumes(await api<SavedResume[]>("/resumes")); } catch { /* keep the list as it is */ }
  }

  function selectResume(r: SavedResume) {
    setActiveId(r.id);
    setLabel(r.label);
    setResumeText(r.resume_text);
    setPendingFile(null);
    setSaved(false);
    setError("");
  }

  function startNewResume() {
    setActiveId(null);
    setLabel(`Resume ${resumes.length + 1}`);
    setResumeText("");
    setPendingFile(null);
    setSaved(false);
    setError("");
  }

  async function save() {
    if (!resumeText.trim()) {
      setError("Add some resume text before saving.");
      return;
    }
    setSaving(true);
    setError("");
    setSaved(false);
    try {
      if (activeId === null) {
        const created = await api<SavedResume>("/resumes", {
          method: "POST",
          body: JSON.stringify({ label: label.trim(), resume_text: resumeText }),
        });
        const withFile = await keepFile(created);
        setResumes((prev) => [withFile, ...prev.map((r) => ({ ...r, is_default: withFile.is_default ? false : r.is_default }))]);
        setActiveId(withFile.id);
      } else {
        const updated = await api<SavedResume>(`/resumes/${activeId}`, {
          method: "PATCH",
          body: JSON.stringify({ label: label.trim(), resume_text: resumeText }),
        });
        const withFile = await keepFile(updated);
        setResumes((prev) => prev.map((r) => (r.id === withFile.id ? withFile : r)));
      }
      setSaved(true);
      setTimeout(() => setSaved(false), 3000);
      // The Autofill profile keeps its own copy of work history and schools, so a changed
      // employer name is carried over there too or the forms would still say the old one.
      if (renames.length) {
        let places = 0;
        for (const r of renames) {
          try {
            const out = await api<{ changed: number }>("/autofill-profile/replace", { method: "POST", body: JSON.stringify({ find: r.find, replace: r.repl }) });
            places += out.changed;
          } catch { /* the resume is saved; the profile can be edited on its own page */ }
        }
        setRenames([]);
        setNote(places ? `Saved. Also changed ${places} place${places === 1 ? "" : "s"} in your Autofill profile, so application forms use the new wording.` : "");
      } else {
        setNote("");
      }
    } catch (err: any) {
      setError(err.message || "Couldn't save your resume.");
    } finally {
      setSaving(false);
    }
  }

  // Keeps the dropped PDF/Word file with the resume. The text was already saved,
  // so a failure here only means the extension will attach a generated PDF instead.
  async function keepFile(r: SavedResume): Promise<SavedResume> {
    if (!pendingFile) return r;
    try {
      const fd = new FormData();
      fd.append("file", pendingFile);
      const withFile = await api<SavedResume>(`/resumes/${r.id}/file`, { method: "POST", body: fd });
      setPendingFile(null);
      return withFile;
    } catch (err: any) {
      setError(err.message || "Saved the text, but couldn't keep the original file.");
      return r;
    }
  }

  async function removeFile() {
    if (activeId === null) return;
    try {
      const updated = await api<SavedResume>(`/resumes/${activeId}/file`, { method: "DELETE" });
      setResumes((prev) => prev.map((r) => (r.id === updated.id ? updated : r)));
    } catch (err: any) {
      setError(err.message || "Couldn't remove the file.");
    }
  }

  async function setDefault(id: number) {
    try {
      await api(`/resumes/${id}/set-default`, { method: "POST" });
      setResumes((prev) => prev.map((r) => ({ ...r, is_default: r.id === id })));
    } catch (err: any) {
      setError(err.message || "Couldn't set that as default.");
    }
  }

  async function deleteResume(id: number) {
    if (!confirm("Delete this resume? This can't be undone.")) return;
    try {
      await api(`/resumes/${id}`, { method: "DELETE" });
      const remaining = resumes.filter((r) => r.id !== id);
      setResumes(remaining);
      if (activeId === id) {
        const nextActive = remaining.find((r) => r.is_default) || remaining[0];
        if (nextActive) selectResume(nextActive);
        else startNewResume();
      }
    } catch (err: any) {
      setError(err.message || "Couldn't delete that resume.");
    }
  }

  async function handleFile(file: File) {
    setParsing(true);
    setError("");
    setSaved(false);
    try {
      const formData = new FormData();
      formData.append("file", file);
      const result = await api<{ resume_text: string }>("/me/resume/parse", {
        method: "POST",
        body: formData,
      });
      setResumeText(result.resume_text);
      setPendingFile(file);
    } catch (err: any) {
      setError(err.message || "Couldn't read that file.");
    } finally {
      setParsing(false);
    }
  }

  function onDrop(e: React.DragEvent) {
    e.preventDefault();
    setDragActive(false);
    const file = e.dataTransfer.files?.[0];
    if (file) handleFile(file);
  }

  function onFileInputChange(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    if (file) handleFile(file);
    e.target.value = ""; // allow re-selecting the same file later
  }

  const matches = findText.trim().length >= 2
    ? (resumeText.match(new RegExp(findText.trim().replace(/[.*+?^${}()|[\]\\]/g, "\\$&"), "gi")) || []).length : 0;

  function applyReplace() {
    const find = findText.trim();
    if (find.length < 2 || !matches) return;
    const re = new RegExp(find.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"), "gi");
    setResumeText(resumeText.replace(re, () => replText.trim()));
    setRenames([...renames, { find, repl: replText.trim() }]);
    setNote(`Changed ${matches} place${matches === 1 ? "" : "s"} in the text below. Press Save resume to keep it.`);
    setFindText(""); setReplText(""); setSaved(false);
  }

  async function planUpdate() {
    if (updBusy || updReq.trim().length < 3) return;
    setUpdBusy(true); setUpdError(""); setUpd(null);
    try {
      const out = await api<NonNullable<typeof upd>>("/resumes/update/plan", { method: "POST", body: JSON.stringify({ resume_text: resumeText, request: updReq.trim() }) });
      out.changes = out.changes.map((c) => c.kind === "add" ? { ...c, place: c.suggested ?? 0 } : c);
      setUpd(out);
      setUpdOn(Object.fromEntries(out.changes.map((c) => [c.id, !c.risky])));
    } catch (e) {
      setUpdError(e instanceof Error ? e.message : "Couldn't read that. Try again.");
    } finally {
      setUpdBusy(false);
    }
  }

  async function checkPosting() {
    if (jdBusy) return;
    setJdBusy("check"); setUpdError("");
    try {
      const reqs = await api<Reqs>("/resumes/requirements", { method: "POST", body: JSON.stringify({ text: updReq.trim(), resume_text: resumeText }) });
      setJdReqs({ reqs, title: "What it asks for, against the resume below" });
    } catch (e) {
      setUpdError(e instanceof Error ? e.message : "Couldn't check that. Try again.");
    } finally {
      setJdBusy("");
    }
  }

  async function updateForPosting() {
    if (jdBusy) return;
    setJdBusy("update"); setUpdError("");
    try {
      const out = await api<{ resume_text: string; requirements?: Reqs | null }>("/resumes/rewrite", {
        method: "POST", body: JSON.stringify({ posting: updReq.trim(), resume_text: resumeText, keep: "fit" }),
      });
      setJdBefore(resumeText);
      setResumeText(out.resume_text); setSaved(false);
      if (out.requirements) setJdReqs({ reqs: out.requirements, title: "What it asks for, against your updated resume" });
      setNote("Updated for this job. Read the text below, fix anything that isn't right, then press Save resume. Undo puts back what you had.");
    } catch (e) {
      setUpdError(e instanceof Error ? e.message : "Couldn't update your resume. Try again.");
    } finally {
      setJdBusy("");
    }
  }

  function undoPosting() {
    if (jdBefore === null) return;
    setResumeText(jdBefore); setJdBefore(null); setNote("Put back what you had."); setSaved(false);
  }

  function copyForPosting() {
    setSeed({ key: seed.key + 1, posting: updReq.trim() });
  }

  async function applyUpdate() {
    if (!upd) return;
    const chosen = upd.changes.filter((c) => updOn[c.id]);
    if (!chosen.length) return;
    setUpdError("");
    try {
      const out = await api<{ resume_text: string; done: { id: number; ok: boolean; message: string }[]; renames: { find: string; replace: string }[] }>(
        "/resumes/update/apply", { method: "POST", body: JSON.stringify({ resume_text: resumeText, changes: chosen.map((c) => ({ id: c.id, kind: c.kind, find: c.find, replace: c.replace, place: c.place, bullet: c.bullet })) }) });
      setResumeText(out.resume_text); setSaved(false);
      setRenames([...renames, ...out.renames.map((r) => ({ find: r.find, repl: r.replace }))]);
      const ok = out.done.filter((d) => d.ok).length, bad = out.done.filter((d) => !d.ok);
      setNote(`Applied ${ok} change${ok === 1 ? "" : "s"} to the text below${bad.length ? `; skipped ${bad.length} (${bad[0].message})` : ""}. Check it, then press Save resume.`);
      setUpd(null); setUpdReq("");
    } catch (e) {
      setUpdError(e instanceof Error ? e.message : "Couldn't apply that. Try again.");
    }
  }

  async function draftAchievement() {
    if (achBusy || achNote.trim().length < 8) return;
    setAchBusy(true); setAchError(""); setAch(null);
    try {
      const d = await api<NonNullable<typeof ach>>("/resumes/achievement/draft", { method: "POST", body: JSON.stringify({ resume_text: resumeText, note: achNote.trim() }) });
      setAch(d); setAchPlace(d.suggested ?? 0);
    } catch (e) {
      setAchError(e instanceof Error ? e.message : "Couldn't write that. Try again.");
    } finally {
      setAchBusy(false);
    }
  }

  async function addAchievement() {
    if (!ach || !ach.points.length) return;
    setAchError("");
    try {
      const out = await api<{ resume_text: string }>("/resumes/achievement/insert", { method: "POST", body: JSON.stringify({ resume_text: resumeText, place: achPlace, bullet: ach.bullet }) });
      setResumeText(out.resume_text); setSaved(false);
      setNote(`Added under ${ach.points[achPlace]?.label || "your resume"}. Check it in the text below, then press Save resume.`);
      setAch(null); setAchNote("");
    } catch (e) {
      setAchError(e instanceof Error ? e.message : "Couldn't add it. Try again.");
    }
  }

  if (!loaded) return <div><h1>Resume</h1><p className="muted">Loading your resumes…</p></div>;
  if (loadError) {
    return (
      <div>
        <h1>Resume</h1>
        <p className="cc-error" role="alert">Couldn&apos;t load your resumes: {loadError}</p>
        <button className="btn btn-primary btn-sm" onClick={() => window.location.reload()}>Try again</button>
      </div>
    );
  }

  return (
    <div>
      <div className="topbar">
        <h1>Resume</h1>
        <button className="btn btn-primary" onClick={save} disabled={saving}>
          {saving ? "Saving…" : "Save resume"}
        </button>
      </div>
      <p className="muted">
        Upload a PDF or Word doc, or paste your resume as plain text below.
        Your <strong>default</strong> resume is what gets matched against job postings and
        rewritten per job — nothing here is invented, only reordered and re-emphasized for each
        application.
      </p>

      {resumes.length > 0 && (
        <div style={{ display: "flex", gap: 8, flexWrap: "wrap", marginBottom: 16 }}>
          {resumes.map((r) => (
            <button
              key={r.id}
              className="btn btn-ghost btn-sm"
              onClick={() => selectResume(r)}
              style={r.id === activeId ? { background: "var(--accent-soft)", color: "var(--accent-hover)", borderColor: "var(--accent)" } : {}}
            >
              {r.is_default && "★ "}{r.label}
            </button>
          ))}
          <button className="btn btn-ghost btn-sm" onClick={startNewResume}>+ Add another resume</button>
        </div>
      )}

      <ResumeRewrite resumes={resumes} onSaved={reloadList} seed={seed} />

      {activeId !== null && (
        <div style={{ display: "flex", gap: 10, alignItems: "center", marginBottom: 12 }}>
          {!resumes.find((r) => r.id === activeId)?.is_default && (
            <button className="btn btn-ghost btn-sm" onClick={() => setDefault(activeId)}>Set as default</button>
          )}
          <button className="btn btn-ghost btn-sm" onClick={() => deleteResume(activeId)}>Delete this resume</button>
        </div>
      )}

      <div className="field" style={{ marginBottom: 12 }}>
        <label>Resume name</label>
        <input value={label} onChange={(e) => setLabel(e.target.value)} placeholder="e.g. Security Engineer resume" />
      </div>

      <div
        onDragOver={(e) => { e.preventDefault(); setDragActive(true); }}
        onDragLeave={() => setDragActive(false)}
        onDrop={onDrop}
        onClick={() => fileInputRef.current?.click()}
        style={{
          border: `2px dashed ${dragActive ? "var(--accent)" : "var(--border-strong)"}`,
          borderRadius: 12,
          padding: "28px 20px",
          textAlign: "center",
          cursor: "pointer",
          background: dragActive ? "var(--accent-soft)" : "var(--surface)",
          marginBottom: 16,
          transition: "background 0.15s, border-color 0.15s",
        }}
      >
        <input
          ref={fileInputRef}
          type="file"
          accept=".pdf,.docx"
          onChange={onFileInputChange}
          style={{ display: "none" }}
        />
        {parsing ? (
          <p style={{ margin: 0 }} className="muted">Reading your resume…</p>
        ) : (
          <>
            <p style={{ margin: 0, fontWeight: 600 }}>Drop a PDF or .docx here, or click to browse</p>
            <p className="hint" style={{ marginTop: 4 }}>We'll extract the text below for you to review before saving.</p>
          </>
        )}
      </div>

      {(pendingFile || resumes.find((r) => r.id === activeId)?.file_name) && (
        <p className="hint" style={{ margin: "0 0 12px" }}>
          {pendingFile
            ? <>Press <strong>Save resume</strong> to keep <strong>{pendingFile.name}</strong>. The Riseply browser extension attaches it to applications.</>
            : <>Original file kept: <strong>{resumes.find((r) => r.id === activeId)?.file_name}</strong>. The browser extension attaches it to applications. <button className="sg-link" onClick={removeFile}>Remove the file</button></>}
        </p>
      )}
      {!pendingFile && activeId !== null && !resumes.find((r) => r.id === activeId)?.file_name && (
        <p className="hint" style={{ margin: "0 0 12px" }}>
          No original file kept. The extension will attach a plain PDF made from your resume text. Upload your own PDF or Word file above to attach that instead.
        </p>
      )}

      <AtsCheck text={resumeText} onChange={(t, n) => { setResumeText(t); setSaved(false); setNote(n); }} />

      <section className="field" style={{ marginBottom: 12 }} aria-label="Update my resume">
        <h3 style={{ margin: "0 0 4px", fontSize: "1rem" }}>Update my resume</h3>
        <p className="hint" style={{ margin: "0 0 8px" }}>
          Say what changed, one change per line. For example: <em>Discover Financial Services is now Capital One</em>, <em>remove the Primavera bullet</em>,
          <em> add: led the access review, cut exceptions by 30%</em>. You&rsquo;ll see exactly what would change before anything does.
          Renames and removals cost nothing. You can also paste a whole job posting here.
        </p>
        <textarea rows={isPosting ? 8 : 3} maxLength={12000} value={updReq} onChange={(e) => { setUpdReq(e.target.value); setUpd(null); setJdReqs(null); }}
                  aria-label="What changed" placeholder={"Discover Financial Services is now Capital One\nadd: led the access review, cut exceptions by 30%"} />
        {isPosting ? (
          <div style={{ margin: "8px 0" }}>
            <p className="hint" style={{ margin: "0 0 6px" }}>
              This looks like a job posting. Riseply sorts it into must-haves and nice-to-haves and compares them with the resume below.
              It only brings forward what your resume already shows. It never adds experience you don&rsquo;t have.
            </p>
            <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
              <button className="btn btn-ghost btn-sm" onClick={checkPosting} disabled={!!jdBusy}>{jdBusy === "check" ? "Checking…" : "Check what it asks for (free)"}</button>
              <button className="btn btn-primary btn-sm" onClick={updateForPosting} disabled={!!jdBusy}>{jdBusy === "update" ? "Updating…" : "Update my resume for this job"}</button>
              <button className="btn btn-ghost btn-sm" onClick={copyForPosting} disabled={!!jdBusy}>Keep this one, make a separate copy</button>
              {jdBefore !== null && <button className="btn btn-ghost btn-sm" onClick={undoPosting}>Undo the update</button>}
            </div>
            {jdReqs && <Requirements reqs={jdReqs.reqs} title={jdReqs.title} />}
          </div>
        ) : (
          <div style={{ margin: "8px 0" }}>
            <button className="btn btn-primary btn-sm" onClick={planUpdate} disabled={updBusy || updReq.trim().length < 3 || updReq.length > 1200}>
              {updBusy ? "Reading…" : "Preview the changes"}
            </button>
          </div>
        )}
        {!isPosting && updReq.length > 1200 && <p className="hint">That&rsquo;s too long for a list of changes. To use it as a job posting, paste the whole posting with its Requirements section.</p>}
        {updError && <p className="error-text" role="alert">{updError}</p>}
        {upd && (
          <div style={{ border: "1px solid var(--border, #E2E5EA)", borderRadius: 10, padding: 12 }}>
            {upd.changes.length === 0 && <p style={{ margin: 0 }}>Nothing to change yet.</p>}
            {upd.changes.map((c) => (
              <div key={c.id} style={{ padding: "8px 0", borderBottom: "1px solid var(--border, #E2E5EA)" }}>
                <label style={{ display: "flex", gap: 8, alignItems: "flex-start", fontWeight: 600 }}>
                  <input type="checkbox" checked={!!updOn[c.id]} onChange={(e) => setUpdOn({ ...updOn, [c.id]: e.target.checked })} />
                  <span>
                    {c.kind === "add" ? "Add this achievement"
                      : c.kind === "remove" ? `Remove ${c.count} line${c.count === 1 ? "" : "s"} mentioning “${c.find}”`
                      : `Change “${c.find}” to “${c.replace}” (${c.count} place${c.count === 1 ? "" : "s"})`}
                  </span>
                </label>
                {c.fact && <p className="hint" role="note" style={{ margin: "4px 0 0 26px", color: "#9A6B00" }}>You&rsquo;re changing a fact. Employers can verify titles and dates, so make sure it&rsquo;s exactly right.</p>}
                {c.risky && <p className="hint" style={{ margin: "4px 0 0 26px", color: "#9A6B00" }}>That word is on several lines. Check the list, then tick the box if you want all of them gone.</p>}
                {(c.kind === "rename" || c.kind === "replace") && (c.examples || []).map((ex, i) => (
                  <p key={i} className="hint" style={{ margin: "4px 0 0 26px" }}><s>{ex.before}</s><br />{ex.after}</p>
                ))}
                {c.kind === "remove" && (c.lines || []).map((l, i) => <p key={i} className="hint" style={{ margin: "4px 0 0 26px" }}><s>{l}</s></p>)}
                {c.kind === "add" && (
                  <div style={{ margin: "6px 0 0 26px" }}>
                    <textarea rows={3} maxLength={420} aria-label="Edit the bullet" value={c.bullet}
                              onChange={(e) => setUpd({ ...upd, changes: upd.changes.map((x) => x.id === c.id ? { ...x, bullet: e.target.value } : x) })} />
                    {c.tip && <p className="hint" style={{ margin: "4px 0" }}>Tip: {c.tip}</p>}
                    {(c.points || []).length > 0 ? (
                      <select aria-label="Put it under" value={c.place ?? 0}
                              onChange={(e) => setUpd({ ...upd, changes: upd.changes.map((x) => x.id === c.id ? { ...x, place: Number(e.target.value) } : x) })}>
                        {(c.points || []).map((p, i) => <option key={i} value={i}>Under {p.label}{c.suggested === i ? " (suggested)" : ""}</option>)}
                      </select>
                    ) : <p className="hint">Couldn&rsquo;t find a job or achievements section to put it under.</p>}
                  </div>
                )}
              </div>
            ))}
            {upd.problems.map((p, i) => <p key={i} className="hint" style={{ margin: "8px 0 0" }}>Skipped: {p}</p>)}
            {upd.changes.length > 0 && (
              <div style={{ marginTop: 10 }}>
                <button className="btn btn-primary btn-sm" onClick={applyUpdate} disabled={!upd.changes.some((c) => updOn[c.id])}>
                  Apply {upd.changes.filter((c) => updOn[c.id]).length} change{upd.changes.filter((c) => updOn[c.id]).length === 1 ? "" : "s"}
                </button>
                <span className="hint"> Nothing is saved until you press Save resume.</span>
              </div>
            )}
          </div>
        )}
      </section>

      <details className="field" style={{ marginBottom: 10 }}>
        <summary style={{ cursor: "pointer", fontWeight: 600 }}>Change a name or word everywhere</summary>
        <p className="hint" style={{ margin: "8px 0" }}>
          Use this when something changed, like a company that was renamed or bought. It changes the text below and,
          when you save, the same words in your Autofill profile.
        </p>
        <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}>
          <input aria-label="Change this" placeholder="Change this (Discover Financial Services)" value={findText}
                 onChange={(e) => setFindText(e.target.value)} style={{ flex: "1 1 220px" }} />
          <input aria-label="To this" placeholder="To this (Capital One (formerly Discover))" value={replText}
                 onChange={(e) => setReplText(e.target.value)} style={{ flex: "1 1 220px" }} />
          <button className="btn btn-ghost btn-sm" onClick={applyReplace} disabled={!matches}>
            {findText.trim().length < 2 ? "Replace all" : matches ? `Replace ${matches} place${matches === 1 ? "" : "s"}` : "Not found"}
          </button>
        </div>
        <p className="hint" style={{ margin: "8px 0 0" }}>
          Tip for an employer that was renamed: &ldquo;Capital One (formerly Discover)&rdquo; keeps background and
          employment checks matching, because they look up the name you worked under at the time.
        </p>
      </details>
      <details className="field" style={{ marginBottom: 10 }}>
        <summary style={{ cursor: "pointer", fontWeight: 600 }}>Add an achievement</summary>
        <p className="hint" style={{ margin: "8px 0" }}>
          Say what you did in your own words, with any numbers you have. Riseply turns it into one bullet in your resume&rsquo;s style,
          using only what you tell it, and you choose where it goes. Nothing changes until you approve it.
        </p>
        <textarea rows={3} maxLength={500} value={achNote} onChange={(e) => { setAchNote(e.target.value); setAch(null); }}
                  placeholder="Example: led the Discover access review, cut exceptions by 30%" aria-label="Your achievement" />
        <div style={{ margin: "8px 0" }}>
          <button className="btn btn-ghost btn-sm" onClick={draftAchievement} disabled={achBusy || achNote.trim().length < 8}>
            {achBusy ? "Writing…" : "Write the bullet"}
          </button>
        </div>
        {achError && <p className="error-text" role="alert">{achError}</p>}
        {ach && (
          <div style={{ border: "1px solid var(--border, #E2E5EA)", borderRadius: 10, padding: 12 }}>
            <label className="hint" htmlFor="ach-bullet">Edit the wording if you like</label>
            <textarea id="ach-bullet" rows={3} maxLength={420} value={ach.bullet} onChange={(e) => setAch({ ...ach, bullet: e.target.value })} />
            {ach.tip && <p className="hint" style={{ margin: "6px 0 0" }}>Tip: {ach.tip}</p>}
            {ach.points.length > 0 ? (
              <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap", marginTop: 8 }}>
                <label htmlFor="ach-place" className="hint">Put it under</label>
                <select id="ach-place" value={achPlace} onChange={(e) => setAchPlace(Number(e.target.value))} style={{ flex: "1 1 260px" }}>
                  {ach.points.map((p, i) => <option key={i} value={i}>{p.label}{ach.suggested === i ? " (suggested)" : ""}</option>)}
                </select>
                <button className="btn btn-primary btn-sm" onClick={addAchievement} disabled={ach.bullet.trim().length < 8}>Add to my resume</button>
              </div>
            ) : (
              <p className="hint" style={{ margin: "8px 0 0" }}>Couldn&rsquo;t find a job or achievements section to put it under. Copy the bullet into the text yourself.</p>
            )}
          </div>
        )}
      </details>
      {note && <p style={{ color: "var(--accent)", margin: "0 0 10px" }}>{note}</p>}

      {(() => {
        const cur = resumes.find((r) => r.id === activeId);
        return cur && cur.file_name && !pendingFile && cur.resume_text !== resumeText ? (
          <p className="hint" role="status" style={{ margin: "0 0 12px", color: "#9A6B00" }}>
            You&rsquo;ve changed the text, but the kept file <strong>{cur.file_name}</strong> still has the old wording, and
            that file is what the browser extension attaches. <button className="sg-link" onClick={removeFile}>Remove the file</button> and
            it will attach a fresh PDF made from this text instead (save first so the new text is used).
          </p>
        ) : null;
      })()}

      <div role="tablist" aria-label="Resume view" style={{ display: "flex", gap: 6, margin: "0 0 8px" }}>
        {(["edit", "preview"] as const).map((v) => (
          <button key={v} role="tab" aria-selected={view === v} id={`rv-${v}`}
                  className={`btn btn-sm ${view === v ? "btn-primary" : "btn-ghost"}`} onClick={() => setView(v)}>
            {v === "edit" ? "Edit text" : "Preview"}
          </button>
        ))}
      </div>
      {view === "edit" ? (
        <div className="field" role="tabpanel" aria-labelledby="rv-edit">
          <textarea
            rows={20}
            value={resumeText}
            onChange={(e) => setResumeText(e.target.value)}
            placeholder="Paste your resume text here, or upload a file above…"
          />
        </div>
      ) : (
        <div className="field" role="tabpanel" aria-labelledby="rv-preview"><ResumeLivePreview text={resumeText} name={label} /></div>
      )}

      <div style={{ marginBottom: 12 }}>
        <ResumeDownload text={resumeText} name={label} />
        <p className="hint" style={{ margin: "6px 0 0" }}>Edit the text above first if you like. Downloads include your edits, saved or not.</p>
      </div>

      {saved && <p style={{ color: "var(--accent)" }}>Saved.</p>}
      {error && <p className="error-text">{error}</p>}
    </div>
  );
}
