"use client";

import { useEffect, useRef, useState } from "react";
import { api, SavedResume } from "@/lib/api";
import ResumeRewrite from "@/components/ResumeRewrite";
import ResumeDownload from "@/components/ResumeDownload";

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

      <ResumeRewrite resumes={resumes} onSaved={reloadList} />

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

      <div className="field">
        <textarea
          rows={20}
          value={resumeText}
          onChange={(e) => setResumeText(e.target.value)}
          placeholder="Paste your resume text here, or upload a file above…"
        />
      </div>

      <div style={{ marginBottom: 12 }}>
        <ResumeDownload text={resumeText} name={label} />
        <p className="hint" style={{ margin: "6px 0 0" }}>Edit the text above first if you like. Downloads include your edits, saved or not.</p>
      </div>

      {saved && <p style={{ color: "var(--accent)" }}>Saved.</p>}
      {error && <p className="error-text">{error}</p>}
    </div>
  );
}
