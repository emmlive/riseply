from datetime import datetime, date
from sqlalchemy import (
    Column, Integer, String, Text, DateTime, Date, Boolean, ForeignKey,
    UniqueConstraint, func, LargeBinary,
)
from sqlalchemy.orm import relationship, deferred

from app.database import Base


class User(Base):
    __tablename__ = "users"

    id = Column(Integer, primary_key=True)
    email = Column(String, unique=True, nullable=False, index=True)
    hashed_password = Column(String, nullable=False)
    token_version = Column(Integer, default=0, server_default="0")  # bumped on password reset to invalidate old JWTs
    is_admin = Column(Boolean, default=False, server_default="false")
    admin_role = Column(String, default="", server_default="")  # "" | super | support | billing | readonly
    is_suspended = Column(Boolean, default=False, server_default="false")
    suspended_at = Column(DateTime, nullable=True)
    suspended_reason = Column(String, default="", server_default="")
    oauth_provider = Column(String, nullable=True)  # "google" | "microsoft" | None (password-based account)
    full_name = Column(String, default="")
    phone = Column(String, default="")
    location = Column(String, default="")
    linkedin_url = Column(String, default="")
    portfolio_url = Column(String, default="")

    # Durable (not single-use, not short-lived like PasswordResetToken)
    # token authorizing GET /bookmarklet.js -- that endpoint has to be
    # publicly fetchable via a plain <script src="..."> tag (which can't
    # attach an Authorization header the way a normal API call can), so
    # this token in the URL itself is the only practical way to identify
    # whose data to serve. Generated lazily on first request rather than
    # at signup, same pattern already used elsewhere in this codebase.
    # Regenerable (see POST /me/regenerate-bookmarklet-token) to
    # invalidate a previously-issued bookmarklet link if it's ever
    # exposed somewhere it shouldn't be -- not a security downgrade from
    # the old fully-inline bookmarklet design (which baked the exact
    # same profile fields into a plaintext, permanently-unrevocable
    # URL); if anything this is strictly more revocable than what it
    # replaces.
    bookmarklet_token = Column(String, nullable=True, unique=True, index=True)

    # True after this user's very first "Find new matches" click has
    # run -- see routers/pipeline.py's use of this to grant a one-time,
    # unmetered "welcome search" that scores far more jobs than a
    # normal click (settings.welcome_search_job_cap, well above either
    # tier's regular per-click depth) without touching the monthly
    # match quota. The goal is a genuinely strong first impression --
    # someone's very first search should feel comprehensive, not
    # limited by the same tight per-click cap every subsequent search
    # gets, and for a free-tier user this is also a real, felt preview
    # of what Pro's deeper searches are like every time.
    used_welcome_search = Column(Boolean, default=False, server_default="false")

    resume_text = Column(Text, default="")

    notify_email = Column(String, default="")  # defaults to account email if blank
    # "off" | "every_match" | "daily_digest" -- controls the new-match
    # email notifier.notify_new_match() sends. Applies regardless of
    # what triggered the match (manual "Find new matches" click or the
    # scheduled daily run) -- same preference, same behavior either way,
    # rather than a confusing split where manual clicks always notify
    # but the scheduled run respects the setting.
    notification_preference = Column(String, default="every_match", server_default="every_match")
    # "email" | "sms" | "both" -- which channel(s) notification_preference
    # actually gets delivered through. Kept as a separate field rather
    # than folding into notification_preference's off/every_match/
    # daily_digest values, since frequency and channel are independent
    # choices -- combining them would mean 6+ enum values instead of 2
    # orthogonal ones.
    notification_channel = Column(String, default="email", server_default="email")
    # Explicit TCPA opt-in -- required before notification_channel can
    # include "sms" at all (enforced in routers/me.py, not just assumed
    # true because a phone number happens to be on file). Separate from
    # every other "I agree to..." checkbox in this app since SMS
    # consent specifically has to be its own affirmative action, not
    # bundled into ToS/Privacy/Subscription agreement.
    sms_consent = Column(Boolean, default=False, server_default="false")
    sms_consent_at = Column(DateTime, nullable=True)
    # Only matches scoring at or above this get emailed at all, on top
    # of whatever notification_preference says. 0 = no floor.
    notification_min_score = Column(Integer, default=0, server_default="0")
    # Smart alerts (notification_preference = "smart"): matches at or above
    # alert_instant_min_score email right away; the rest wait for one digest
    # sent at alert_digest_hour in the person's own timezone.
    alert_instant_min_score = Column(Integer, default=85, server_default="85")
    alert_digest_hour = Column(Integer, default=8, server_default="8")
    alert_timezone = Column(String, default="", server_default="")
    # Last time this user's daily digest was actually sent -- lets the
    # digest job query "what's new since last time" per user instead of
    # a fixed 24h window, so it stays correct regardless of when in the
    # day matches actually landed (manual clicks happen at arbitrary
    # times, not just during the scheduled run).
    last_digest_sent_at = Column(DateTime, nullable=True)
    auto_submit = Column(Boolean, default=False)  # per-user override, defaults OFF
    # Autopilot (services/autopilot.py): applies by itself, on supported application
    # systems only, to matches at or above this score, at most this many a day.
    # Off until the person turns it on and confirms; autopilot_consent_at records when.
    autopilot_enabled = Column(Boolean, default=False, server_default="false")
    autopilot_min_score = Column(Integer, default=85, server_default="85")
    autopilot_daily_cap = Column(Integer, default=5, server_default="5")
    autopilot_consent_at = Column(DateTime, nullable=True)

    tos_accepted_at = Column(DateTime, nullable=True)
    subscription_terms_accepted_at = Column(DateTime, nullable=True)

    # Billing
    subscription_tier = Column(String, default="free", server_default="free")  # free | pro
    subscription_status = Column(String, default="", server_default="")  # active | past_due | canceled | ""
    stripe_customer_id = Column(String, nullable=True)
    # Complimentary Pro access granted by redeeming a free-days discount
    # code. Independent of Stripe: the webhook never touches it, and
    # usage.is_pro() treats a future date here as Pro.
    pro_until = Column(DateTime, nullable=True)
    stripe_subscription_id = Column(String, nullable=True)

    # Rise Index — effort-based gamification, never tied to outcomes
    rise_points = Column(Integer, default=0, server_default="0")
    current_streak = Column(Integer, default=0, server_default="0")
    longest_streak = Column(Integer, default=0, server_default="0")
    last_active_date = Column(Date, nullable=True)

    created_at = Column(DateTime, default=datetime.utcnow)

    profiles = relationship("SearchProfile", back_populates="owner", cascade="all, delete-orphan")
    applications = relationship("Application", back_populates="owner", cascade="all, delete-orphan")


class Resume(Base):
    """Multiple resumes per user, one marked default. User.resume_text
    is deliberately KEPT as-is and always kept in sync with whichever
    Resume row is_default -- every existing consumer across the app
    (matching, tailoring, interview prep, the extension's scoring and
    autofill) reads user.resume_text directly and continues to work
    completely unchanged. All the actual multi-resume logic (set
    default, add, rename, delete) lives in routers/resumes.py and is
    the ONLY code responsible for keeping that mirror in sync -- see
    _sync_default_to_user() there rather than duplicating this logic
    anywhere else."""
    __tablename__ = "resumes"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)

    label = Column(String, default="")
    resume_text = Column(Text, default="")
    is_default = Column(Boolean, default=False, server_default="false")
    created_at = Column(DateTime, default=datetime.utcnow, server_default=func.now())
    # The original PDF/Word file the person uploaded, kept so the browser
    # extension can attach exactly what they uploaded (resume_text stays the
    # source for matching and tailoring). Optional; see routers/resumes.py.
    file_name = Column(String, default="")
    file_data = Column(LargeBinary, nullable=True)

    owner = relationship("User", backref="resumes")


class SearchProfile(Base):
    """One target-role profile per row. A user can have several running
    simultaneously — this is the multi-profile support from the CLI
    version, now editable in the UI instead of a config file."""
    __tablename__ = "search_profiles"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)

    name = Column(String, nullable=False)          # e.g. "AI Security Engineer"
    titles = Column(Text, default="[]")             # JSON list, stored as text
    locations = Column(Text, default="[]")
    seniority = Column(Text, default="[]")
    min_match_score = Column(Integer, default=60)
    exclude_companies = Column(Text, default="[]")
    keywords_required = Column(Text, default="[]")
    keywords_excluded = Column(Text, default="[]")
    active = Column(Boolean, default=True)
    # How far from a listed location a job may be (miles). None = the site default.
    radius_miles = Column(Integer, nullable=True)

    owner = relationship("User", back_populates="profiles")


class Job(Base):
    """Discovered job postings — shared across all users (not per-tenant),
    since the same posting is relevant to anyone searching for it."""
    __tablename__ = "jobs"
    __table_args__ = (UniqueConstraint("source", "external_id", name="uq_source_external_id"),)

    id = Column(Integer, primary_key=True)
    source = Column(String, nullable=False)
    external_id = Column(String, nullable=False)
    company = Column(String, default="")
    title = Column(String, default="")
    location = Column(String, default="")
    url = Column(String, default="")
    description = Column(Text, default="")
    discovered_at = Column(DateTime, default=datetime.utcnow)

    # --- Is this posting still open? ---
    # last_seen_at: stamped every time a discovery run sees the posting
    # in its source's feed. posted_at: the source's own posting date,
    # when it gives one (Adzuna, Arbeitnow, RemoteOK). is_active: set to
    # False when the posting is confirmed gone -- missing from its
    # employer's own job board (Greenhouse/Lever list every open role,
    # so absence means closed) or its link says it's closed/404. All
    # nullable, and NULL is_active counts as active, so rows from before
    # this column existed keep working.
    last_seen_at = Column(DateTime, nullable=True)
    posted_at = Column(DateTime, nullable=True)
    is_active = Column(Boolean, nullable=True, default=True)
    # The posting's own deadline, when the source states one (USAJobs).
    # Past it, the job is treated as closed everywhere.
    closes_at = Column(DateTime, nullable=True)
    # Last time we opened the posting's page to see whether it is still up.
    live_checked_at = Column(DateTime, nullable=True)

    # --- Salary (currently only populated by the Adzuna source --
    # Greenhouse/Lever/RSS postings essentially never state a salary in
    # a structured field, so these stay NULL/False for those rows;
    # nullable rather than defaulting to 0 so the frontend can tell
    # "no data" apart from "an actual $0 salary"). is_predicted
    # distinguishes a real advertised figure from Adzuna's own salary
    # model -- shown to the person so a predicted range isn't mistaken
    # for what the employer actually stated.
    salary_min = Column(Integer, nullable=True)
    salary_max = Column(Integer, nullable=True)
    salary_currency = Column(String, default="")
    salary_is_predicted = Column(Boolean, default=False)


