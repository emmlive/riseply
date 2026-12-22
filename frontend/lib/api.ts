export const API_URL = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

export function getToken(): string | null {
  if (typeof window === "undefined") return null;
  return localStorage.getItem("token");
}

export function setToken(token: string) {
  localStorage.setItem("token", token);
}

export function clearToken() {
  localStorage.removeItem("token");
}

// A single global listener the dashboard layout registers itself with
// (see QuotaLimitModal) -- lets api() surface a 429 (quota/plan-limit
// reached) as a real, hard-to-miss modal from a single place, instead
// of every page needing its own quota-handling logic. Existing
// per-page inline error handling (setError, etc.) keeps working too --
// this is additive, not a replacement, since api() still throws the
// error either way.
let onQuotaLimit: ((message: string) => void) | null = null;

export function setQuotaLimitListener(fn: ((message: string) => void) | null) {
  onQuotaLimit = fn;
}

// Exported directly (not just used internally by api() below) because
// not every quota-reached signal is a 429 -- /pipeline/match
// deliberately returns 200 with usage_limit_reached: true in the body
// when it stops early mid-run, so it can still show whatever partial
// results it found rather than failing the whole request. Pages need
// a way to trigger the same modal for that case too.
export function showQuotaLimitModal(message: string) {
  onQuotaLimit?.(message);
}

export async function api<T = any>(
  path: string,
  options: RequestInit = {}
): Promise<T> {
  const token = getToken();
  const isFormData = options.body instanceof FormData;

  const headers: Record<string, string> = {
    ...(isFormData ? {} : { "Content-Type": "application/json" }),
    ...(options.headers as Record<string, string>),
  };
  if (token) headers["Authorization"] = `Bearer ${token}`;

  const res = await fetch(`${API_URL}${path}`, { ...options, headers });

  if (res.status === 401) {
    clearToken();
    if (typeof window !== "undefined") window.location.href = "/login";
    throw new Error("Not authenticated");
  }

  if (!res.ok) {
    let detail = res.statusText;
    try {
      const body = await res.json();
      detail = body.detail || detail;
    } catch {
      // response wasn't JSON — keep statusText
    }
    // The discount-code endpoints are rate limited (anti-guessing), and
    // their 429 means "slow down", not "plan limit reached" -- so no
    // upgrade modal for them; the Billing page words it itself.
    const isCodeEndpoint = path.startsWith("/billing/check-code") || path.startsWith("/billing/redeem-code");
    if (res.status === 429 && onQuotaLimit && !isCodeEndpoint) {
      onQuotaLimit(typeof detail === "string" ? detail : "You've reached your plan's limit for this.");
    }
    throw new Error(detail);
  }

  if (res.status === 204) return undefined as T;
  return res.json();
}

// --- Types matching backend schemas ---

export interface User {
  id: number;
  email: string;
  full_name: string;
  phone: string;
  location: string;
  linkedin_url: string;
  portfolio_url: string;
  notify_email: string;
  auto_submit: boolean;
  notification_preference: string;
  notification_min_score: number;
  alert_instant_min_score: number;
  alert_digest_hour: number;
  alert_timezone: string;
  autopilot_enabled: boolean;
  autopilot_min_score: number;
  autopilot_daily_cap: number;
  autopilot_available: boolean;
  notification_channel: string;
  sms_consent: boolean;
  resume_text: string;
  subscription_tier: string;
  subscription_status: string;
  is_admin: boolean;
  admin_role: string;
  bookmarklet_token: string;
  used_welcome_search: boolean;
  // Complimentary Pro access from a free-days discount code (ISO date).
  pro_until?: string | null;
  // True for an active subscription, a free-days code or an admin (the server's one rule for Pro).
  is_pro?: boolean;
}

export interface SavedResume {
  id: number;
  label: string;
  resume_text: string;
  is_default: boolean;
  created_at: string;
  file_name?: string;
}

export interface SearchProfile {
  id: number;
  name: string;
  titles: string[];
  locations: string[];
  seniority: string[];
  min_match_score: number;
  exclude_companies: string[];
  keywords_required: string[];
  keywords_excluded: string[];
  active: boolean;
  radius_miles?: number | null;
}

export interface Application {
  id: number;
  status: string;
  matched_profile: string;
  match_score: number;
  match_reason: string;
  fit_note?: string;
  tailored_resume_path: string;
  notes: string;
  created_at: string;
  submitted_at: string | null;
  status_updated_at?: string | null;
  job_title: string;
  job_company: string;
  job_location: string;
  job_url: string;
  organization_id: number | null;
  organization_logo_url: string;
  organization_accent_color: string;
  tailoring_rationale: string;
  tailoring_focus?: string;
  tailoring_resume_id?: number | null;
  has_tailored_resume_data: boolean;
  has_cover_letter?: boolean;
  salary_min: number | null;
  salary_max: number | null;
  salary_currency: string;
  salary_is_predicted: boolean;
  is_archived: boolean;
  archived_at: string | null;
  // false once the posting is known to be closed
  job_open?: boolean;
}

