"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { api, ScreenshotInfo, ScreenshotWish, screenshotUrl, User } from "@/lib/api";

// The Screenshot Library (admins only): real screenshots the Career Coach can
// show while teaching, in any course. The coach picks from this list by id and
// can never show anything else. When it wants a screenshot you don't have, the
// request lands under "The coach asked for these" so you know what to capture.

function Thumb({ shot }: { shot: ScreenshotInfo }) {
  const [src, setSrc] = useState("");
  useEffect(() => { screenshotUrl(shot.id).then(setSrc).catch(() => {}); }, [shot.id]);
  return src
    ? <img src={src} alt={shot.alt_text || shot.title} style={{ width: 200, height: 125, objectFit: "cover", objectPosition: "top left", borderRadius: 8, border: "1px solid var(--border, #d5dbe3)" }} />
    : <div style={{ width: 200, height: 125, borderRadius: 8, background: "#f3f5f8" }} />;
}

const BLANK = { title: "", application: "", fields: "", caption: "", alt_text: "", source: "" };

export default function ScreenshotsPage() {
  const [isAdmin, setIsAdmin] = useState<boolean | null>(null);
  const [items, setItems] = useState<ScreenshotInfo[]>([]);
  const [wishes, setWishes] = useState<ScreenshotWish[]>([]);
  const [error, setError] = useState("");
  const [form, setForm] = useState(BLANK);
  const [file, setFile] = useState<File | null>(null);
  const [preview, setPreview] = useState("");
  const [rights, setRights] = useState(false);
  const [wishId, setWishId] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);
  const [editId, setEditId] = useState<number | null>(null);
  const [draft, setDraft] = useState({ ...BLANK });

  useEffect(() => { api<User>("/me").then((u) => setIsAdmin(!!u.is_admin)).catch(() => setIsAdmin(false)); }, []);

  async function load() {
    try {
      const [a, w] = await Promise.all([api<ScreenshotInfo[]>("/screenshots"), api<ScreenshotWish[]>("/screenshots/wishes")]);
      setItems(a); setWishes(w); setError("");
    } catch (e: any) { setError(e.message || "Couldn't load the Screenshot Library."); }
  }
  useEffect(() => { if (isAdmin) load(); }, [isAdmin]);
  useEffect(() => {
    if (!file) { setPreview(""); return; }
    const u = URL.createObjectURL(file);
    setPreview(u);
    return () => URL.revokeObjectURL(u);
  }, [file]);

  const set = (k: keyof typeof BLANK, v: string) => setForm((f) => ({ ...f, [k]: v }));
  const ready = !!file && form.title.trim().length >= 3 && form.caption.trim().length >= 10 && rights && !busy;

  async function upload() {
    if (!file || !ready) return;
    setBusy(true); setError("");
    const fd = new FormData();
    fd.append("file", file);
    Object.entries(form).forEach(([k, v]) => fd.append(k, v));
    fd.append("rights_confirmed", "true");
    if (wishId) fd.append("wish_id", String(wishId));
    try {
      await api("/screenshots", { method: "POST", body: fd });
      setForm(BLANK); setFile(null); setRights(false); setWishId(null);
      await load();
    } catch (e: any) { setError(e.message || "Couldn't upload that screenshot."); }
    finally { setBusy(false); }
  }

  async function patch(id: number, body: object) {
    try {
      const saved = await api<ScreenshotInfo>(`/screenshots/${id}`, { method: "PUT", body: JSON.stringify(body) });
      setItems((rows) => rows.map((r) => (r.id === id ? saved : r)));
    } catch (e: any) { setError(e.message || "Couldn't save that change."); }
  }

  async function remove(s: ScreenshotInfo) {
    if (!confirm(`Delete "${s.title}"? The coach will stop showing it.`)) return;
    try { await api(`/screenshots/${s.id}`, { method: "DELETE" }); setItems((r) => r.filter((x) => x.id !== s.id)); }
    catch (e: any) { setError(e.message || "Couldn't delete that screenshot."); }
  }

  async function wishAction(w: ScreenshotWish, action: "resolve" | "delete") {
    try {
      if (action === "resolve") await api(`/screenshots/wishes/${w.id}/resolve`, { method: "POST" });
      else await api(`/screenshots/wishes/${w.id}`, { method: "DELETE" });
      setWishes((r) => r.filter((x) => x.id !== w.id));
      if (wishId === w.id) setWishId(null);
    } catch (e: any) { setError(e.message || "Couldn't update that request."); }
  }

  if (isAdmin === null) return <p className="hint">Loading…</p>;
  if (!isAdmin) return <div><h1>Screenshot Library</h1><p className="hint">Only platform admins manage screenshots.</p></div>;

  return (
    <div>
      <h1>Screenshot Library</h1>
      <p className="hint">
        Real screenshots your Career Coach can show while teaching, in any course. The coach can only show what is
        here. <Link href="/dashboard/library">Back to the resource Library</Link>
      </p>
      {error && <div className="card" style={{ borderColor: "var(--danger, #c0392b)" }}>{error}</div>}

      {wishes.length > 0 && (
        <div className="card">
          <h3 style={{ marginTop: 0 }}>The coach asked for these</h3>
          <p className="hint" style={{ marginTop: 0 }}>Screenshots the coach wanted to show but you don't have yet, most asked first.</p>
          {wishes.map((w) => (
            <div key={w.id} style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap", padding: "6px 0", borderTop: "1px solid var(--border, #e3e7ee)" }}>
              <div style={{ flex: "1 1 260px" }}>
                <strong>{w.wanted}</strong>
                <div className="hint" style={{ margin: 0 }}>Asked {w.count} time{w.count === 1 ? "" : "s"}{w.topic ? ` · lesson: ${w.topic}` : ""}</div>
              </div>
              <button className="btn btn-sm" onClick={() => { setWishId(w.id); setForm((f) => ({ ...f, title: w.wanted })); window.scrollTo({ top: 0, behavior: "smooth" }); }}>
                {wishId === w.id ? "Uploading for this" : "Upload one"}
              </button>
              <button className="btn btn-ghost btn-sm" onClick={() => wishAction(w, "resolve")}>Done</button>
              <button className="btn btn-danger-ghost btn-sm" onClick={() => wishAction(w, "delete")}>Remove</button>
            </div>
          ))}
        </div>
      )}

      <div className="card">
        <h3 style={{ marginTop: 0 }}>Add a screenshot</h3>
        <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
          <input type="file" accept="image/png,image/jpeg,image/webp" onChange={(e) => setFile(e.target.files?.[0] || null)} aria-label="Screenshot file" />
          {preview && <img src={preview} alt="Preview" style={{ maxWidth: 420, borderRadius: 8, border: "1px solid var(--border, #d5dbe3)" }} />}
          <input placeholder="Title (e.g. Creating a user in Active Directory Users and Computers)" value={form.title} maxLength={200} onChange={(e) => set("title", e.target.value)} />
          <input placeholder="Application (e.g. Microsoft Active Directory)" value={form.application} maxLength={120} onChange={(e) => set("application", e.target.value)} />
          <input placeholder="Topics, comma-separated (e.g. iam, active directory, user provisioning)" value={form.fields} onChange={(e) => set("fields", e.target.value)} />
          <textarea placeholder="What it shows and what a learner should notice. The coach uses this to explain it, so be specific (menu path, key fields, what to click)." value={form.caption} maxLength={1000} onChange={(e) => set("caption", e.target.value)} />
          <input placeholder="Alt text for screen readers (optional; the title is used if blank)" value={form.alt_text} maxLength={300} onChange={(e) => set("alt_text", e.target.value)} />
          <input placeholder="Source (e.g. My own AD lab, Windows Server 2022)" value={form.source} maxLength={200} onChange={(e) => set("source", e.target.value)} />
          <label style={{ display: "flex", gap: 8, alignItems: "flex-start" }}>
            <input type="checkbox" checked={rights} onChange={(e) => setRights(e.target.checked)} style={{ marginTop: 3 }} />
            <span>I took this screenshot or have the right to use it, and it shows no real names, email addresses, IP addresses, tenant IDs, keys or other private data.</span>
          </label>
          <div><button className="btn btn-primary btn-sm" onClick={upload} disabled={!ready}>{busy ? "Uploading…" : "Add to library"}</button></div>
        </div>
      </div>

      {items.length === 0 && <p className="hint">No screenshots yet. Add one above and the coach can start using it in matching lessons.</p>}
      {items.map((s) => (
        <div key={s.id} className="card" style={{ display: "flex", gap: 14, flexWrap: "wrap", opacity: s.active ? 1 : 0.6 }}>
          <Thumb shot={s} />
          <div style={{ flex: "1 1 280px", minWidth: 0 }}>
            {editId === s.id ? (
              <div style={{ display: "flex", flexDirection: "column", gap: 6 }}>
                <input value={draft.title} onChange={(e) => setDraft({ ...draft, title: e.target.value })} maxLength={200} aria-label="Title" />
                <input value={draft.application} onChange={(e) => setDraft({ ...draft, application: e.target.value })} maxLength={120} aria-label="Application" />
                <input value={draft.fields} onChange={(e) => setDraft({ ...draft, fields: e.target.value })} aria-label="Topics" />
                <textarea value={draft.caption} onChange={(e) => setDraft({ ...draft, caption: e.target.value })} maxLength={1000} aria-label="Caption" />
                <input value={draft.alt_text} onChange={(e) => setDraft({ ...draft, alt_text: e.target.value })} maxLength={300} aria-label="Alt text" />
                <input value={draft.source} onChange={(e) => setDraft({ ...draft, source: e.target.value })} maxLength={200} aria-label="Source" />
                <div style={{ display: "flex", gap: 8 }}>
                  <button className="btn btn-primary btn-sm" onClick={async () => { await patch(s.id, { ...draft, fields: draft.fields }); setEditId(null); }}>Save</button>
                  <button className="btn btn-ghost btn-sm" onClick={() => setEditId(null)}>Cancel</button>
                </div>
              </div>
            ) : (
              <>
                <strong>{s.title}</strong>{!s.active && <span className="hint"> · Hidden from learners and the coach</span>}
                <div className="hint" style={{ margin: "2px 0" }}>{[s.application, s.fields.join(", ")].filter(Boolean).join(" · ")}</div>
                <div style={{ fontSize: 14 }}>{s.caption}</div>
                <div className="hint" style={{ margin: "4px 0" }}>{s.width}×{s.height} · {Math.round(s.size / 1024)} KB{s.source ? ` · ${s.source}` : ""}</div>
                <div style={{ display: "flex", gap: 8 }}>
                  <button className="btn btn-ghost btn-sm" onClick={() => { setEditId(s.id); setDraft({ title: s.title, application: s.application, fields: s.fields.join(", "), caption: s.caption, alt_text: s.alt_text, source: s.source }); }}>Edit</button>
                  <button className="btn btn-ghost btn-sm" onClick={() => patch(s.id, { active: !s.active })}>{s.active ? "Hide" : "Show"}</button>
                  <button className="btn btn-danger-ghost btn-sm" onClick={() => remove(s)}>Delete</button>
                </div>
              </>
            )}
          </div>
        </div>
      ))}
    </div>
  );
}