class Application(Base):
    """A user's candidacy for a specific job — this is per-tenant."""
    __tablename__ = "applications"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    job_id = Column(Integer, ForeignKey("jobs.id"), nullable=False)

    matched_profile = Column(String, default="")
    match_score = Column(Integer, default=0)
    match_reason = Column(Text, default="")
    tenure_hint = Column(String, default="", server_default="")
    # "" (came through normal matching) | "just_started" | "a_few_months" |
    # "well_established" -- set when a user adds a job they already have,
    # via the manual entry point rather than Riseply's own matching. Lets
    # Job Buddy generate a genuinely different kind of plan (onboarding vs.
    # ongoing growth/support) instead of giving a "your first 90 days"
    # plan to someone who's been in the role for two years.
    organization_id = Column(Integer, ForeignKey("organizations.id"), nullable=True)
    # Set when this application was created via an org's join code --
    # its onboarding plan/chat draws on that org's uploaded custom
    # content (handbook, culture, department info) in addition to the
    # normal resume + job info.
    department_id = Column(Integer, ForeignKey("departments.id"), nullable=True)
    # Set when joined via a department-specific code rather than the
    # org-wide code -- plan/chat then also draws on that department's
    # own content, layered on top of the company-wide material.
    manager_email = Column(String, default="", server_default="")
    # From the roster entry, if the admin provided one. Used only to
    # send a factual completion notification when the checklist hits
    # 100% -- never any conversation content.
    manager_notified_at = Column(DateTime, nullable=True)
    # Set when a smart alert already emailed this match on its own, so the
    # digest does not list it a second time.
    alerted_at = Column(DateTime, nullable=True)
    # Autopilot: when it was last tried (it tries each application once) and,
    # when it actually applied, when.
    autopilot_tried_at = Column(DateTime, nullable=True)
    auto_applied_at = Column(DateTime, nullable=True)
    # Guards against re-notifying the manager every time (e.g. if an
    # admin adds a new checklist item after the employee already
    # finished, re-completing it shouldn't re-fire the notification).

    status = Column(String, default="pending_approval", server_default="pending_approval")
    # pending_approval | approved | rejected | submitted | interviewing |
    # offer | declined | closed

    # Display filename only now, e.g. "Acme_Corp.docx" -- NOT a real
    # filesystem path. Render's web service disk is ephemeral: any file
    # written to local disk vanishes on the next deploy/restart, while
    # this row survives (Postgres is the persistent store). The actual
    # document lives in tailored_resume_data below; this column is kept
    # only so the download link can show a sensible filename.
    tailored_resume_path = Column(String, default="", server_default="")
    tailored_resume_data = Column(LargeBinary, nullable=True)
    # Short, honest explanation of what changed in the tailored resume
    # and why -- generated in the same Claude call as the tailoring
    # itself, so this costs nothing extra. See resume_customizer.py's
    # tailor_resume() for how it's produced. Empty string if the
    # model's response didn't follow the expected format -- the
    # tailoring itself still succeeds either way, this is additive.
    tailoring_rationale = Column(Text, default="", server_default="")
    # The person's own direction for this resume ("Security Architect; keep
    # every role on security, don't make me look like a developer"). Kept so
    # re-tailoring uses it again. Never overrides the no-invention rules.
    tailoring_focus = Column(Text, default="", server_default="")
    # Which of the person's saved resumes this job was built from. Null means
    # their default resume. Kept so re-tailoring uses the same one.
    tailoring_resume_id = Column(Integer, nullable=True)
    # The tailored cover letter for this application (plain text), written
    # on request and editable. Empty until the person asks for one.
    cover_letter = Column(Text, default="", server_default="")
    # JSON: the original-vs-tailored resume fit score (services/fit_score.py),
    # computed once on request. Empty until then.
    fit_score_data = Column(Text, default="", server_default="")
    # JSON: networking drafts for this job (services/networking.py).
    networking_data = Column(Text, default="", server_default="")
    # JSON: company/role brief for this job (services/company_brief.py).
    company_brief_data = Column(Text, default="", server_default="")
    # Why the person rejected this match (a key from services/match_feedback.REASONS)
    # and an optional short note. Feeds the matcher as a soft signal.
    reject_reason = Column(String, default="", server_default="")
    # When we emailed a reminder to follow up on this submitted application (once only).
    follow_up_nudged_at = Column(DateTime, nullable=True)
    reject_note = Column(Text, default="", server_default="")
    notes = Column(Text, default="", server_default="")

    # --- Archivable pattern ---
    # Standard convention for "let a user hide something from their
    # default view without deleting it": is_archived + archived_at,
    # exactly these two column names/types. Application is the first
    # model to use it, but the pattern (not just these two columns) is
    # meant to be copied verbatim onto any future list that grows
    # unbounded and needs the same "clean up my view, don't lose my
    # data" behavior -- see the archive/unarchive endpoints in
    # routers/pipeline.py for the matching request-handling half of
    # this convention.
    is_archived = Column(Boolean, default=False, server_default="false")
    archived_at = Column(DateTime, nullable=True)

    # Set when the person deletes a rejected job. The big stored content is
    # wiped and the row leaves every list, but a slim row stays on purpose:
    # discovery skips any job the person already has an application for, so
    # removing the row outright would let the same job come back (and cost
    # another match).
    deleted_at = Column(DateTime, nullable=True)

    created_at = Column(DateTime, default=datetime.utcnow, server_default=func.now())
    status_updated_at = Column(DateTime, default=datetime.utcnow, server_default=func.now())
    submitted_at = Column(DateTime, nullable=True)

    owner = relationship("User", back_populates="applications")
    job = relationship("Job")
    organization = relationship("Organization")


class InterviewPrep(Base):
    """Generated once per application when it moves to 'interviewing' —
    likely questions, talking points, and questions to ask them."""
    __tablename__ = "interview_preps"

    id = Column(Integer, primary_key=True)
    application_id = Column(Integer, ForeignKey("applications.id"), nullable=False, unique=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)

    brief = Column(Text, default="")
    created_at = Column(DateTime, default=datetime.utcnow, server_default=func.now())

    application = relationship("Application")


class OnboardingPlan(Base):
    """Generated once per application when it moves to 'accepted' — a
    30/60/90-day plan, first-week checklist, and questions to ask a manager.
    This is the basis the Job Buddy chat draws context from."""
    __tablename__ = "onboarding_plans"

    id = Column(Integer, primary_key=True)
    application_id = Column(Integer, ForeignKey("applications.id"), nullable=False, unique=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)

    plan = Column(Text, default="")
    created_at = Column(DateTime, default=datetime.utcnow, server_default=func.now())

    application = relationship("Application")


class JobBuddyMessage(Base):
    """One turn in the ongoing onboarding-mentor chat, scoped to a specific
    accepted application (a user might have multiple over time — each gets
    its own conversation thread)."""
    __tablename__ = "job_buddy_messages"

    id = Column(Integer, primary_key=True)
    application_id = Column(Integer, ForeignKey("applications.id"), nullable=False)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)

    role = Column(String, nullable=False)  # "user" | "assistant"
    content = Column(Text, default="")
    created_at = Column(DateTime, default=datetime.utcnow, server_default=func.now())

    # --- Trust & safety flagging ---
    # Set by a lightweight keyword scan (see services/safety_flags.py) run
    # against both the user's message and the assistant's reply. This is a
    # coarse signal for a human admin to review, never an automated
    # moderation action -- nothing is blocked or altered based on it.
    flagged = Column(Boolean, default=False, server_default="false")
    flag_reason = Column(String, default="", server_default="")
    flag_resolved_at = Column(DateTime, nullable=True)


class CoachingSession(Base):
    """One practical-training session for a specific accepted
    application -- a skill/knowledge drill, a task walkthrough, or a
    roleplay scenario, all grounded in this person's actual role (and,
    for org-linked applications, that org's own content). Distinct from
    OrgLesson/LessonDelivery: lessons are admin-authored, company-wide
    content delivered on a schedule; a coaching session is generated
    on demand by the model, scoped to one person's role, and scored at
    the end -- practice, not curriculum.

    A user can have many sessions over time (repeat practice on the same
    or different topics), same "many rows per application" shape as
    JobBuddyMessage. Kept deliberately separate from the freeform Job
    Buddy chat thread -- a coaching session has a defined start/end and
    a score, which a running mentor conversation doesn't."""
    __tablename__ = "coaching_sessions"

    id = Column(Integer, primary_key=True)
    application_id = Column(Integer, ForeignKey("applications.id"), nullable=False)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)

    session_type = Column(String, nullable=False)  # "drill" | "walkthrough" | "roleplay"
    topic = Column(String, default="", server_default="")
    # Either supplied by the user when starting the session, or picked by
    # the model when they leave it blank -- either way it's filled in by
    # the time the row is created, so the session list can show a real
    # label instead of just a type badge.

    status = Column(String, default="in_progress", server_default="in_progress")
    # in_progress | completed

    # Set only once the session is marked complete -- see
    # services/coaching.py's finish_coaching_session(). Deliberately an
    # AI-assessed read on how the person's actual responses in the
    # transcript went, not a self-reported number -- same spirit as
    # match scoring elsewhere in this app being a real judgment call
    # rather than a checkbox. score is nullable/blank while in_progress;
    # a session abandoned partway through (never completed) just stays
    # in_progress forever with no score, which is an honest reflection
    # of "started, never finished" rather than forcing a number onto it.
    score = Column(Integer, nullable=True)
    feedback = Column(Text, default="", server_default="")

    created_at = Column(DateTime, default=datetime.utcnow, server_default=func.now())
    completed_at = Column(DateTime, nullable=True)

    application = relationship("Application")


class CoachingMessage(Base):
    """One turn in a coaching session's transcript -- same role/content
    shape as JobBuddyMessage, scoped to a session rather than directly
    to an application, since a person can run several sessions against
    the same application over time."""
    __tablename__ = "coaching_messages"

    id = Column(Integer, primary_key=True)
    session_id = Column(Integer, ForeignKey("coaching_sessions.id"), nullable=False)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)

    role = Column(String, nullable=False)  # "user" | "assistant"
    content = Column(Text, default="")
    created_at = Column(DateTime, default=datetime.utcnow, server_default=func.now())

    # Same coarse, human-review-only signal as JobBuddyMessage -- a
    # roleplay scenario in particular can venture into realistic
    # workplace-conflict territory (an angry customer, a tense
    # coworker conversation), so this matters here too, not just in
    # the freeform chat.
    flagged = Column(Boolean, default=False, server_default="false")
    flag_reason = Column(String, default="", server_default="")