// Shared by both the Overview near-misses list and the Applications
// list -- same "do we actually have a number" + formatting logic the
// backend's notifier._format_salary() uses for emails, kept in sync by
// hand since this is TS/Python across two different runtimes.
export function formatSalary(job: {
  salary_min: number | null; salary_max: number | null;
  salary_currency: string; salary_is_predicted: boolean;
}): string {
  const { salary_min: lo, salary_max: hi, salary_currency, salary_is_predicted } = job;
  if (!lo && !hi) return "";
  const symbol = salary_currency === "USD" || !salary_currency ? "$" : `${salary_currency} `;
  const fmt = (n: number) => `${symbol}${Math.round(n).toLocaleString()}`;
  const range = lo && hi && lo !== hi ? `${fmt(lo)}–${fmt(hi)}` : fmt(hi || lo || 0);
  return salary_is_predicted ? `${range} (est.)` : range;
}

export interface Usage {
  tier: string;
  matches_used: number;
  matches_limit: number;
  tailored_resumes_used: number;
  tailored_resumes_limit: number;
  interview_preps_used: number;
  interview_preps_limit: number;
  onboarding_plans_used: number;
  onboarding_plans_limit: number;
  job_buddy_messages_used: number;
  job_buddy_messages_limit: number;
}

export interface InterviewPrep {
  id: number;
  application_id: number;
  brief: string;
  created_at: string;
}

export interface KeywordGaps {
  present: string[];
  missing: string[];
}

export interface Followup {
  message: string;
}

export interface OnboardingPlan {
  id: number;
  application_id: number;
  plan: string;
  created_at: string;
}

export interface Organization {
  id: number;
  name: string;
  join_code: string;
  created_at: string;
  is_sandbox: boolean;
  logo_url: string;
  accent_color: string;
  require_manager_approval_for_internal_jobs: boolean;
}

export interface OrgContent {
  id: number;
  title: string;
  content: string;
  department_id: number | null;
  media_url: string;
  category: string;
  created_at: string;
}

export interface OrgUsageStats {
  employees_joined: number;
  plans_generated: number;
  total_messages: number;
  avg_messages_per_employee: number;
}

export interface ChecklistItemStats {
  item_id: number;
  title: string;
  total_assigned: number;
  total_completed: number;
  completion_rate: number;
}

export interface LessonQuizStats {
  lesson_id: number;
  title: string;
  quiz_question: string;
  total_attempts: number;
  correct_count: number;
  correct_rate: number;
}

export interface QAGapStats {
  question: string;
  count: number;
}

export interface DepartmentStats {
  department_id: number | null;
  department_name: string;
  total_employees: number;
  completed_onboarding: number;
  completion_rate: number;
}

export interface MentorshipStats {
  total_pairings: number;
  employees_with_mentor_pct: number;
  total_meetings_logged: number;
  avg_meetings_per_pairing: number;
  avg_feedback_rating: number | null;
  pairings_ended: number;
  would_recommend_mentor_pct: number | null;
  total_group_relationships: number;
  total_reciprocal_relationships: number;
  total_relationship_meetings_logged: number;
}

export interface OrgAnalytics {
  total_employees: number;
  avg_days_to_complete_onboarding: number | null;
  checklist_items: ChecklistItemStats[];
  lesson_quizzes: LessonQuizStats[];
  qa_gaps: QAGapStats[];
  departments: DepartmentStats[];
  mentorship: MentorshipStats;
}

export interface OrgRosterEntry {
  id: number;
  email: string;
  title: string;
  tenure: string;
  department_id: number | null;
  manager_email: string;
  joined: boolean;
  created_at: string;
}

export interface OrgBilling {
  plan: string;
  subscription_status: string;
  included_seats: number;
  employees_joined: number;
  overage_seats: number;
  overage_cost_usd: number;
}

export interface OrgContact {
  id: number;
  name: string;
  email: string;
  description: string;
  department_id: number | null;
  is_mentor: boolean;
  mentor_bio: string;
  created_at: string;
}

export interface SuggestedMentor {
  contact_id: number;
  name: string;
  email: string;
  mentor_bio: string;
  score: number;
  reason: string;
}

export interface MentorMeetingLog {
  id: number;
  mentor_assignment_id: number;
  meeting_date: string;
  notes: string;
  rating: number | null;
  feedback_note: string | null;
  created_at: string;
}

export interface MentorMeetingSchedule {
  id: number;
  mentor_assignment_id: number;
  scheduled_at: string;
  duration_minutes: number;
  calendar_event_created: boolean;
  cancelled_at: string | null;
  created_at: string;
}

export interface CalendarConnection {
  provider: string;
  connected_at: string;
}

export interface MentorAssignment {
  id: number;
  contact_id: number;
  name: string;
  email: string;
  description: string;
  assigned_at: string;
  ended_at: string | null;
  end_reason: string;
}

export interface MentorRetrospective {
  id: number;
  mentor_assignment_id: number;
  what_worked: string;
  what_didnt_work: string;
  would_recommend_mentor: boolean | null;
  created_at: string;
}

export interface MentorshipParticipant {
  id: number;
  application_id: number;
  user_full_name: string;
  role: string;
  added_at: string;
}

export interface MentorshipRelationship {
  id: number;
  relationship_type: string;
  name: string;
  participants: MentorshipParticipant[];
  created_at: string;
  ended_at: string | null;
  end_reason: string;
}

