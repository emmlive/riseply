"""Is this resume ready for an applicant tracking system, and for the person who reads what it lets through?

An ATS parses the file into sections, dates and keywords, then filters and ranks. A recruiter then
spends seconds on what is left. So the check looks at four things, all without AI and at no cost:

  format        sections, contact details, dates, plain layout, length (the existing checks)
  wording       whether lines show results, open with a real verb, and read as one person's own words
  keywords      the posting's key terms, must-haves and nice-to-haves, and where on the resume they appear
  requirements  hard filters a posting names (years, degree, certification, clearance)

Nothing here adds a fact. A missing number or keyword is shown as something the person may supply if it
is true, never filled in. `fix()` only changes how the text is laid out (symbols, spacing, heading names),
never what it says.
"""
import re

from app.services import ats_ready, job_requirements, job_terms, resume_customizer

MIN_LINES = 3                    # fewer lines than this and "share with numbers" means nothing
NUMBER_SHARE_OK = 0.35
LONG_LINE = 260
REPEAT_OPENER = 4

_WEAK = re.compile(
    r"^(?:was |were |am |is )?(?:responsible for|in charge of|tasked with|duties (?:included|include)|"
    r"helped(?: with| to)?|assisted(?: with| in)?|worked (?:on|with|in)|involved (?:in|with)|participated in|"
    r"exposure to|familiar with|handled|dealt with)\b", re.I)
_FIRST_PERSON = re.compile(r"(?:^|[\s(])(I|I'm|I've|my|me)(?=[\s,.;:)]|$)")
_ODD = re.compile("[\u2190-\u21ff\u2300-\u23ff\u2500-\u27bf\u2b00-\u2bff\U0001f000-\U0001faff\ufe0f\u200b\ufffd]")
_BULLET_GLYPH = re.compile(r"^\s*[·▪●◦►➤✓✔■□▶→*]\s+")
_EXPERIENCE_SECTION = ("experience", "employment", "history", "achievement", "accomplishment", "project", "highlight")
_HEADING_MAP = {
    "work history": "PROFESSIONAL EXPERIENCE", "career history": "PROFESSIONAL EXPERIENCE", "job history": "PROFESSIONAL EXPERIENCE",
    "professional background": "PROFESSIONAL EXPERIENCE", "work background": "PROFESSIONAL EXPERIENCE", "my experience": "PROFESSIONAL EXPERIENCE",
    "where i've worked": "PROFESSIONAL EXPERIENCE", "where i have worked": "PROFESSIONAL EXPERIENCE",
    "tools": "SKILLS", "tech stack": "SKILLS", "technologies": "SKILLS", "toolbox": "SKILLS", "expertise": "SKILLS",
    "strengths": "SKILLS", "what i know": "SKILLS",
    "schooling": "EDUCATION", "academic background": "EDUCATION", "academics": "EDUCATION",
    "about me": "SUMMARY", "who i am": "SUMMARY",
    "credentials": "CERTIFICATIONS", "certs": "CERTIFICATIONS",
}


def _snip(s: str, n: int = 90) -> str:
    s = re.sub(r"\s+", " ", s).strip()
    return s if len(s) <= n else s[: n - 1].rstrip() + "…"


def achievement_lines(blocks: list[dict]) -> list[str]:
    """Bullets, plus plain sentences under a job, project or achievements section."""
    out, section = [], ""
    for b in blocks:
        t = b.get("type")
        if t == "heading":
            section = b.get("text", "").lower()
        elif t == "bullet":
            out.append(b.get("text", ""))
        elif t == "text" and any(w in section for w in _EXPERIENCE_SECTION):
            s = b.get("text", "")
            if len(s) >= 35 and s[-1:] in ".;" or len(s) >= 60:
                out.append(s)
    return [s for s in out if s.strip()]


def wording_checks(blocks: list[dict]) -> list[dict]:
    lines = achievement_lines(blocks)
    checks: list[dict] = []

    def add(label: str, ok: bool, good: str, bad: str, found: list[str] | None = None):
        checks.append({"label": label, "ok": ok, "detail": good if ok else bad, "lines": [_snip(x) for x in (found or [])][:4]})

    if len(lines) >= MIN_LINES:
        bare = [x for x in lines if not re.search(r"\d", x)]
        share = 1 - len(bare) / len(lines)
        add("Results with numbers", share >= NUMBER_SHARE_OK,
            f"{round(share * 100)}% of your lines show a number, which is what recruiters scan for.",
            f"Only {round(share * 100)}% of your lines show a number. Add a real figure (how many, how much, how often) to the ones below, only if you know it. Use Add an achievement.",
            bare)
        weak = [x for x in lines if _WEAK.match(x.strip())]
        add("Opens with what you did", not weak,
            "Lines open with an action, not a duty.",
            "These open with a duty or a weak phrase. Start with the action you took, for example “Led”, “Built”, “Tested”.", weak)
        firsts: dict[str, list[str]] = {}
        for x in lines:
            w = re.sub(r"[^a-z]", "", x.split()[0].lower()) if x.split() else ""
            if w:
                firsts.setdefault(w, []).append(x)
        rep = {w: v for w, v in firsts.items() if len(v) >= REPEAT_OPENER and w not in ("the", "a", "an")}
        add("Varied opening words", not rep,
            "Your lines don't all start the same way.",
            "Too many lines start with " + ", ".join(f"“{w}” ({len(v)}×)" for w, v in list(rep.items())[:3]) + ". Vary them so it reads as a person, not a template.",
            [v[0] for v in list(rep.values())[:3]])
        long_ = [x for x in lines if len(x) > LONG_LINE]
        add("Short, scannable lines", not long_,
            "Lines are short enough to skim.",
            f"{len(long_)} line{'s' if len(long_) != 1 else ''} run long. Keep each to two lines: one action, one result.", long_)
    else:
        checks.append({"label": "Results with numbers", "ok": False, "lines": [],
                       "detail": "Couldn't find bullet points under your jobs. Put each accomplishment on its own line starting with “- ”."})

    fp = [b.get("text", "") for b in blocks if b.get("type") in ("bullet", "text") and _FIRST_PERSON.search(b.get("text", ""))]
    add("No “I” or “my”", not fp, "Written without first-person words.", "Resumes leave out “I” and “my”. Start with the action.", fp)

    raw = " ".join(b.get("text", "") + b.get("left", "") + b.get("right", "") for b in blocks)
    odd = sorted(set(_ODD.findall(raw)))
    add("Plain characters only", not odd, "No icons or special symbols a parser could trip on.",
        "Symbols such as " + " ".join(odd[:6]) + " can turn into gibberish in a parser. The free fix removes them.")

    has_skills = any(b.get("type") == "heading" and re.search(r"skill|competenc|expertise", b.get("text", ""), re.I) for b in blocks)
    add("Skills section", has_skills, "There is a Skills section for keyword matching.",
        "No Skills section. Systems read it for keywords. List the tools and skills you really have.")
    return checks