class CareerCoachSession(Base):
    """One practice session with the individual-product AI Career Coach.

    Deliberately NOT tied to an Application or an employer (unlike
    CoachingSession, which is the Enterprise Job Buddy's role-specific
    practice for an accepted job): the person names any target role or
    field they want to get good at, whether or not a matching job
    exists yet. session_type is one of drill | walkthrough | interview |
    resume. Same shape otherwise -- a defined start/end and an
    AI-assessed score at the end, so progress is concrete."""
    __tablename__ = "career_coach_sessions"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)

    session_type = Column(String, nullable=False)  # drill | walkthrough | interview | resume | upskill | leadership | negotiation
    target_role = Column(String, nullable=False)  # free text the person typed, e.g. "IT Auditor"
    topic = Column(String, default="", server_default="")
    # How the person likes to learn: auto | visual | handson | story |
    # stepbystep. "auto" lets the coach adapt. Can be overridden for a
    # single reply ("explain it differently") without changing this.
    learning_style = Column(String, default="auto", server_default="auto")

    status = Column(String, default="in_progress", server_default="in_progress")  # in_progress | completed
    # True when the person says they already know this course module and asks to be
    # tested instead of taught (see services/syllabus.brief).
    test_out = Column(Boolean, default=False, server_default="false")
    score = Column(Integer, nullable=True)
    feedback = Column(Text, default="", server_default="")
    # JSON {"goals": [...], "covered": [1-based numbers]} for a learning session's
    # lesson plan (services/lesson.py); empty when there is none.
    plan = Column(Text, default="", server_default="")
    # One concrete task the coach set at the end of the session.
    homework = Column(Text, default="", server_default="")
    # Ids of the saved study notes picked for a "quiz me first" warm-up (JSON list)
    # and its result ("2/3"), see services/study_quiz.py.
    quiz_notes = Column(Text, default="", server_default="")
    quiz_result = Column(String, default="", server_default="")
    # A module of a course (CoachCourse): which one, and the end-of-module recap (JSON).
    course_id = Column(Integer, nullable=True, index=True)
    module_id = Column(String, default="", server_default="")
    recap = Column(Text, default="", server_default="")
    # Session clock: the time the person chose (minutes, 0 = no limit) and the
    # time actually spent working in the session (seconds, counted by the page).
    time_limit_min = Column(Integer, default=0, server_default="0")
    active_seconds = Column(Integer, default=0, server_default="0")
    timer_state = Column(String, default="", server_default="")   # "" or running | paused | stopped
    # The diagram drawn in the session's diagram pad (JSON: items, links, note).
    diagram = Column(Text, default="", server_default="")
    # The person's own mark on this session: "" (none) | continue | keep | discard.
    # Only for sorting out the list; the coach never reads it.
    flag = Column(String, default="", server_default="")
    # The lesson mind map that grows as the coach teaches (JSON; see services/lesson_map.py).
    lesson_map = Column(Text, default="", server_default="")

    created_at = Column(DateTime, default=datetime.utcnow, server_default=func.now())
    completed_at = Column(DateTime, nullable=True)

    @property
    def quizzed(self) -> bool:
        return bool(self.quiz_notes)

    @property
    def lesson(self):
        """The lesson plan as a dict (what the API returns), or None."""
        import json as _json
        try:
            data = _json.loads(self.plan or "")
        except Exception:
            return None
        return data if isinstance(data, dict) and data.get("goals") else None


class ResumeFact(Base):
    """Real experience the person told us about that their resume does not
    show yet (services/resume_facts.py). Tailoring may use these as facts,
    because the person stated them; nothing is added that they did not say."""
    __tablename__ = "resume_facts"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    skill = Column(String, nullable=False)
    detail = Column(Text, default="")
    created_at = Column(DateTime, default=datetime.utcnow)


class CoachNotebook(Base):
    """What the Career Coach remembers about one person's learning
    (services/coach_notebook.py): a handful of short notes the coach rewrites
    after each session, readable and deletable by the person, and switchable
    off. One row per user."""
    __tablename__ = "coach_notebooks"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, unique=True, index=True)
    enabled = Column(Boolean, default=True, server_default="true")
    items = Column(Text, default="[]")
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class CareerCoachMessage(Base):
    """One turn in a career coach session's transcript."""
    __tablename__ = "career_coach_messages"

    id = Column(Integer, primary_key=True)
    session_id = Column(Integer, ForeignKey("career_coach_sessions.id"), nullable=False)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)

    role = Column(String, nullable=False)  # "user" | "assistant"
    content = Column(Text, default="")
    created_at = Column(DateTime, default=datetime.utcnow, server_default=func.now())

    flagged = Column(Boolean, default=False, server_default="false")
    flag_reason = Column(String, default="", server_default="")
    # JSON of schemas.DeliveryStats for an answer spoken in a voice interview
    # (pace, length, filler counts). Empty for typed answers.
    delivery = Column(Text, default="", server_default="")


class CareerCoachNote(Base):
    """The person's own notepad for one career coach session. A separate
    table (one row per session) rather than a column on the session so
    deploys stay purely additive -- run_migration() creates new tables
    but doesn't alter existing ones. Never sent to the model: it's their
    scratch space, not coaching context."""
    __tablename__ = "career_coach_notes"

    id = Column(Integer, primary_key=True)
    session_id = Column(Integer, ForeignKey("career_coach_sessions.id"), nullable=False, unique=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    content = Column(Text, default="")
    updated_at = Column(DateTime, default=datetime.utcnow, server_default=func.now())


class StudyFolder(Base):
    """A folder the person creates to keep Career Coach notes in (for
    example "Threat modeling" or "Interview stories"). Per user; names are
    unique per user ignoring case."""
    __tablename__ = "study_folders"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    name = Column(String, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow, server_default=func.now())


class StudyNote(Base):
    """A saved piece of study material: a copy of a session's notepad, one
    of the coach's replies, a session's feedback, or something typed by
    hand. A COPY on purpose -- it stays put (and editable) even if the
    session notepad changes later. folder_id NULL means "Unfiled"."""
    __tablename__ = "study_notes"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    folder_id = Column(Integer, ForeignKey("study_folders.id"), nullable=True, index=True)
    session_id = Column(Integer, ForeignKey("career_coach_sessions.id"), nullable=True)
    title = Column(String, default="")
    content = Column(Text, default="")
    source = Column(String, default="manual")  # notepad | coach_reply | feedback | manual
    source_label = Column(String, default="")  # e.g. "Drill · Security Architect"
    created_at = Column(DateTime, default=datetime.utcnow, server_default=func.now())
    updated_at = Column(DateTime, default=datetime.utcnow, server_default=func.now())


class LibraryItem(Base):
    """One curated learning resource in the Library (a course, article,
    video, practice site, reference...). Admin-managed. The Career Coach
    may only recommend items from this table, by id -- it is never allowed
    to produce its own links or resource names, so a learner is never sent
    to something that doesn't exist. `fields` is a comma-separated list of
    lowercase topic/field tags (e.g. "sql,data analysis")."""
    __tablename__ = "library_items"

    id = Column(Integer, primary_key=True)
    title = Column(String, nullable=False)
    url = Column(String, nullable=False)
    description = Column(Text, default="")
    resource_type = Column(String, default="course")  # course|article|video|book|practice|reference|tool
    fields = Column(Text, default="")
    level = Column(String, default="all")  # beginner|intermediate|advanced|all
    cost = Column(String, default="free")  # free|freemium|paid
    active = Column(Boolean, default=True, server_default="true")
    created_at = Column(DateTime, default=datetime.utcnow, server_default=func.now())


class Screenshot(Base):
    """A real screenshot in the Screenshot Library (Active Directory Users and
    Computers, an Okta admin page, ...). Admin-uploaded. The Career Coach may
    show one only by id ([[shot:ID]]), never an image it found or made up, so
    what a learner sees is always a vetted picture. The bytes are re-encoded
    on upload (metadata stripped, size capped) and `data` is deferred so a
    listing never loads them."""
    __tablename__ = "screenshots"

    id = Column(Integer, primary_key=True)
    title = Column(String, nullable=False)
    application = Column(String, default="")        # e.g. "Microsoft Active Directory"
    fields = Column(Text, default="")               # comma-separated topic tags
    caption = Column(Text, default="")              # what it shows and what to notice
    alt_text = Column(Text, default="")
    source = Column(String, default="")             # where it came from / rights note
    mime = Column(String, default="image/webp")
    width = Column(Integer, default=0)
    height = Column(Integer, default=0)
    size = Column(Integer, default=0)
    data = deferred(Column(LargeBinary))
    active = Column(Boolean, default=True, server_default="true")
    uploaded_by = Column(Integer, default=None)
    created_at = Column(DateTime, default=datetime.utcnow, server_default=func.now())


class ScreenshotWish(Base):
    """A screenshot the coach wanted to show but the library didn't have
    ([[want-shot: ...]]). One row per distinct request, counted, so the admin
    sees what to capture next. Holds the coach's short description only --
    never the learner's words."""
    __tablename__ = "screenshot_wishes"

    id = Column(Integer, primary_key=True)
    key = Column(String, unique=True, nullable=False)   # normalised wanted text
    wanted = Column(String, nullable=False)
    topic = Column(String, default="")                   # the lesson topic it came up in
    count = Column(Integer, default=1)
    resolved = Column(Boolean, default=False, server_default="false")
    first_seen = Column(DateTime, default=datetime.utcnow, server_default=func.now())
    last_seen = Column(DateTime, default=datetime.utcnow, server_default=func.now())


class DiscountCode(Base):
    """An admin-created discount code. kind:
      stripe    -- percent/amount off the Pro subscription at checkout,
                   backed by a Stripe Coupon + Promotion Code (Stripe
                   enforces max_redemptions/expiry and the discount
                   duration; we mirror ids so we can pass it to Checkout)
      free_days -- redeeming grants Pro for `free_days` days with no
                   payment (sets User.pro_until); entirely ours.
    Codes are never deleted, only deactivated, so redemption history
    stays intact."""
    __tablename__ = "discount_codes"

    id = Column(Integer, primary_key=True)
    code = Column(String, nullable=False, unique=True)  # stored uppercase
    kind = Column(String, nullable=False)  # stripe | free_days
    percent_off = Column(Integer, nullable=True)
    amount_off_cents = Column(Integer, nullable=True)
    duration = Column(String, default="once")  # once | repeating | forever (stripe kind)
    duration_months = Column(Integer, nullable=True)
    free_days = Column(Integer, nullable=True)
    max_redemptions = Column(Integer, nullable=True)
    expires_at = Column(DateTime, nullable=True)
    active = Column(Boolean, default=True, server_default="true")
    note = Column(String, default="", server_default="")
    stripe_coupon_id = Column(String, nullable=True)
    stripe_promotion_code_id = Column(String, nullable=True)
    created_by = Column(Integer, ForeignKey("users.id"), nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, server_default=func.now())


class DiscountRedemption(Base):
    """One user redeeming one code. Unique per (code, user): a person can
    use a given code once. For stripe-kind codes this is recorded when the
    checkout completes (webhook), not when the session is merely created."""
    __tablename__ = "discount_redemptions"
    __table_args__ = (UniqueConstraint("code_id", "user_id", name="uq_discount_redemption_code_user"),)

    id = Column(Integer, primary_key=True)
    code_id = Column(Integer, ForeignKey("discount_codes.id"), nullable=False)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    redeemed_at = Column(DateTime, default=datetime.utcnow, server_default=func.now())
    detail = Column(String, default="", server_default="")


class DiscordConnection(Base):
    """A user's Discord webhook for 'keep your momentum' messages: coaching
    nudges, streak and weekly progress, session follow-ups, and (optionally)
    job-match alerts. The webhook URL is a write-only credential to one
    channel, so it is stored encrypted (same Fernet key as calendar tokens)
    and never returned by the API -- only a masked hint is. One row per user."""
    __tablename__ = "discord_connections"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, unique=True)
    webhook_url_enc = Column(Text, nullable=False)
    webhook_hint = Column(String, default="", server_default="")

    enabled = Column(Boolean, default=True, server_default="true")
    nudge_enabled = Column(Boolean, default=True, server_default="true")      # daily practice nudge + streak warning
    progress_enabled = Column(Boolean, default=True, server_default="true")   # weekly recap
    followup_enabled = Column(Boolean, default=True, server_default="true")   # after a scored coaching session
    matches_enabled = Column(Boolean, default=False, server_default="false")  # new matches / digest

    nudge_hour = Column(Integer, default=18, server_default="18")  # local hour 0-23
    timezone = Column(String, default="UTC", server_default="UTC")  # IANA name
    last_nudge_date = Column(Date, nullable=True)       # local date of the last nudge decision
    last_recap_week = Column(String, default="", server_default="")  # ISO year-week of the last recap

    consecutive_failures = Column(Integer, default=0, server_default="0")
    last_error = Column(String, default="", server_default="")
    last_success_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, server_default=func.now())