export interface MentorshipMeetingLog {
  id: number;
  relationship_id: number;
  meeting_date: string;
  notes: string;
  created_at: string;
}

export interface InternalJobPosting {
  id: number;
  title: string;
  department_id: number | null;
  department_name: string | null;
  description: string;
  created_at: string;
  closed_at: string | null;
  applicant_count: number;
  has_applied: boolean | null;
  matches_your_goal: boolean | null;
  my_application_status: string | null;
}

export interface InternalJobApplication {
  id: number;
  posting_id: number;
  applicant_name: string;
  applicant_email: string;
  note: string;
  submitted_at: string;
  status: string;
  decline_reason: string;
  posting_title: string | null;
}

export interface CertificationRequirement {
  id: number;
  name: string;
  description: string;
  content: string | null;
  department_id: number | null;
  department_name: string | null;
  renewal_period_days: number | null;
  created_at: string;
  my_status: string | null;
  my_completed_at: string | null;
  my_expires_at: string | null;
  my_verified: boolean | null;
}

export interface EmployeeCertification {
  id: number;
  application_id: number;
  requirement_id: number;
  applicant_name: string;
  applicant_email: string;
  completed_at: string;
  expires_at: string | null;
  verified_by_user_id: number | null;
  verified_at: string | null;
}

export interface DirectReport {
  application_id: number;
  user_full_name: string;
  user_email: string;
  department_name: string | null;
  checklist_completion_pct: number;
  mentor_name: string | null;
  certifications_completed: number;
  certifications_total: number;
  certifications_expired: number;
}

export interface MonthlyTrendPoint {
  month: string;
  employees_joined: number;
  checklist_completions: number;
  mentor_meetings_logged: number;
  certification_completions: number;
}

export interface OrgAnalyticsTrends {
  points: MonthlyTrendPoint[];
}

export interface OrgBenchmark {
  sample_size: number;
  your_checklist_completion_pct: number;
  avg_checklist_completion_pct: number | null;
  your_avg_meetings_per_pairing: number;
  avg_meetings_per_pairing: number | null;
}

export interface PulseCheckIn {
  id: number;
  sent_at: string;
}

export interface PulseSummary {
  period_days: number;
  total_sent: number;
  total_responded: number;
  response_rate_pct: number;
  great_pct: number | null;
  okay_pct: number | null;
  struggling_pct: number | null;
}


export interface CareerGoal {
  id: number;
  goal_text: string;
  created_at: string;
  achieved_at: string | null;
}

export interface OrgEmployee {
  application_id: number;
  user_email: string;
  user_full_name: string;
  department_id: number | null;
  department_name: string | null;
  joined_at: string;
  mentor_name: string | null;
  mentor_assignment_id: number | null;
  mentor_ended_at: string | null;
}

export interface Department {
  id: number;
  name: string;
  join_code: string;
  created_at: string;
}

export interface ChecklistItem {
  id: number;
  title: string;
  description: string;
  policy_content: string | null;
  department_id: number | null;
  order: number;
  media_url: string;
  created_at: string;
}

export interface ChecklistProgressItem {
  id: number;
  title: string;
  description: string;
  policy_content: string | null;
  media_url: string;
  completed: boolean;
  completed_at: string | null;
}

export interface KBArticle {
  id: number;
  category: string;
  title: string;
  content: string;
  updated_at: string;
}

export interface KBAskResponse {
  answer: string;
  sources: KBArticle[];
}

export interface JobBuddyMessage {
  id: number;
  role: "user" | "assistant";
  content: string;
  created_at: string;
}

export type CoachingSessionType = "drill" | "walkthrough" | "roleplay";

export interface CoachingSession {
  id: number;
  application_id: number;
  session_type: CoachingSessionType;
  topic: string;
  status: "in_progress" | "completed";
  score: number | null;
  feedback: string;
  created_at: string;
  completed_at: string | null;
}

export interface CoachingMessage {
  id: number;
  role: "user" | "assistant";
  content: string;
  created_at: string;
}

export type LibraryResourceType = "course" | "article" | "video" | "book" | "practice" | "reference" | "tool";

export interface LibraryItem {
  id: number;
  title: string;
  url: string;
  description: string;
  resource_type: LibraryResourceType;
  fields: string[];
  level: "beginner" | "intermediate" | "advanced" | "all";
  cost: "free" | "freemium" | "paid";
  active: boolean;
}

export type LibraryItemInput = Omit<LibraryItem, "id">;

// A real screenshot from the Screenshot Library (admin-managed). The bytes are
// loaded separately, with the sign-in token, by screenshotUrl().
export interface ScreenshotInfo {
  id: number;
  title: string;
  application: string;
  fields: string[];
  caption: string;
  alt_text: string;
  source: string;
  width: number;
  height: number;
  size: number;
  active: boolean;
}

export interface ScreenshotWish { id: number; wanted: string; topic: string; count: number; resolved: boolean }

const shotUrls = new Map<number, Promise<string>>();