def keywords(posting: str, resume: str, blocks: list[dict]) -> dict | None:
    if len((posting or "").strip()) < 80:
        return None
    cov = job_terms.coverage(posting, resume, resume)
    req = job_requirements.analyze(posting, resume)
    body = "\n".join(achievement_lines(blocks))
    present = [r["term"] for r in cov["terms"] if r["in_tailored"]]
    skills_only = [t for t in present if not job_terms.has_term(body, t)][:8]
    return {
        "found": cov["found"], "total": cov["total"],
        "missing": [r["term"] for r in cov["terms"] if not r["in_tailored"]][:12],
        "skills_only": skills_only,
        "must": req["must"], "nice": req["nice"], "summary": req["summary"], "screening": req["screening"],
        "missing_must": req["missing_must"], "missing_nice": req["missing_nice"],
    }


def check(resume_text: str, posting: str = "", this_year: int | None = None) -> dict:
    from datetime import datetime
    blocks = resume_customizer.text_to_blocks(resume_text)
    fmt = resume_customizer.ats_checks(blocks)
    wording = wording_checks(blocks)
    kw = keywords(posting, resume_text, blocks)
    cov = {"found": kw["found"], "total": kw["total"]} if kw else {}
    screening = kw["screening"] if kw else []
    ready = ats_ready.compute(fmt["checks"], cov, screening, wording)
    return {**ready, "pages": fmt["pages"], "format": fmt["checks"], "wording": wording, "keywords": kw}


def fix(text: str) -> dict:
    """Layout-only repairs: odd symbols, bullet glyphs, tabs, stray spacing, and heading names a system won't recognise.
    Never changes a word in a sentence. {text, changes:[str]}"""
    changes: list[str] = []
    out = text or ""
    if "\t" in out:
        out = out.replace("\t", "  ")
        changes.append("Replaced tabs with spaces.")
    lines, glyphs, heads = [], 0, 0
    for ln in out.split("\n"):
        ln = ln.rstrip()
        if _BULLET_GLYPH.match(ln):        # before symbols are removed: a ▪ bullet becomes "- ", not a lost line start
            ln = _BULLET_GLYPH.sub("- ", ln)
            glyphs += 1
        key = re.sub(r"\s+", " ", ln.strip().rstrip(":").strip().lower())
        if key in _HEADING_MAP and len(ln.strip()) <= 40:
            ln = _HEADING_MAP[key]
            heads += 1
        ln = re.sub(r"(?<=\S) {3,}(?=\S)", "  ", ln)
        lines.append(ln)
    out = "\n".join(lines)
    n = len(_ODD.findall(out))
    if n:
        out = re.sub(r" +$", "", re.sub(r"[ ]{2,}(?=\n)", "", _ODD.sub("", out)), flags=re.M)
        changes.insert(0, f"Removed {n} icon or special symbol{'s' if n != 1 else ''}.")
    if glyphs:
        changes.append(f"Made {glyphs} bullet{'s' if glyphs != 1 else ''} plain “- ” bullets.")
    if heads:
        changes.append(f"Renamed {heads} section{'s' if heads != 1 else ''} to a standard name.")
    squeezed = re.sub(r"\n{3,}", "\n\n", out).strip() + "\n"
    if squeezed != out.strip() + "\n" and not changes:
        changes.append("Tidied blank lines.")
    return {"text": squeezed, "changes": changes}


ATS_RULES = """
ATS AND SCREENING STANDARD (also apply these, without ever breaking the honesty rules above):
- Use plain standard section names: Summary, Skills, Professional Experience, Education, Certifications. No tables, columns, icons or symbols.
- Open every bullet with a different strong past-tense verb (present tense in a current role). Replace openers such as "Responsible for", "Duties included", "Helped with", "Worked on" with the real action the line describes. Do not start more than two bullets with the same word.
- A bullet states what the person did and, only when the original says so, the result. Keep every number exactly as written. Never add, estimate or round a number.
- Write a skill, tool or credential the same way the posting does when the resume shows the same thing, for example "Identity and Access Management (IAM)" once, then "IAM". Spell out an acronym only when both forms appear in the resume or the posting.
- Where the resume really shows a skill that appears in the Skills section, also let it appear inside the bullet that demonstrates it. Never list a skill the resume doesn't show.
- No "I", "my" or "me". One idea per bullet, two lines at most.
"""