class PointsEvent(Base):
    """One Rise Points award. Kept as a log (not just a running total) so
    the activity feed can show a real history — 'why do I have 340 points'
    should always have a visible answer."""
    __tablename__ = "points_events"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)

    amount = Column(Integer, nullable=False)
    reason = Column(String, nullable=False)  # short human-readable label
    created_at = Column(DateTime, default=datetime.utcnow, server_default=func.now())


class PasswordResetToken(Base):
    """A single-use, short-lived password reset token. We store a hash of
    the token, never the raw value -- same principle as password hashing,
    so a database leak alone can't be used to reset anyone's password."""
    __tablename__ = "password_reset_tokens"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)

    token_hash = Column(String, nullable=False, index=True)
    created_at = Column(DateTime, default=datetime.utcnow, server_default=func.now())
    expires_at = Column(DateTime, nullable=False)
    used_at = Column(DateTime, nullable=True)


class SupportMessage(Base):
    """Persisted so admins can view and reply in-app, not just receive a
    one-off email that's easy to lose track of."""
    __tablename__ = "support_messages"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)

    subject = Column(String, default="")
    message = Column(Text, default="")
    status = Column(String, default="open", server_default="open")  # open | resolved

    admin_reply = Column(Text, nullable=True)
    replied_at = Column(DateTime, nullable=True)

    created_at = Column(DateTime, default=datetime.utcnow, server_default=func.now())


class CannedReply(Base):
    """A reusable reply template a support admin can insert into the
    reply textarea with one click, then edit before sending -- never
    sent automatically/unedited. Meant to help one person cover more
    ground on repetitive questions without literally being a bigger
    team."""
    __tablename__ = "canned_replies"

    id = Column(Integer, primary_key=True)
    title = Column(String, nullable=False)
    body = Column(Text, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow, server_default=func.now())


class EnterpriseBillingRequest(Base):
    """An org admin's request to move off self-serve card billing onto
    invoiced (NET-30 style) terms -- deliberately NOT an automated
    invoicing system. Real payment/billing integrations built under
    time pressure carry real financial risk if subtly wrong; capturing
    the request and routing it to a human to set up properly (a real
    Stripe Invoice, or whatever the actual arrangement ends up being)
    is the honest, safe version of this feature."""
    __tablename__ = "enterprise_billing_requests"

    id = Column(Integer, primary_key=True)
    organization_id = Column(Integer, ForeignKey("organizations.id"), nullable=False)
    requested_by_user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    billing_contact_name = Column(String, nullable=False)
    billing_contact_email = Column(String, nullable=False)
    estimated_employees = Column(Integer, default=0, server_default="0")
    notes = Column(Text, default="")
    status = Column(String, default="pending", server_default="pending")  # pending | contacted | resolved
    created_at = Column(DateTime, default=datetime.utcnow, server_default=func.now())


class OrgSSOConfig(Base):
    """Enterprise SSO for one org, via a standard OIDC (OpenID Connect)
    identity provider -- Okta, Azure AD, Google Workspace, or any other
    OIDC-compliant IdP the org's IT team already uses.

    Deliberately OIDC, not raw SAML: an OIDC ID token is a signed JWT
    that can be verified with a well-established library (this app
    already depends on python-jose for its own auth tokens) against
    the provider's published public keys. Hand-rolling SAML's XML
    signature verification is a notorious source of real
    vulnerabilities even in mature libraries -- not a risk worth taking
    under time pressure for a feature this security-critical, and OIDC
    covers the same practical need for every IdP that matters here.

    allowed_email_domain is a real safety boundary, not just metadata:
    unlike Google/Microsoft (universally-trusted top-level identity
    providers this app already integrates with directly), this is an
    org-configured, narrower-scope integration -- restricting it to a
    specific email domain limits the blast radius if the integration
    is ever misconfigured."""
    __tablename__ = "org_sso_configs"
    __table_args__ = (UniqueConstraint("organization_id", name="uq_org_sso_config"),)

    id = Column(Integer, primary_key=True)
    organization_id = Column(Integer, ForeignKey("organizations.id"), nullable=False)
    provider_name = Column(String, default="")  # display only, e.g. "Okta"
    issuer = Column(String, nullable=False)  # e.g. https://acme.okta.com
    client_id = Column(String, nullable=False)
    client_secret = Column(String, nullable=False)
    allowed_email_domain = Column(String, nullable=False)
    enabled = Column(Boolean, default=True, server_default="true")
    created_at = Column(DateTime, default=datetime.utcnow, server_default=func.now())


class SSOLoginState(Base):
    """A short-lived, single-use CSRF token for the SSO login flow.
    Database-backed rather than a cookie specifically because the
    frontend (riseply.com) and backend (a separate Render subdomain)
    are different origins -- a cookie set during the redirect-to-IdP
    step wouldn't reliably come back on the frontend's later POST to
    the callback endpoint. Checked for expiry and deleted on first use
    (see routers/sso.py) so it can't be replayed."""
    __tablename__ = "sso_login_states"

    id = Column(Integer, primary_key=True)
    state = Column(String, unique=True, nullable=False, index=True)
    organization_id = Column(Integer, ForeignKey("organizations.id"), nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow, server_default=func.now())


class Organization(Base):
    """A company using 'Org Buddy as a Service' -- their own customized
    version of the traditional workplace onboarding-buddy practice,
    grounded in real company materials rather than generic advice."""
    __tablename__ = "organizations"

    id = Column(Integer, primary_key=True)
    name = Column(String, nullable=False)
    join_code = Column(String, unique=True, nullable=False, index=True)
    created_at = Column(DateTime, default=datetime.utcnow, server_default=func.now())
    # Optional logo shown on the org's own dashboard and to its employees
    # on Job Buddy / onboarding pages -- a URL to an already-hosted image
    # rather than a real upload, since there's no image storage (S3,
    # Cloudflare R2, etc.) wired up anywhere in this codebase yet.
    logo_url = Column(String, default="", server_default="")
    # True only for an admin's personal pilot/practice org, created via
    # POST /orgs/sandbox -- never set by the normal self-serve org
    # creation flow. Lets an admin genuinely exercise every Org Buddy
    # feature (checklist, content, lessons, Ghost Onboarder) under their
    # own account without ever touching a real customer's data, and
    # without polluting real revenue/seat metrics -- every place that
    # aggregates across organizations excludes rows where this is true.
    is_sandbox = Column(Boolean, default=False, server_default="false")

    # --- Internal Jobs: optional manager approval gate ---
    # Off by default -- most orgs want the friction-free "apply
    # directly, admin sees it" flow Internal Jobs originally shipped
    # with. Turning this on routes new applications through the
    # applicant's own manager (via Application.manager_email, the same
    # field the manager tier's /my-reports already reuses) before an
    # admin treats it as a live internal transfer request.
    # White-labeling for larger accounts -- makes Job Buddy (and the
    # admin surfaces) feel like an internal tool the company built,
    # not a visibly third-party vendor's product. Just one base hex
    # color, not three -- the frontend derives hover/soft shades from
    # it programmatically, same relationship the app's own default
    # --accent/--accent-hover/--accent-soft already have to each
    # other, rather than asking an admin to pick three coordinated
    # colors themselves.
    accent_color = Column(String, default="", server_default="")

    require_manager_approval_for_internal_jobs = Column(Boolean, default=False, server_default="false")

    # --- Billing: hybrid (base plan + per-seat overage) ---
    plan = Column(String, default="", server_default="")  # "" | starter | growth | enterprise
    subscription_status = Column(String, default="", server_default="")
    stripe_customer_id = Column(String, nullable=True)
    stripe_subscription_id = Column(String, nullable=True)
    included_seats = Column(Integer, default=0, server_default="0")


class Department(Base):
    """A department within an org (Finance, Engineering, etc.) -- has its
    own join code, distinct from the org-wide one. Someone joining with
    the org-wide code gets company-wide content only; someone joining
    with a department code gets company-wide content PLUS that
    department's own material layered on top."""
    __tablename__ = "departments"
    __table_args__ = (UniqueConstraint("organization_id", "name", name="uq_org_department_name"),)

    id = Column(Integer, primary_key=True)
    organization_id = Column(Integer, ForeignKey("organizations.id"), nullable=False)
    name = Column(String, nullable=False)
    join_code = Column(String, unique=True, nullable=False, index=True)
    created_at = Column(DateTime, default=datetime.utcnow, server_default=func.now())


class OrganizationMember(Base):
    """Links a User to an Organization. role is 'admin' (manages the
    whole org, every department), 'department_admin' (manages only their
    own department's content/contacts/roster -- department_id required),
    or 'employee' (just uses their join code once; department_id is set
    if they joined via a department-specific code, null if they joined
    via the org-wide code)."""
    __tablename__ = "organization_members"
    __table_args__ = (UniqueConstraint("organization_id", "user_id", name="uq_org_user"),)

    id = Column(Integer, primary_key=True)
    organization_id = Column(Integer, ForeignKey("organizations.id"), nullable=False)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    role = Column(String, default="employee", server_default="employee")  # admin | department_admin | employee
    department_id = Column(Integer, ForeignKey("departments.id"), nullable=True)
    joined_at = Column(DateTime, default=datetime.utcnow, server_default=func.now())


class OrganizationBuddyContent(Base):
    """Custom onboarding material an org admin (or department admin, for
    their own department) has uploaded -- handbook excerpts, culture
    doc, department-specific info. department_id NULL means company-wide
    (folded into every employee's plan/chat regardless of department);
    set means it only applies to that specific department's employees,
    layered on top of the company-wide material."""
    __tablename__ = "organization_buddy_content"

    id = Column(Integer, primary_key=True)
    organization_id = Column(Integer, ForeignKey("organizations.id"), nullable=False)
    department_id = Column(Integer, ForeignKey("departments.id"), nullable=True)
    title = Column(String, default="")
    content = Column(Text, default="")
    # Free-text-ish but constrained to a known set at the API layer
    # (see CONTENT_CATEGORIES in routers/org_buddy.py) -- lets an admin
    # label what a piece of content is FOR (e.g. "Mentoring Resource",
    # "Wellbeing") without needing a separate table. Purely
    # organizational/display -- doesn't change how content is folded
    # into the onboarding assistant's context, which still uses
    # everything regardless of category.
    category = Column(String, default="General", server_default="General")
    # Optional link to an already-hosted image/video/document -- see
    # security note on this field's twin in OrgLesson below; validated
    # identically (http/https only, enforced server-side in
    # routers/org_buddy.py, never trust client-side validation alone).
    media_url = Column(String, default="", server_default="")
    created_at = Column(DateTime, default=datetime.utcnow, server_default=func.now())