/** A blob: address for a library screenshot (the image route needs the sign-in token, which an <img> tag can't send). Cached per id. */
export function screenshotUrl(id: number, fresh = false): Promise<string> {
  if (fresh) shotUrls.delete(id);
  let p = shotUrls.get(id);
  if (!p) {
    const token = getToken();
    p = fetch(`${API_URL}/screenshots/${id}/image`, { headers: token ? { Authorization: `Bearer ${token}` } : {} })
      .then(async (res) => {
        if (!res.ok) throw new Error("Couldn't load that screenshot.");
        return URL.createObjectURL(await res.blob());
      });
    p.catch(() => shotUrls.delete(id));
    shotUrls.set(id, p);
  }
  return p;
}

export type LearningStyle = "auto" | "visual" | "handson" | "story" | "stepbystep";

// A diagram the coach drew while teaching. Data only -- the frontend
// draws it (components/VisualDiagram.tsx).
export interface CareerCoachVisual {
  kind: "flow" | "cycle" | "compare" | "map" | "matrix" | "layers" | "chart" | "network" | "sequence";
  title: string;
  steps: { label: string; detail: string; icon?: string }[];
  columns: string[];
  rows: { label: string; cells: string[] }[];
  center: string;
  branches: { label: string; items: string[]; icon?: string }[];
  axes?: string[];                                                    // matrix: [horizontal, vertical]
  quadrants?: { label: string; items: string[]; icon?: string }[];    // top-left, top-right, bottom-left, bottom-right
  bars?: { label: string; value: number; icon?: string }[];
  unit?: string;
  zones?: { label: string; trust: string; nodes: { id: string; label: string; type: string; boundary: boolean }[] }[];
  links?: { from: string; to: string; label: string; direction: string; style: string }[];
  actors?: { id: string; label: string; type: string }[];
  messages?: { from: string; to: string; label: string; style: string }[];
}

// The pictures a person can ask the coach to draw.
export type CareerCoachVisualKind = CareerCoachVisual["kind"];

export interface CareerCoachMessage extends CoachingMessage {
  // How a spoken answer was delivered (voice interview), when it was.
  delivery?: import("./delivery").Delivery | null;
  // Library resources the coach recommended in this message.
  resources?: LibraryItem[];
  visual?: CareerCoachVisual | null;
  // The picture goes right after this line (0-based) of the message; absent = at the end.
  visual_after?: number | null;
  // A real screenshot the coach showed, and the line (0-based) it follows; absent = at the end.
  screenshot?: ScreenshotInfo | null;
  screenshot_after?: number | null;
  // Updated lesson checklist after this reply (learning sessions).
  lesson?: CoachLesson | null;
  quiz_result?: string;
  // End-of-module recap, when this reply finished the last objective of a course module.
  recap?: CoachRecap | null;
}

export interface CoachRecap {
  summary: string;
  key_points: string[];
  terms: { term: string; meaning: string }[];
  example: string;
  practice: string;
  shaky: string[];
  next_up: string;
  // Fuller class notes (older recaps do not have these).
  walkthrough?: string[];
  story?: string;
  watch_out?: string[];
  check_yourself?: { q: string; a: string }[];
  filed?: boolean;      // already filed in the course's study folder
}

export interface CoachModule {
  id: string;
  title: string;
  summary: string;
  objectives: string[];
  lessons: string[];
  hands_on: string;
  checkpoint: string;
  minutes: number;
  tooling?: boolean;
  done: boolean;
  session_id: number | null;
  session_status: "" | "in_progress" | "completed";
  recap_ready: boolean;
  spent_seconds: number;
}

export interface CoachCourse {
  id: number;
  target_role: string;
  title: string;
  overview: string;
  outcomes: string[];
  prerequisites: string[];
  total_hours: number;
  created_at: string;
  modules: CoachModule[];
  done: number;
}

export interface CoachCourseListItem { id: number; title: string; target_role: string; created_at: string; modules: number; done: number; next_module?: string; archived?: boolean }

export interface CoachLesson { goals: string[]; covered: number[] }

export interface CoachNotebookItem { id: string; kind: "strong" | "shaky" | "style" | "goal" | "homework"; text: string; topic?: string; at?: string }
export interface CoachNotebook { enabled: boolean; items: CoachNotebookItem[] }

export type CareerCoachSessionType = "drill" | "walkthrough" | "interview" | "resume" | "upskill" | "leadership" | "negotiation";

export interface CareerCoachSession {
  id: number;
  session_type: CareerCoachSessionType;
  target_role: string;
  topic: string;
  learning_style?: LearningStyle;
  status: "in_progress" | "completed";
  score: number | null;
  feedback: string;
  created_at: string;
  completed_at: string | null;
  lesson?: CoachLesson | null;
  homework?: string;
  quiz_result?: string;
  quizzed?: boolean;
  course_id?: number | null;
  module_id?: string;
  recap?: CoachRecap | null;
  time_limit_min?: number;
  active_seconds?: number;
  timer_state?: string;
  flag?: "" | "continue" | "keep" | "discard";
}

export interface QuizOptions { all: number; folders: { id: number; name: string; count: number }[] }

export interface CompanyStats {
  company: string;
  applied_count: number;
  response_rate: number;
  avg_days_to_respond: number | null;
  recent_applications: number | null;
}

export interface PointsEvent {
  amount: number;
  reason: string;
  created_at: string;
}