class OrgRosterEntry(Base):
    """A pre-registered expected employee, uploaded by an org admin via
    CSV, so a new hire doesn't have to hand-type their own title/tenure
    when they join -- the org already told us. This is enrollment/roster
    data (did this specific person join yet), NOT conversation content --
    that distinction matters: an admin seeing 'Jane hasn't joined yet' is
    normal onboarding-coordination visibility (like an LMS showing who's
    completed a training module), fundamentally different from an admin
    seeing what Jane said to her buddy, which stays private always."""
    __tablename__ = "org_roster_entries"
    __table_args__ = (UniqueConstraint("organization_id", "email", name="uq_org_roster_email"),)

    id = Column(Integer, primary_key=True)
    organization_id = Column(Integer, ForeignKey("organizations.id"), nullable=False)
    department_id = Column(Integer, ForeignKey("departments.id"), nullable=True)
    email = Column(String, nullable=False)
    title = Column(String, default="")
    tenure = Column(String, default="just_started")
    manager_email = Column(String, default="", server_default="")
    matched_user_id = Column(Integer, ForeignKey("users.id"), nullable=True)  # set once they actually join
    created_at = Column(DateTime, default=datetime.utcnow, server_default=func.now())


class OrgHumanContact(Base):
    """A real person at the company an employee can be handed off to for
    things AI structurally can't do -- an office tour, a face-to-face
    intro, physical equipment setup. Fed into the Job Buddy prompt so it
    can naturally mention the right person, and selectable when an
    employee explicitly requests a handoff. department_id NULL means
    company-wide (suggested to every employee); set means only suggested
    to that specific department's employees."""
    __tablename__ = "org_human_contacts"

    id = Column(Integer, primary_key=True)
    organization_id = Column(Integer, ForeignKey("organizations.id"), nullable=False)
    department_id = Column(Integer, ForeignKey("departments.id"), nullable=True)
    name = Column(String, nullable=False)
    email = Column(String, nullable=False)
    description = Column(String, default="")  # e.g. "Office tours & facilities"
    # Distinguishes the general contact pool (anyone can request a
    # handoff to any of them) from the mentor pool specifically, which
    # gets explicitly 1:1 assigned to individual employees via
    # MentorAssignment below, rather than just being suggested broadly.
    is_mentor = Column(Boolean, default=False, server_default="false")
    # Free-text expertise/background, e.g. "10 years in backend infra,
    # previously mentored 3 new grads" -- only meaningful when
    # is_mentor=True. This is the signal mentor_matcher.py scores
    # against; without it there's nothing for AI-assisted matching to
    # compare an employee's resume/goals to beyond a bare job title.
    # Kept as free text rather than structured skill tags since a
    # mentor writing "I'm good at helping people navigate ambiguity"
    # is more useful signal than picking from a fixed tag list, and is
    # less setup effort per mentor for the admin who enters it.
    mentor_bio = Column(Text, default="", server_default="")
    created_at = Column(DateTime, default=datetime.utcnow, server_default=func.now())


class CalendarConnection(Base):
    """A person's consent to let Riseply create calendar events on
    their behalf. Deliberately separate from login OAuth (see
    services/oauth.py) -- login exchanges a code once, reads identity,
    and discards the token; it never needs to be reusable later.
    Calendar access needs a token usable again days or weeks later to
    create/cancel events, so it's persisted here, encrypted (see
    services/calendar_encryption.py) rather than the plaintext
    infra-level-only protection everything else in this codebase
    currently relies on -- a real, reusable credential to someone's
    actual calendar warrants the stricter treatment.

    One person could in principle connect both providers; each gets
    its own row (see the unique constraint, scoped per-provider not
    globally per-user)."""
    __tablename__ = "calendar_connections"
    __table_args__ = (UniqueConstraint("user_id", "provider", name="uq_user_calendar_provider"),)

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    provider = Column(String, nullable=False)  # "microsoft" | "google"
    access_token = Column(Text, nullable=False)   # encrypted at rest
    refresh_token = Column(Text, nullable=False)  # encrypted at rest
    expires_at = Column(DateTime, nullable=False)
    connected_at = Column(DateTime, default=datetime.utcnow, server_default=func.now())


class CertificationRequirement(Base):
    """An org-defined required certification/training -- 'HIPAA
    Training', 'Fire Safety Certification' -- with an optional renewal
    cycle. Deliberately its own system, not a repurposing of
    OrgChecklistItem, even though the two look similar on paper: a
    checklist item is a one-time onboarding task ('set up your
    laptop'), while a certification requirement is fundamentally
    recurring compliance -- something that can EXPIRE and need doing
    again, which OrgChecklistItem's data model has no concept of at
    all. Mirrors OrgChecklistItem's department_id layering (NULL =
    company-wide, set = one department) and its optional `content`
    field for the same reason OrgChecklistItem has policy_content: some
    certifications are genuinely "read this exact text and
    acknowledge" (an in-app policy), others are "attest you completed
    something that happened elsewhere" (an in-person fire drill), and
    content being empty vs. populated is what distinguishes the two.

    renewal_period_days is nullable -- null means a one-time
    certification with no expiration ever; set means it expires that
    many days after completion and needs renewing."""
    __tablename__ = "certification_requirements"

    id = Column(Integer, primary_key=True)
    organization_id = Column(Integer, ForeignKey("organizations.id"), nullable=False)
    department_id = Column(Integer, ForeignKey("departments.id"), nullable=True)
    name = Column(String, nullable=False)
    description = Column(String, default="")
    content = Column(Text, nullable=True)
    renewal_period_days = Column(Integer, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, server_default=func.now())


class EmployeeCertification(Base):
    """One employee's completion record for one CertificationRequirement.
    Same historical-snapshot discipline as ChecklistCompletion's
    policy_content_snapshot, for the exact same reason -- if the org
    edits the requirement's content later, this record still shows
    precisely what this employee actually acknowledged at the time,
    not whatever the requirement currently says.

    expires_at is computed and stored at completion time (completed_at
    + the requirement's renewal_period_days AT THAT MOMENT), not
    computed live from the requirement's current renewal_period_days --
    if an org later changes how often a certification needs renewing,
    that shouldn't retroactively change when someone's ALREADY-completed
    certification is considered to expire. Null when the requirement
    had no renewal_period_days set at completion time (a one-time cert).

    verified_by_user_id/verified_at are null until an admin actually
    reviews and confirms it -- self-attesting completion and being
    admin-verified are deliberately two different states, not
    collapsed into one boolean, since "the employee says they did it"
    and "an admin confirmed it" carry different weight for an actual
    compliance record."""
    __tablename__ = "employee_certifications"
    __table_args__ = (UniqueConstraint("application_id", "requirement_id", "completed_at", name="uq_app_requirement_completion"),)

    id = Column(Integer, primary_key=True)
    application_id = Column(Integer, ForeignKey("applications.id"), nullable=False)
    requirement_id = Column(Integer, ForeignKey("certification_requirements.id"), nullable=False)
    content_snapshot = Column(Text, nullable=True)
    completed_at = Column(DateTime, default=datetime.utcnow, server_default=func.now())
    expires_at = Column(DateTime, nullable=True)
    verified_by_user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    verified_at = Column(DateTime, nullable=True)
    # Reminder-guard pattern already established for MentorAssignment's
    # own reminder_last_sent_at -- prevents re-notifying every single
    # day once a certification is approaching or past expiration.
    reminder_last_sent_at = Column(DateTime, nullable=True)


class MentorMeetingSchedule(Base):
    """An UPCOMING mentor-mentee meeting -- distinct from
    MentorMeetingLog, which is always retrospective (a record of
    something that already happened). Kept as its own table rather
    than overloading MentorMeetingLog with a dual past/future meaning:
    the two have genuinely different required fields (a schedule needs
    a time and duration; a log needs notes/a rating) and different
    lifecycles (a schedule can be cancelled; a log, once written,
    generally shouldn't be retroactively un-happened).

    When the scheduled time passes, the UI prompts whoever scheduled
    it to log how it went, pre-filling MentorMeetingLog's form with
    this row's date -- deliberately NOT auto-created as a log, since a
    meeting could get cancelled or rescheduled and auto-logging it as
    if it definitely happened would create a false record."""
    __tablename__ = "mentor_meeting_schedules"

    id = Column(Integer, primary_key=True)
    mentor_assignment_id = Column(Integer, ForeignKey("mentor_assignments.id"), nullable=False)
    scheduled_by_user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    scheduled_at = Column(DateTime, nullable=False)
    duration_minutes = Column(Integer, default=30, server_default="30")
    # Set only if a calendar connection existed at creation time and
    # the provider's event-creation call actually succeeded -- a
    # schedule is still valid and useful even with neither field set
    # (no connected calendar just means no auto-sent invite, not that
    # the meeting itself failed to get scheduled).
    calendar_event_id = Column(String, nullable=True)
    calendar_provider = Column(String, nullable=True)
    # Whose CalendarConnection actually created the event -- needed at
    # cancellation time to know which token to use. Not necessarily
    # scheduled_by_user_id: if the person scheduling doesn't have a
    # calendar connected but the OTHER party in the pairing does, the
    # event is created on THEIR calendar instead (Graph's /me/events
    # still invites the scheduler as an attendee either way) rather
    # than skipping the invite entirely just because the scheduler
    # personally isn't connected.
    calendar_connection_user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    cancelled_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, server_default=func.now())


class InternalJobPosting(Base):
    """An org-managed opening at THAT SAME organization -- internal
    mobility, not external job discovery. Deliberately its own thing,
    not a repurposing of the existing Job model: Job rows are
    discovered from external sources (Greenhouse, Adzuna, etc.) into
    one shared, cross-org pool, matched by AI scoring against a
    resume, and applied to via the external submission flow. An
    internal posting is admin-authored, org-scoped from the start (no
    shared pool, no discovery, no AI matching in this first pass), and
    applying to one is fundamentally a different, lighter action --
    expressing interest with your resume already on file, not
    generating a tailored resume for an outside company."""
    __tablename__ = "internal_job_postings"

    id = Column(Integer, primary_key=True)
    organization_id = Column(Integer, ForeignKey("organizations.id"), nullable=False)
    title = Column(String, nullable=False)
    department_id = Column(Integer, ForeignKey("departments.id"), nullable=True)
    description = Column(Text, default="", server_default="")
    created_by_user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow, server_default=func.now())
    closed_at = Column(DateTime, nullable=True)


class InternalJobApplication(Base):
    """One employee expressing interest in an internal posting -- uses
    their resume already on file (User.resume_text) rather than a
    fresh upload or a tailored version, since applying internally
    isn't competing against a stranger's ATS; whoever reviews it
    already has access to more context than an external resume alone
    would give them anyway. One application per person per posting
    (see the unique constraint) -- resubmitting isn't a supported
    concept here, unlike external applications which can be
    re-tailored and resubmitted freely."""
    __tablename__ = "internal_job_applications"
    __table_args__ = (UniqueConstraint("posting_id", "applicant_user_id", name="uq_internal_posting_applicant"),)

    id = Column(Integer, primary_key=True)
    posting_id = Column(Integer, ForeignKey("internal_job_postings.id"), nullable=False)
    applicant_user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    note = Column(Text, default="", server_default="")
    submitted_at = Column(DateTime, default=datetime.utcnow, server_default=func.now())
    # "approved" by default -- preserves the original friction-free
    # behavior for orgs that never turn on
    # require_manager_approval_for_internal_jobs. Only ever becomes
    # "pending_approval" at creation time when that org setting is on
    # AND the applicant has a manager on file to route it to; "declined"
    # only reachable via a manager's explicit decision, never a default.
    status = Column(String, default="approved", server_default="approved")
    decided_by_user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    decided_at = Column(DateTime, nullable=True)
    decline_reason = Column(Text, default="", server_default="")


class PulseCheckIn(Base):
    """A short, periodic 'how's it going' prompt for an active
    employee -- deliberately distinct from MentorRetrospective (which
    is tied to one specific pairing ending) and from
    MentorMeetingLog.feedback_note (tied to one specific meeting).
    This is a general, ongoing temperature check on the whole
    onboarding/mentoring experience, sent on a recurring cadence
    regardless of whether someone has a mentor assigned at all.

    sentiment is a simple three-way categorical ("great" | "okay" |
    "struggling"), not a free-form scale -- easy for an employee to
    answer in two seconds, and easy to aggregate honestly (a percentage
    of a small fixed set of buckets, not an average of a continuous
    scale that implies more precision than a mood check actually has).

    comment is intentionally private -- visible only to the employee
    who wrote it, NEVER surfaced to an admin, individually or in
    aggregate. Only sentiment rolls up into reporting, same "counts
    and rates, never the actual words" principle used everywhere else
    in this codebase's admin-facing analytics. sentiment itself is
    aggregate-only too (a percentage breakdown), never shown per-person
    -- see the pulse-summary endpoint's own docstring for the
    minimum-respondent threshold that enforces this in practice."""
    __tablename__ = "pulse_checkins"

    id = Column(Integer, primary_key=True)
    application_id = Column(Integer, ForeignKey("applications.id"), nullable=False)
    sent_at = Column(DateTime, default=datetime.utcnow, server_default=func.now())
    responded_at = Column(DateTime, nullable=True)
    sentiment = Column(String, nullable=True)  # null until responded
    comment = Column(Text, default="", server_default="")
    reminder_last_sent_at = Column(DateTime, nullable=True)


class MentorAssignment(Base):
    """Pairs one employee (via their org-linked Application) with one
    mentor (an OrgHumanContact row with is_mentor=True). Deliberately
    reuses OrgHumanContact/HandoffRequest wholesale rather than
    building parallel infrastructure -- a mentor IS a human contact,
    just one that's been explicitly 1:1 assigned instead of left in
    the general pool anyone can reach out to. 'Request an intro' from
    an assigned mentor uses the exact same HandoffRequest flow already
    built for the general contact list (a note the employee wrote,
    never their chat history).

    One row per application (see the unique constraint) -- reassigning
    to a different mentor UPDATES this same row's contact_id rather
    than creating a new one (see assign_mentor in routers/org_buddy.py).
    That means ended_at/end_reason reflect the CURRENT pairing's
    status, not a full history of every past mentor this employee has
    had; assign_mentor resets ended_at to None on reassignment so a
    fresh pairing always starts active. A MentorRetrospective from a
    prior, since-reassigned pairing stays in the database (linked by
    mentor_assignment_id) but is no longer meaningfully "about" the
    current contact_id -- acceptable today only because the analytics
    this feeds are org-wide aggregates, not a per-mentor performance
    breakdown; that would need this table restructured to preserve
    full history first."""
    __tablename__ = "mentor_assignments"
    __table_args__ = (UniqueConstraint("application_id", name="uq_application_mentor"),)

    id = Column(Integer, primary_key=True)
    application_id = Column(Integer, ForeignKey("applications.id"), nullable=False)
    contact_id = Column(Integer, ForeignKey("org_human_contacts.id"), nullable=False)
    assigned_at = Column(DateTime, default=datetime.utcnow, server_default=func.now())
    # reminder_last_sent_at tracks the mentorship check-in nudge
    # (see mentor_reminders.py), separate from any other reminder
    # system in the app -- guards against re-notifying every single
    # day once a pairing has gone quiet, the same guard pattern
    # ChecklistItem/LessonDelivery reminders already use elsewhere.
    reminder_last_sent_at = Column(DateTime, nullable=True)
    # Set by an admin via POST .../end -- gates whether a retrospective
    # can be submitted (see MentorRetrospective below). Deliberately
    # NOT auto-set by anything (e.g. inactivity) -- ending a real
    # relationship should be a deliberate action, not an inferred one.
    ended_at = Column(DateTime, nullable=True)
    end_reason = Column(String, default="", server_default="")


class MentorRetrospective(Base):
    """One employee's end-of-pairing reflection: what worked, what
    didn't, and whether they'd recommend this mentor to others. Only
    submittable once the pairing has been marked ended (see
    ended_at above) -- a retrospective is inherently about a
    CONCLUDED relationship, not an ongoing one.

    Employee-submitted only (not the mentor) -- same reasoning as
    MentorMeetingLog.feedback_note being employee-owned: this is the
    employee's own honest assessment, and we want candor over the
    mentor being able to see or react to it.

    what_worked/what_didnt_work are intentionally private -- visible
    only to the employee who wrote them, never to the admin or the
    mentor -- same privacy boundary as meeting feedback_note. Only
    would_recommend_mentor (a plain boolean) rolls up into aggregate
    analytics, the same "counts and rates, never the actual words"
    principle used everywhere else in Org Buddy's reporting."""
    __tablename__ = "mentor_retrospectives"
    __table_args__ = (UniqueConstraint("mentor_assignment_id", name="uq_mentor_assignment_retrospective"),)

    id = Column(Integer, primary_key=True)
    mentor_assignment_id = Column(Integer, ForeignKey("mentor_assignments.id"), nullable=False)
    what_worked = Column(Text, default="", server_default="")
    what_didnt_work = Column(Text, default="", server_default="")
    would_recommend_mentor = Column(Boolean, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, server_default=func.now())


class MentorMeetingLog(Base):
    """One logged meeting between a mentor and mentee, tied to the
    MentorAssignment (not directly to the employee or mentor) since a
    log entry only makes sense in the context of a specific pairing --
    if the mentor is ever reassigned, old logs stay attached to the
    original pairing they actually happened under, not silently
    reattributed to whoever replaces that mentor.

    rating/feedback_note are OPTIONAL and employee-submitted after the
    fact -- a mentor logging that a meeting happened doesn't require
    the employee to have rated it, and the two are recorded separately
    so a missing rating doesn't block the meeting record itself from
    counting toward participation stats.

    Aggregated into org_analytics as counts/averages only, never
    surfaced per-entry to admins -- same privacy boundary as chat
    content and CareerGoal: what was discussed is the pair's own
    business, only that meetings are happening (and roughly how
    they're rated) is fair game for program-health reporting.

    Strictly 1:1-pairing-scoped -- see MentorshipMeetingLog below for
    the parallel, deliberately SEPARATE table used by group/reciprocal
    relationships (MentorshipRelationship). Extending this table with
    a nullable relationship_id instead was considered and rejected: it
    would mean touching every existing query already filtering by
    mentor_assignment_id (list, PDF export, analytics, several routers)
    just to make room for a second, structurally different use case.
    A separate table costs some duplication but touches zero already-
    working, already-tested 1:1 code -- the same "additive, not a
    migration" reasoning MentorshipRelationship itself uses relative
    to MentorAssignment."""
    __tablename__ = "mentor_meeting_logs"

    id = Column(Integer, primary_key=True)
    mentor_assignment_id = Column(Integer, ForeignKey("mentor_assignments.id"), nullable=False)
    logged_by_user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    meeting_date = Column(Date, nullable=False)
    notes = Column(Text, default="", server_default="")
    rating = Column(Integer, nullable=True)  # 1-5, optional, employee-submitted
    feedback_note = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.utcnow, server_default=func.now())


class MentorshipRelationship(Base):
    """Generalized beyond MentorAssignment's strict 1:1 shape -- covers
    group (many mentees, one or more mentors) and reciprocal (peers,
    no hierarchy) mentoring. Deliberately NOT used for the existing
    1:1 case -- MentorAssignment stays exactly as it was, avoiding any
    migration of live pairing data. An org can have 1:1, group, and
    reciprocal relationships all active simultaneously; they're
    independent, coexisting systems, not a replacement for each other.

    No mentor_bio-style AI matching for group/reciprocal in this first
    pass -- an admin builds the group/pair manually via participants
    below. AI-assisted suggestion (mirroring mentor_matcher.py's
    1:1 approach) is a reasonable fast-follow, not attempted here."""
    __tablename__ = "mentorship_relationships"

    id = Column(Integer, primary_key=True)
    organization_id = Column(Integer, ForeignKey("organizations.id"), nullable=False)
    relationship_type = Column(String, nullable=False)  # "group" | "reciprocal"
    name = Column(String, default="")  # e.g. "New Grad Nurse Cohort — Fall 2026"
    created_at = Column(DateTime, default=datetime.utcnow, server_default=func.now())
    ended_at = Column(DateTime, nullable=True)
    end_reason = Column(String, default="", server_default="")


class MentorshipParticipant(Base):
    """Join table -- who's in a MentorshipRelationship and what role
    they hold. role="peer" for reciprocal (symmetric, no hierarchy --
    both participants are simply "peer", neither is "the mentor");
    role="mentor"/"mentee" for group, where a group can have more than
    one of either (e.g. two co-mentors, five mentees)."""
    __tablename__ = "mentorship_participants"
    __table_args__ = (UniqueConstraint("relationship_id", "application_id", name="uq_relationship_participant"),)

    id = Column(Integer, primary_key=True)
    relationship_id = Column(Integer, ForeignKey("mentorship_relationships.id"), nullable=False)
    application_id = Column(Integer, ForeignKey("applications.id"), nullable=False)
    role = Column(String, nullable=False)  # "mentor" | "mentee" | "peer"
    added_at = Column(DateTime, default=datetime.utcnow, server_default=func.now())


class MentorshipMeetingLog(Base):
    """The group/reciprocal counterpart to MentorMeetingLog -- see that
    model's docstring for why this is a genuinely separate table
    rather than a shared one with a nullable foreign key. Deliberately
    missing feedback_note/rating in this first pass (unlike
    MentorMeetingLog) -- per-participant feedback on a group meeting
    raises design questions 1:1 doesn't have (whose rating represents
    the group? does everyone rate, or just mentees?) that are worth
    answering deliberately rather than guessing under demo deadline
    pressure. Basic meeting logging (that it happened, when, notes)
    ships now; structured feedback is a scoped fast-follow."""
    __tablename__ = "mentorship_meeting_logs"

    id = Column(Integer, primary_key=True)
    relationship_id = Column(Integer, ForeignKey("mentorship_relationships.id"), nullable=False)
    logged_by_user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    meeting_date = Column(Date, nullable=False)
    notes = Column(Text, default="", server_default="")
    created_at = Column(DateTime, default=datetime.utcnow, server_default=func.now())