export interface RiseIndexMe {
  rise_points: number;
  current_streak: number;
  longest_streak: number;
  recent_events: PointsEvent[];
}

/**
 * Formats a server timestamp as the viewer's local date and time, e.g.
 * "Oct 7, 2026, 7:40 PM". The API sends UTC datetimes, sometimes without a
 * trailing "Z" -- browsers would read those as LOCAL time and show them
 * hours off, so a missing zone is treated as UTC.
 */
export function formatWhen(iso: string | null | undefined): string {
  if (!iso) return "";
  const hasZone = /([zZ]|[+-]\d\d:?\d\d)$/.test(iso);
  const d = new Date(hasZone ? iso : iso + "Z");
  if (isNaN(d.getTime())) return "";
  return d.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
}

export interface NearMiss {
  found_at?: string | null;
  title: string;
  company: string;
  url: string;
  score: number;
  reason: string;
  matched_profile: string;
  salary_min: number | null;
  salary_max: number | null;
  salary_currency: string;
  salary_is_predicted: boolean;
  location_mismatch: boolean;
}

// --- Admin ---

export interface AdminUser {
  id: number;
  email: string;
  full_name: string;
  subscription_tier: string;
  subscription_status: string;
  is_admin: boolean;
  admin_role: string;
  is_suspended: boolean;
  suspended_reason: string;
  rise_points: number;
  current_streak: number;
  created_at: string;
}

export interface AdminRevenue {
  total_users: number;
  free_count: number;
  active_pro_count: number;
  mrr_estimate_usd: number;
  signups_this_week: number;
  signups_this_month: number;
}

export interface AdminUsageActionStat {
  count: number;
  estimated_cost_usd: number;
}

export interface AdminUsage {
  period: string;
  by_action: Record<string, AdminUsageActionStat>;
  total_estimated_cost_usd: number;
}

export interface AdminCostGroup {
  users: number;
  total_cost_usd: number;
  avg_cost_usd: number;
  median_cost_usd: number;
  p90_cost_usd: number;
  max_cost_usd: number;
}

export interface AdminCostPerUser {
  period: string;
  pro: AdminCostGroup & {
    net_revenue_per_user_usd: number;
    over_revenue_users: number;
    avg_margin_pct: number;
    top_actions: { action: string; cost_usd: number }[];
  };
  free: AdminCostGroup & { active_users: number };
  heaviest: { user_id: number; email: string; plan: "pro" | "free"; cost_usd: number; top_action: string }[];
}

export interface AdminFailureActionStat {
  action: string;
  count: number;
}

export interface AdminErrors {
  period: string;
  by_action: AdminFailureActionStat[];
  total_failures: number;
}

export interface AdminSupportMessage {
  id: number;
  user_email: string;
  subject: string;
  message: string;
  status: string;
  admin_reply: string | null;
  replied_at: string | null;
  created_at: string;
}

export interface CannedReply {
  id: number;
  title: string;
  body: string;
  created_at: string;
}

export interface EnterpriseBillingRequestOut {
  id: number;
  organization_id: number;
  billing_contact_name: string;
  billing_contact_email: string;
  estimated_employees: number;
  notes: string;
  status: string;
  created_at: string;
}

export interface OrgSSOConfig {
  id: number;
  provider_name: string;
  issuer: string;
  client_id: string;
  allowed_email_domain: string;
  enabled: boolean;
  created_at: string;
}

export interface AdminOrganization {
  id: number;
  name: string;
  plan: string;
  subscription_status: string;
  included_seats: number;
  member_count: number;
  overage_seats: number;
  estimated_mrr_usd: number;
  created_at: string;
  is_sandbox: boolean;
}

export interface AdminJobSourceHealth {
  source: string;
  jobs_last_24h: number;
  jobs_last_7d: number;
  active_jobs: number;
  last_discovered_at: string | null;
  status: "healthy" | "stale" | "silent";
}

export interface AdminDiscoverySourceRun {
  name: string;
  status: "ok" | "empty" | "failed" | "not_configured";
  fetched: number;
  new: number;
  detail: string;
  notes: string[];
}

export interface AdminSystemHealth {
  job_sources: AdminJobSourceHealth[];
  total_jobs_in_pool: number;
  active_jobs_in_pool: number;
  warnings: string[];
  last_discovery_at: string | null;
  last_discovery_kind: string;
  last_discovery: AdminDiscoverySourceRun[];
}

export interface AdminEmailFailure {
  kind: string;
  to_addr: string;
  subject: string;
  status: string;
  error: string;
  created_at: string;
}

export interface AdminEmailHealth {
  configured: boolean;
  from_address: string;
  sent_24h: number;
  failed_24h: number;
  skipped_24h: number;
  sent_7d: number;
  failed_7d: number;
  skipped_7d: number;
  recent_problems: AdminEmailFailure[];
}

export interface AdminEmailTest {
  ok: boolean;
  to: string;
  detail: string;
}

export interface AdminFlaggedMessage {
  id: number;
  application_id: number;
  user_email: string;
  role: string;
  content: string;
  flag_reason: string;
  flag_resolved_at: string | null;
  created_at: string;
}