class CareerGoal(Base):
    """A short-term growth goal the employee set for themselves via Job
    Buddy -- persisted so ongoing guidance can be grounded in what THIS
    specific person said they want to work on, instead of starting
    fresh every conversation. This is the AI-mentorship half of the
    feature; MentorAssignment above is the human-pairing half.

    Employee-owned and employee-visible only. Deliberately NOT surfaced
    in org admin analytics -- unlike checklist/lesson data (enrollment
    and progress signals, fair game for aggregate reporting), a
    person's stated career goals are personal content, same privacy
    boundary as their Job Buddy chat itself."""
    __tablename__ = "career_goals"

    id = Column(Integer, primary_key=True)
    application_id = Column(Integer, ForeignKey("applications.id"), nullable=False)
    goal_text = Column(String, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow, server_default=func.now())
    achieved_at = Column(DateTime, nullable=True)


class OrgChecklistItem(Base):
    """A checklist item template an admin (or department admin, for
    their own department) has defined -- e.g. 'Set up your laptop',
    'Complete expense system training'. department_id NULL means
    company-wide (every employee gets it); set means only that
    department's employees get it, same layering as content/contacts.

    policy_content, if set, turns this into a policy-acknowledgment item
    rather than a plain task -- the employee must actually read this
    text before an explicit acknowledgment (not a bare checkbox) marks
    it complete. Used for things like a Code of Ethics or anti-
    harassment policy where the organization needs a real record of
    what was agreed to, not just that a box got checked."""
    __tablename__ = "org_checklist_items"

    id = Column(Integer, primary_key=True)
    organization_id = Column(Integer, ForeignKey("organizations.id"), nullable=False)
    department_id = Column(Integer, ForeignKey("departments.id"), nullable=True)
    title = Column(String, nullable=False)
    description = Column(String, default="")
    policy_content = Column(Text, nullable=True)
    media_url = Column(String, default="", server_default="")
    order = Column(Integer, default=0, server_default="0")
    created_at = Column(DateTime, default=datetime.utcnow, server_default=func.now())


class ChecklistCompletion(Base):
    """Tracks one employee's completion of one checklist item.
    Enrollment/progress data, not conversation content -- same category
    as roster 'joined' status, safe for admin visibility.

    policy_content_snapshot captures the EXACT text of the policy at the
    moment of acknowledgment, independent of the live OrgChecklistItem --
    this is what makes it a real compliance record: if the org edits the
    policy later, this employee's acknowledgment still shows precisely
    what they agreed to, not whatever the policy currently says."""
    __tablename__ = "checklist_completions"
    __table_args__ = (UniqueConstraint("application_id", "checklist_item_id", name="uq_app_checklist_item"),)

    id = Column(Integer, primary_key=True)
    application_id = Column(Integer, ForeignKey("applications.id"), nullable=False)
    checklist_item_id = Column(Integer, ForeignKey("org_checklist_items.id"), nullable=False)
    policy_content_snapshot = Column(Text, nullable=True)
    completed_at = Column(DateTime, default=datetime.utcnow, server_default=func.now())


class HandoffRequest(Base):
    """An employee-initiated request to connect with a real human contact.
    Deliberately carries ONLY what the employee themselves wrote in
    `note` -- never their Job Buddy chat history. This is what keeps the
    handoff consistent with the privacy model: the employee controls
    exactly what leaves their private conversation, nothing is
    auto-summarized or silently forwarded on their behalf."""
    __tablename__ = "handoff_requests"

    id = Column(Integer, primary_key=True)
    application_id = Column(Integer, ForeignKey("applications.id"), nullable=False)
    organization_id = Column(Integer, ForeignKey("organizations.id"), nullable=False)
    contact_id = Column(Integer, ForeignKey("org_human_contacts.id"), nullable=False)
    note = Column(Text, default="")
    created_at = Column(DateTime, default=datetime.utcnow, server_default=func.now())


class KnowledgeBaseArticle(Base):
    """Riseply-wide help content (not org-specific -- see
    OrganizationBuddyContent for that). Admin-curated, and the ONLY
    source the KB assistant is allowed to answer from -- deliberately
    never lets the model answer from general knowledge about how
    similar products typically work, since that could be confidently
    wrong about Riseply's actual pricing, privacy behavior, or feature
    details."""
    __tablename__ = "kb_articles"

    id = Column(Integer, primary_key=True)
    category = Column(String, default="General")
    title = Column(String, nullable=False)
    content = Column(Text, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow, server_default=func.now())
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow, server_default=func.now())


class OrgQALog(Base):
    """One instant Q&A exchange between an employee and the org's
    content-scoped assistant ('Ghost Onboarder'). Kept as a log, not
    ephemeral, so an org admin can see what new hires are actually
    asking -- the same signal a human HR team builds from watching
    their inbox, and a direct pointer to gaps worth filling in their
    uploaded content. Answer text only, never the employee's private
    Job Buddy conversation -- this is a separate, narrower feature."""
    __tablename__ = "org_qa_logs"

    id = Column(Integer, primary_key=True)
    organization_id = Column(Integer, ForeignKey("organizations.id"), nullable=False)
    application_id = Column(Integer, ForeignKey("applications.id"), nullable=False)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    question = Column(Text, default="")
    answer = Column(Text, default="")
    # False means nothing in the org's uploaded content matched -- the
    # answer told the employee that plainly rather than guessing. A
    # cluster of these is a strong signal for what to add to the KB.
    matched_content = Column(Boolean, default=False, server_default="false")
    created_at = Column(DateTime, default=datetime.utcnow, server_default=func.now())


class OrgLesson(Base):
    """An admin-authored micro-lesson template for the spaced-repetition
    'Culture Bot' -- delivered day_offset days after an employee's
    application record was created (their join date, for org-linked
    applications). department_id NULL means company-wide, same layering
    as checklist items and content. quiz_question/quiz_answer are
    optional and deliberately simple: a short free-text prompt graded
    by case-insensitive substring match, not an LLM -- no ambiguity
    about why an answer was marked right or wrong."""
    __tablename__ = "org_lessons"

    id = Column(Integer, primary_key=True)
    organization_id = Column(Integer, ForeignKey("organizations.id"), nullable=False)
    department_id = Column(Integer, ForeignKey("departments.id"), nullable=True)
    day_offset = Column(Integer, nullable=False)
    title = Column(String, nullable=False)
    content = Column(Text, nullable=False)
    quiz_question = Column(String, default="", server_default="")
    quiz_answer = Column(String, default="", server_default="")
    # Optional link to an already-hosted image/video/document (a
    # welcome video, a handbook PDF on Drive, etc.) -- URL only, never
    # a real upload: there's no object storage set up anywhere in this
    # codebase, and storing images/video as Postgres BLOBs (the
    # pattern used for tailored resumes, which are small Word docs)
    # would be genuinely bad practice at video-file sizes. Rendering is
    # deliberately conservative: only a small allowlist of known video
    # providers (YouTube/Vimeo/Loom) get an actual iframe embed, built
    # from a backend-extracted video ID rather than trusting a raw
    # user-supplied embed URL; everything else renders as a plain,
    # noopener-safe link. The backend never fetches this URL itself
    # (no SSRF surface) -- the browser loads it directly, and only
    # http/https schemes are accepted, validated server-side.
    media_url = Column(String, default="", server_default="")
    order = Column(Integer, default=0, server_default="0")
    created_at = Column(DateTime, default=datetime.utcnow, server_default=func.now())


class LessonDelivery(Base):
    """One lesson actually sent to one employee. The unique constraint is
    what makes delivery idempotent -- the daily delivery run can be
    triggered more than once on the same day (retry, manual re-run)
    without double-sending, since it always checks for an existing row
    first."""
    __tablename__ = "lesson_deliveries"
    __table_args__ = (UniqueConstraint("application_id", "lesson_id", name="uq_app_lesson"),)

    id = Column(Integer, primary_key=True)
    application_id = Column(Integer, ForeignKey("applications.id"), nullable=False)
    lesson_id = Column(Integer, ForeignKey("org_lessons.id"), nullable=False)
    delivered_at = Column(DateTime, default=datetime.utcnow, server_default=func.now())
    quiz_response = Column(String, nullable=True)
    quiz_correct = Column(Boolean, nullable=True)
    reminder_sent_at = Column(DateTime, nullable=True)


class ScoredJob(Base):
    """Every job a user's matcher has actually evaluated, regardless of
    outcome (became an Application, was a near-miss, or just scored
    below threshold with nothing recorded). Application rows already
    exclude a job from future 'Find new matches' runs once it becomes
    a real match -- this is the missing other half: without it, a job
    that scored below threshold gets re-evaluated (and re-billed
    against the user's monthly match quota) on every single run,
    forever, since nothing ever marked it as already checked. That
    meant repeated runs mostly re-scored the same jobs near the front
    of the pool instead of making progress through the rest of it.

    Only written on a genuinely successful score (see
    pipeline_runner.run_matching_for_user) -- a job that errored out
    (e.g. a transient Claude API failure) is deliberately left
    unmarked so a later run retries it instead of silently
    blacklisting it over a one-off failure."""
    __tablename__ = "scored_jobs"
    __table_args__ = (UniqueConstraint("user_id", "job_id", name="uq_user_job_scored"),)

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    job_id = Column(Integer, ForeignKey("jobs.id"), nullable=False)
    scored_at = Column(DateTime, default=datetime.utcnow, server_default=func.now())


class CareerPathPlan(Base):
    """A saved career path plan (services/career_path.py): staged route from
    the person's resume to a target role. `data` is the validated JSON plan;
    `resume_hash` lets the same request be served free while the resume is
    unchanged."""
    __tablename__ = "career_path_plans"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    target_role = Column(String, nullable=False)
    resume_hash = Column(String, default="")
    months = Column(Integer, default=12)
    hours_per_week = Column(Integer, default=5)
    data = Column(Text, default="{}")
    created_at = Column(DateTime, default=datetime.utcnow, server_default=func.now())


class VideoSearchCache(Base):
    """A month's memory of one video search (services/videos.py), so popular
    topics don't spend YouTube API quota twice."""
    __tablename__ = "video_search_cache"

    id = Column(Integer, primary_key=True)
    query_key = Column(String, nullable=False, unique=True, index=True)
    data = Column(Text, default="[]")
    created_at = Column(DateTime, default=datetime.utcnow, server_default=func.now())


class SkillGapReport(Base):
    """A saved skill-gap analysis: the person's resume against a target role
    and the real job listings we have for it. Stored so reopening the page
    (or analysing the same role + resume again within a week) costs nothing.
    `data` is the validated JSON report; `resume_hash` ties it to the resume
    text it was computed from, so editing the resume invalidates the cache."""
    __tablename__ = "skill_gap_reports"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    target_role = Column(String, nullable=False)
    resume_hash = Column(String, default="")
    jobs_used = Column(Integer, default=0)
    data = Column(Text, default="{}")
    created_at = Column(DateTime, default=datetime.utcnow, server_default=func.now())


class NearMissResult(Base):
    """The 'Closest this run' near-misses from the LAST run that didn't
    produce a real match -- a snapshot of 'what came closest last
    time', not a growing history. All existing rows for a user get
    replaced every time run_matching_for_user() computes a fresh
    near-miss list (see its use in pipeline_runner.py).

    Before this model existed, near-misses only ever lived in the
    frontend's React state, populated directly from the one-time
    POST /pipeline/match response -- an ordinary page refresh silently
    erased them, even though a real Application from that same run
    would have survived (because Applications DO persist to the
    database). This closes that gap the same way: mirrors
    Application's shape (job_id FK + a score/reason/matched_profile
    snapshot, with title/company/url/salary fetched via the Job
    relationship at display time) rather than duplicating those
    fields here.
    """
    __tablename__ = "near_miss_results"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    job_id = Column(Integer, ForeignKey("jobs.id"), nullable=False)

    score = Column(Integer, default=0)
    reason = Column(Text, default="")
    matched_profile = Column(String, default="")
    # True when this result only surfaced via run_matching_for_user's
    # location-fallback pass (see matcher.best_profile_match's
    # ignore_location option) -- lets the frontend keep showing the
    # same "Outside your preferred location" label after a page
    # refresh that it showed in the original POST response.
    location_mismatch = Column(Boolean, default=False)

    created_at = Column(DateTime, default=datetime.utcnow, server_default=func.now())

    job = relationship("Job")


class ScheduledRunLog(Base):
    """Tracks a single execution of a backend-heavy job (the
    /internal/scheduled-run discovery+matching batch, and now also the
    interactive "Find new matches" button's discovery step -- see
    run_type below) that's kicked off via FastAPI's BackgroundTasks
    rather than run inline in the request/response cycle.

    Exists because moving that work to a background task means the
    triggering request can no longer tell success from failure just
    from its own HTTP response -- it gets back a 202 the instant the
    task is *queued*, not when it's *done*. This table is what a
    poller (GitHub Actions for the scheduled run, the dashboard's own
    browser JS for interactive discovery) checks via
    GET .../{id} to find out how it actually went, and what a human
    can check after the fact without digging through Render logs.

    run_type distinguishes which job this is: "scheduled_run" for the
    nightly batch, "interactive_discover" for a single user's "Find
    new matches" click triggering discovery. One table, not one per
    job type -- the interactive case needed this exact same
    background+poll treatment for the same underlying reason: run_
    discovery makes dozens of sequential external HTTP calls
    (Greenhouse per-company, Lever, RSS, RemoteOK, Arbeitnow, Adzuna,
    USAJobs), easily exceeding the platform's request timeout when run
    inline -- which is what caused a real production 502 (misleadingly
    reported by the browser as a CORS failure, since Render's own
    timeout/error page doesn't carry the CORS headers FastAPI's own
    middleware would have added to a real response).
    """
    __tablename__ = "scheduled_run_logs"

    id = Column(Integer, primary_key=True)
    run_type = Column(String, nullable=False)  # "scheduled_run" (room to grow)
    status = Column(String, nullable=False, default="running", server_default="running")  # running | success | failed
    result_json = Column(Text, nullable=True)  # JSON summary, set on success
    error = Column(Text, nullable=True)  # str(exception), set on failure
    started_at = Column(DateTime, default=datetime.utcnow, server_default=func.now())
    finished_at = Column(DateTime, nullable=True)
    # Who started it, for per-user runs ("interactive_match"). Lets
    # POST /pipeline/match refuse a second search while one is already
    # running for the same person. NULL for runs with no single owner.
    user_id = Column(Integer, nullable=True)


class FailureLog(Base):
    """Logged whenever a metered Claude API call fails (i.e. whenever
    usage.decrement() is called to refund a failed attempt). This is a
    real signal, not a synthetic one -- it only fires at the exact points
    where a paid call genuinely failed."""
    __tablename__ = "failure_logs"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=True)
    action = Column(String, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow, server_default=func.now())


class UsageLog(Base):
    """Tracks API-cost actions per user per calendar month, so free-tier
    limits can be enforced before an expensive Claude call is made."""
    __tablename__ = "usage_logs"
    __table_args__ = (UniqueConstraint("user_id", "period", "action", name="uq_user_period_action"),)

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False)
    period = Column(String, nullable=False)   # "YYYY-MM"
    action = Column(String, nullable=False)   # "match" | "tailor_resume"
    count = Column(Integer, default=0)


class Feedback(Base):
    """In-product feedback. Two kinds share one table so Admin reads one list:
    "general" (the Give feedback button: a 1-5 rating, a type and a comment,
    plus the page it was sent from) and "coach_reply" (thumbs up/down on one
    Career Coach reply, with an optional note). A person has at most one
    thumbs per reply; changing their mind updates it."""
    __tablename__ = "feedback"
    __table_args__ = (UniqueConstraint("user_id", "message_id", name="uq_feedback_user_message"),)

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)

    kind = Column(String, nullable=False, default="general", server_default="general")  # general | coach_reply
    rating = Column(Integer, nullable=True)        # 1-5, general only
    helpful = Column(Boolean, nullable=True)       # thumbs, coach_reply only
    category = Column(String, default="", server_default="")   # idea | problem | praise | ""
    message = Column(Text, default="", server_default="")
    page = Column(String, default="", server_default="")

    session_id = Column(Integer, nullable=True)    # coach_reply: the Career Coach session
    message_id = Column(Integer, nullable=True)    # coach_reply: the rated reply

    status = Column(String, default="new", server_default="new")   # new | reviewed
    created_at = Column(DateTime, default=datetime.utcnow, server_default=func.now())


class EmailLog(Base):
    """One row per email the app tried to send, so "why didn't I get the
    email?" can be answered from Admin instead of from the server log. Holds
    who it went to and what happened, never the message body. Rows older than
    30 days are pruned as new ones are written."""
    __tablename__ = "email_log"

    id = Column(Integer, primary_key=True)
    kind = Column(String, default="other")       # new_match | digest | welcome | password_reset | submitted | test | other
    to_addr = Column(String, default="")
    subject = Column(String, default="")
    # sent | failed | skipped (email isn't configured on the server)
    status = Column(String, default="sent", index=True)
    error = Column(Text, default="")
    created_at = Column(DateTime, default=datetime.utcnow, index=True)


class TaskGuide(Base):
    """A guide for one assigned task (services/task_guide.py): the task as the
    person pasted it, the validated JSON plan, and which steps they ticked off."""
    __tablename__ = "task_guides"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    title = Column(String, default="")
    task_text = Column(Text, default="")
    role = Column(String, default="")
    level = Column(String, default="some_experience")
    data = Column(Text, default="{}")
    done = Column(Text, default="[]")  # JSON list of finished step ids
    review = Column(Text, default="", server_default="")  # the latest draft review (JSON), if any
    created_at = Column(DateTime, default=datetime.utcnow, server_default=func.now())
    updated_at = Column(DateTime, default=datetime.utcnow, server_default=func.now())


class CoachCourse(Base):
    """A short training course the Career Coach teaches (services/syllabus.py):
    the syllabus (JSON) and which modules the person has finished. Each module
    is taught in its own coach session (CareerCoachSession.course_id/module_id)."""
    __tablename__ = "coach_courses"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    target_role = Column(String, nullable=False)
    topic = Column(String, default="")
    title = Column(String, default="")
    data = Column(Text, default="{}")
    done = Column(Text, default="[]")  # JSON list of finished module ids
    folder_id = Column(Integer, nullable=True)  # study folder the recaps are filed in
    archived_at = Column(DateTime, nullable=True)  # set when the person archives the course
    created_at = Column(DateTime, default=datetime.utcnow, server_default=func.now())


class CareerProgram(Base):
    """A pivot program (services/program.py): a bootcamp-style roadmap from zero
    to a job in a new field. `data` is the roadmap (phases); `state` is what the
    person has done outside the courses (projects, certifications, the job-ready
    checklist, job-search status). Each learning phase's course is a CoachCourse,
    recorded in state["courses"] once built."""
    __tablename__ = "career_programs"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    target_role = Column(String, nullable=False)
    background = Column(String, default="", server_default="")
    hours_per_week = Column(Integer, default=6, server_default="6")
    data = Column(Text, default="{}")
    state = Column(Text, default="{}")
    created_at = Column(DateTime, default=datetime.utcnow, server_default=func.now())


class ExamPrep(Base):
    """A certification or board exam the person is studying for (services/exam_prep.py):
    the domain outline (JSON), as written by the model from general knowledge."""
    __tablename__ = "exam_preps"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    exam_name = Column(String, nullable=False)
    outline = Column(Text, default="{}")
    exam_date = Column(String, default="")          # YYYY-MM-DD, optional
    hours_per_week = Column(Integer, default=0)
    created_at = Column(DateTime, default=datetime.utcnow, server_default=func.now())


class ExamQuestion(Base):
    """One practice question, kept so missed ones can come back (spaced review)
    and so a mock exam can reuse questions instead of paying for new ones."""
    __tablename__ = "exam_questions"

    id = Column(Integer, primary_key=True)
    exam_id = Column(Integer, ForeignKey("exam_preps.id"), nullable=False, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    domain_id = Column(String, nullable=False)
    topic = Column(String, default="")
    stem = Column(Text, nullable=False)
    options = Column(Text, nullable=False)          # JSON list of 4
    correct = Column(Integer, nullable=False)
    explanation = Column(Text, default="")
    times_seen = Column(Integer, default=0)
    times_wrong = Column(Integer, default=0)
    box = Column(Integer, default=0)                # spaced-review box
    due_at = Column(DateTime, nullable=True)        # None = never answered yet
    created_at = Column(DateTime, default=datetime.utcnow, server_default=func.now())


class ExamAttempt(Base):
    """A practice set, a mock exam or a review round, and how it went."""
    __tablename__ = "exam_attempts"

    id = Column(Integer, primary_key=True)
    exam_id = Column(Integer, ForeignKey("exam_preps.id"), nullable=False, index=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    kind = Column(String, default="practice")       # practice | mock | review
    domain_id = Column(String, default="")
    question_ids = Column(Text, default="[]")       # JSON list, in the order asked
    answers = Column(Text, default="{}")            # JSON {question id: chosen index}
    time_limit_min = Column(Integer, default=0)
    status = Column(String, default="in_progress")  # in_progress | finished
    score = Column(Integer, nullable=True)          # percent
    by_domain = Column(Text, default="{}")          # JSON {domain id: {correct, total}}
    started_at = Column(DateTime, default=datetime.utcnow, server_default=func.now())
    finished_at = Column(DateTime, nullable=True)


class AutofillProfile(Base):
    """One row per person: the structured details job applications ask for
    (services/autofill_profile.py). The JSON is validated on every write."""
    __tablename__ = "autofill_profiles"

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, unique=True, index=True)
    data = Column(Text, default="{}")
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class UnansweredQuestion(Base):
    """A question on an application form that Autofill had no answer for (the
    "Still for you" list). Kept per person so they can answer it once and have
    it filled next time, and counted across people so the product can learn
    which questions to support. Holds the question text only: never answers or
    anything typed into the form."""
    __tablename__ = "unanswered_questions"
    __table_args__ = (UniqueConstraint("user_id", "qkey", name="uq_unanswered_user_question"),)

    id = Column(Integer, primary_key=True)
    user_id = Column(Integer, ForeignKey("users.id"), nullable=False, index=True)
    question = Column(String, nullable=False)
    qkey = Column(String, nullable=False, index=True)  # normalized, for matching repeats
    host = Column(String, default="")
    times_seen = Column(Integer, default=1)
    status = Column(String, default="open")  # open | answered | dismissed
    first_seen = Column(DateTime, default=datetime.utcnow, server_default=func.now())
    last_seen = Column(DateTime, default=datetime.utcnow, server_default=func.now())