export interface OrgLesson {
  id: number;
  day_offset: number;
  title: string;
  content: string;
  quiz_question: string;
  quiz_answer: string;
  department_id: number | null;
  order: number;
  media_url: string;
  created_at: string;
}

export interface LessonDelivery {
  id: number;
  lesson_id: number;
  title: string;
  content: string;
  quiz_question: string;
  media_url: string;
  delivered_at: string;
  quiz_response: string | null;
  quiz_correct: boolean | null;
}

export interface OrgQALog {
  id: number;
  application_id: number;
  user_email: string;
  question: string;
  answer: string;
  matched_content: boolean;
  created_at: string;
}

export interface OrgAskResponse {
  answer: string;
  sources: string[];
}

export interface StudyFolder {
  id: number;
  name: string;
  note_count: number;
  created_at: string | null;
}

export type StudyNoteSource = "notepad" | "coach_reply" | "feedback" | "manual" | "recap";

export interface StudyNote {
  id: number;
  folder_id: number | null;
  session_id: number | null;
  title: string;
  content: string;
  source: StudyNoteSource;
  source_label: string;
  created_at: string | null;
  updated_at: string | null;
}

export type ResumeBlock =
  | { type: "name" | "headline" | "contact" | "heading" | "sub" | "bullet" | "text"; text: string }
  | { type: "entry"; left: string; right: string }
  | { type: "skills"; label: string; text: string };

export interface AtsCheck {
  label: string;
  ok: boolean;
  detail: string;
}

export interface ResumePreviewData {
  filename: string;
  blocks: ResumeBlock[];
  rationale: string;
  // Estimated length in pages and the applicant-tracking-system checks.
  pages?: number;
  ats?: AtsCheck[];
}

export interface ResumeFitResult {
  blocks: ResumeBlock[];
  pages_before: number;
  pages_after: number;
  fits: boolean;
  note: string;
  pages: number;
  ats: AtsCheck[];
}

export interface HumanizeResult {
  blocks: ResumeBlock[];
  note: string;
  pages: number;
  ats: AtsCheck[];
}

export async function downloadFile(path: string, fallbackFilename: string) {
  const token = getToken();
  const res = await fetch(`${API_URL}${path}`, {
    headers: token ? { Authorization: `Bearer ${token}` } : {},
  });
  if (!res.ok) {
    throw new Error("Couldn't download that file — it may not be ready yet.");
  }
  const disposition = res.headers.get("Content-Disposition") || "";
  const match = disposition.match(/filename="?([^"]+)"?/);
  const filename = match ? match[1] : fallbackFilename;

  const blob = await res.blob();
  const url = window.URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  window.URL.revokeObjectURL(url);
}

// A file the server builds from what we send, as a blob to show on the page (no download).
export async function fetchPostBlob(path: string, body: unknown): Promise<Blob> {
  const token = getToken();
  const res = await fetch(`${API_URL}${path}`, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...(token ? { Authorization: `Bearer ${token}` } : {}) },
    body: JSON.stringify(body),
  });
  if (!res.ok) {
    let detail = "";
    try { detail = (await res.json()).detail || ""; } catch { /* not JSON */ }
    throw new Error(detail || "Couldn't make the preview. Try again.");
  }
  return res.blob();
}

// Download a file the server builds from what we send (for example the resume
// text exactly as it is on screen, edits included).
export async function downloadPost(path: string, body: unknown, fallbackFilename: string) {
  const token = getToken();
  const res = await fetch(`${API_URL}${path}`, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...(token ? { Authorization: `Bearer ${token}` } : {}) },
    body: JSON.stringify(body),
  });
  if (!res.ok) {
    let msg = "Couldn't make that file. Try again.";
    try { const j = await res.json(); if (typeof j.detail === "string") msg = j.detail; } catch { /* keep the default */ }
    throw new Error(msg);
  }
  const disposition = res.headers.get("Content-Disposition") || "";
  const match = disposition.match(/filename="?([^"]+)"?/);
  const blob = await res.blob();
  const url = window.URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = match ? match[1] : fallbackFilename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  window.URL.revokeObjectURL(url);
}

// Meeting agenda templates -- a small, fixed set of conversation
// starters an admin or employee can pull into the notes field before
// logging a meeting, then edit freely. Shared here (rather than
// duplicated in org-buddy/page.tsx and job-buddy/page.tsx separately)
// so both surfaces always offer the exact same set.
export const MEETING_AGENDA_TEMPLATES: { label: string; text: string }[] = [
  {
    label: "First meeting",
    text: "Getting to know each other — background, current role, what brought each of us here. What does the mentee hope to get out of this pairing? Set expectations for how often we'll meet.",
  },
  {
    label: "Career check-in",
    text: "Progress on stated career goals since last check-in. What's working, what's stuck. Any specific skills or experiences worth prioritizing next.",
  },
  {
    label: "Skill-building discussion",
    text: "A specific skill or challenge the mentee wants to work through. Concrete next step or resource to try before the next meeting.",
  },
  {
    label: "General check-in",
    text: "How things have been going generally. Anything the mentee wants to raise that doesn't fit the other categories.",
  },
];

// --- Discount codes ---

export interface DiscountCode {
  id: number;
  code: string;
  kind: "stripe" | "free_days";
  percent_off: number | null;
  amount_off_cents: number | null;
  duration: "once" | "repeating" | "forever";
  duration_months: number | null;
  free_days: number | null;
  max_redemptions: number | null;
  expires_at: string | null;
  active: boolean;
  note: string;
  created_at: string;
  redemption_count: number;
  status: "active" | "disabled" | "expired" | "exhausted";
  description: string;
}

export interface DiscountRedemption {
  email: string;
  redeemed_at: string;
  detail: string;
}

export interface DiscountCodeCheck {
  valid: boolean;
  kind: "stripe" | "free_days";
  description: string;
}

// --- Discord notifications ---

export interface DiscordStatus {
  connected: boolean;
  webhook_hint: string;
  enabled: boolean;
  nudge_enabled: boolean;
  progress_enabled: boolean;
  followup_enabled: boolean;
  matches_enabled: boolean;
  nudge_hour: number;
  timezone: string;
  last_error: string;
  last_success_at: string | null;
}

// ---- Progress ------------------------------------------------------------

export interface ProgressScorePoint {
  session_id: number;
  date: string;
  target_role: string;
  session_type: string;
  topic: string;
  score: number;
}

export interface ProgressRole {
  target_role: string;
  sessions: number;
  scored: number;
  first_score: number | null;
  latest_score: number | null;
  change: number | null;
}

export interface ProgressWeek {
  week_start: string;
  matches: number;
  applied: number;
  practice: number;
}

export interface ProgressData {
  readiness: ReadinessRole[];
  practice: {
    sessions_completed: number;
    sessions_in_progress: number;
    scored_sessions: number;
    avg_score: number | null;
    best_score: number | null;
    latest_score: number | null;
    change: number | null;
    scores: ProgressScorePoint[];
    by_role: ProgressRole[];
    weakest_topics: { topic: string; sessions: number; avg_score: number }[];
    notes_saved: number;
    folders: number;
  };
  job_search: {
    funnel: { matched: number; approved: number; applied: number; interviewing: number; offers: number };
    interview_rate: number | null;
    weeks: ProgressWeek[];
  };
  current_streak: number;
  longest_streak: number;
  rise_points: number;
}

// Weeks start on the person's own Monday, so tell the server their offset.
export const fetchProgress = () => api<ProgressData>(`/progress?tz_offset=${new Date().getTimezoneOffset()}`);

// ---- Readiness (per target role) ------------------------------------------

export type ReadinessLevel = "none" | "starting" | "building" | "close" | "ready";

export interface ReadinessDimension {
  score: number | null;
  level: ReadinessLevel;
  sessions: number;
  early: boolean;
  parts: { session_type: string; sessions: number; score: number | null }[];
}

export interface ReadinessRole {
  target_role: string;
  scored_sessions: number;
  get_job: ReadinessDimension;
  do_job: ReadinessDimension;
  next_type: CareerCoachSessionType;
  next_reason: string;
}

// ---- Feedback ---------------------------------------------------------------

export type FeedbackCategory = "idea" | "problem" | "praise";

export interface CoachReplyRating {
  message_id: number;
  helpful: boolean;
}

export interface AdminFeedback {
  id: number;
  user_email: string;
  kind: "general" | "coach_reply";
  rating: number | null;
  helpful: boolean | null;
  category: string;
  message: string;
  page: string;
  reply_excerpt: string;
  status: "new" | "reviewed";
  created_at: string;
}

export interface AdminFeedbackSummary {
  total: number;
  new: number;
  avg_rating: number | null;
  rated: number;
  thumbs_up: number;
  thumbs_down: number;
}


export interface SkillGapStrength { skill: string; evidence: string }
export interface SkillGapItem {
  skill: string;
  importance: "high" | "medium" | "low";
  seen_in: number;
  why: string;
  tool: string;
  first_exercise: string;
}
export interface SkillGapReport {
  id: number;
  target_role: string;
  created_at: string;
  cached: boolean;
  summary: string;
  strengths: SkillGapStrength[];
  gaps: SkillGapItem[];
  next_step: string;
  jobs_used: number;
}

export interface CompanyBrief {
  known: boolean; background: string; the_role: string; read_between_lines: string[];
  talking_points: string[]; questions_to_ask: string[]; verify: string[]; cached: boolean;
}
export interface NetworkingDraft { kind: string; label: string; text: string }
export interface Networking { drafts: NetworkingDraft[]; tip: string; cached: boolean }

export interface FitScore {
  before: number;
  after: number;
  before_note: string;
  after_note: string;
  improved: string[];
  still_missing: string[];
  cached: boolean;
}

export interface ResumeFact { id: number; skill: string; detail: string }
export interface ResumeCheck {
  terms: { term: string; in_original: boolean; in_tailored: boolean }[];
  total: number; found: number; found_before: number;
  checks: { label: string; ok: boolean; detail: string }[];
  facts: ResumeFact[];
  ready?: { score: number; label: string; next: string; parts: { name: string; score: number | null; weight: number }[] } | null;
}

export interface CareerPathStage { name: string; when: string; goal: string; skills: string[]; proof: string; milestone: string }
export interface CareerPath {
  id: number; target_role: string; months: number; hours_per_week: number; created_at: string;
  where_you_are: string; target_summary: string; fit: string; realistic_timeline: string;
  bridge_roles: { title: string; why: string }[]; stages: CareerPathStage[];
  first_week: string[]; honest_note: string; cached: boolean;
}


export interface TaskGuideStep { id: string; title: string; what_to_do: string; how: string; done_when: string; minutes: number; watch_out: string }
export interface TaskGuide {
  id: number; title: string; task_text: string; role: string; level: string; created_at: string;
  goal: string; deliverable: string; why_it_matters: string; confirm_first: string[];
  requirements: { item: string; why: string }[];
  materials: { name: string; kind?: string; purpose: string; template: string }[];
  steps: TaskGuideStep[]; quality_check: string[]; common_mistakes: string[]; total_time: string; done: string[];
  review?: TaskGuideReview | null;
}
export interface TaskGuideReview {
  verdict: "ready" | "almost" | "not_yet" | string;
  summary: string;
  meets: { item: string; note: string }[];
  gaps: { item: string; fix: string; priority: "high" | "medium" | "low" | string }[];
  next_step: string;
  reviewed_at?: string;
  source?: string;
}
export interface TaskGuideListItem { id: number; title: string; created_at: string; steps: number; done: number }

// ---- Exam prep ----
export interface ExamDomain { id: string; name: string; weight_pct: number; topics: string[]; questions: number; answered: number; accuracy: number | null; due: number; weak_topics: string[] }
export interface ExamView { id: number; exam_name: string; name: string; body: string; confidence: string; summary: string; domains: ExamDomain[]; due: number; note: string; exam_date: string; hours_per_week: number; schedule: ExamSchedule | null }
export interface ExamSchedule {
  exam_date: string; days_left: number; past: boolean; hours_per_week: number; weeks_left: number;
  this_week: { domain_id: string; name: string; hours: number; why: string }[];
  totals: { domain_id: string; name: string; hours: number; why: string }[];
  final_week?: string; this_week_is_final?: boolean;
}
export interface ExamQuestionOut { id: number; domain_id: string; topic: string; stem: string; options: string[] }
export interface ExamRun { attempt_id: number; kind: "practice" | "mock" | "review"; time_limit_min: number; questions: ExamQuestionOut[] }
export interface ExamResult {
  score: number; answered: number; total: number; note: string;
  domains: { id: string; name: string; correct: number; total: number; pct: number }[];
  study_next: { id: string; name: string; weak_topics: string[] }[];
  review: (ExamQuestionOut & { correct: number; explanation: string; chosen?: number })[];
}

// ---- Autofill profile ----
export interface AfWork { company: string; title: string; location: string; start: string; end: string; current: boolean; summary: string }
export interface AfEdu { school: string; degree: string; field: string; start: string; end: string }
export interface AfLang { language: string; level: string; fluent: boolean }
export interface AutofillProfile {
  work: AfWork[]; education: AfEdu[]; skills: string[]; languages: AfLang[];
  answers: Record<string, string>; eeo: Record<string, string>; contact: Record<string, string>;
  saved_answers: { question: string; answer: string }[];
}

// The lesson mind map: what the coach has taught in a session, built up reply by reply.
export interface LessonMapData {
  title: string;
  branches: { label: string; icon?: string; items: string[] }[];
}

// Pivot program (bootcamp-style roadmap from zero to a job in a new field)
export interface ProgramModule { id: string; title: string; minutes: number; done: boolean }
export interface ProgramItem {
  id?: string; title?: string; build?: string; deliverable?: string; name?: string; why?: string; text?: string;
  href?: string; label?: string; done?: boolean; url?: string; note?: string; status?: string;
}
export interface ProgramPhase {
  id: string; kind: "foundations" | "core" | "advanced" | "projects" | "certs" | "job_ready";
  name: string; goal: string; topic?: string; skills?: string[]; weeks?: number; optional?: boolean;
  status: "done" | "current" | "open" | "locked"; progress: number; done: number; total: number; complete: boolean;
  course_id?: number | null; modules?: ProgramModule[]; items?: ProgramItem[];
}
export interface ProgramNextStep { kind: string; phase_id: string; title: string; text: string; course_id?: number; module_id?: string; minutes?: number }
export interface Program {
  id: number; title: string; target_role: string; overview: string; role_summary: string; honest_note: string;
  titles: string[]; hours_per_week: number; status: "not_started" | "applying" | "interviewing" | "offer" | "hired";
  progress: number; weeks_left: number; phases: ProgramPhase[]; next_step: ProgramNextStep | null;
  week_plan: { hours: number; minutes: number; lessons: { course_id: number; module_id: string; title: string; minutes: number }[] };
  created_at: string;
}
export interface ProgramListItem { id: number; title: string; target_role: string; progress: number; created_at: string }

export interface ApplyQueueItem {
  id: number; title: string; company: string; location: string; url: string; match_score: number; match_reason: string;
  status: string; has_resume: boolean; autopilot_ok: boolean; note: string;
}
export interface ApplyQueue { items: ApplyQueueItem[]; applied_this_week: number; autopilot_applied_this_week: number }
