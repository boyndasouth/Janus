/**
 * The copy deck for the "Inspection Tags" design (docs/DESIGN_INSPECTION.md §5). Every new
 * user-facing string lives here so tests/honesty.test.ts can check them as data.
 *
 * Rules: the office, its forms and case numbers are fictional and Janus-branded; nothing here
 * says a site meets a standard. The Certificate of Occupancy is always withheld.
 */

export const OFFICE = {
  name: "Office of Web Inspection",
  fullName: "Janus Office of Web Inspection",
  footerNote:
    "Janus Office of Web Inspection is fictional. Forms JNS-1 and JNS-7 (Rev. 2026) are Janus forms, not government forms.",
} as const;

export const STAMPS = {
  violation: "Violation",
  passed: "Re-inspected: passed",
  failed: "Re-inspected: failed",
  partly: "Partly corrected",
  referred: "Referred to human inspector",
  noAttempt: "No correction attempted",
  drafted: "Correction drafted, awaiting re-inspection",
  notInspected: "Not inspected",
  queued: "Awaiting inspector",
  running: "Inspection in progress",
  completed: "Inspection completed",
  partial: "Inspection completed: partial",
  failedScan: "Inspection abandoned",
  withheld: "Withheld — pending human inspection",
} as const;

export const LANDING = {
  eyebrow: "Permit counter · Window 1",
  formTitle: "Application for Inspection",
  formNumber: "Form JNS-1 (Rev. 2026)",
  legend: "Premises",
  urlLabel: "Address of premises",
  urlHelp: "A public web address, e.g. https://example.gov/. Inspectors stay on the same site.",
  pagesLabel: "Number of rooms to inspect",
  pagesHelp: (anonymous: number, signedIn: number, isSignedIn: boolean) =>
    isSignedIn
      ? `Pages of the site to audit. Up to ${signedIn} while signed in.`
      : `Pages of the site to audit. Up to ${anonymous}; ${signedIn} when signed in.`,
  submit: "File application",
  busy: "Filing…",
  officeUse: "For office use only",
  officeReceived: "Received",
  officeOnFiling: "on filing",
  officeInspector: "Inspector",
  officeAssigned: "assigned on filing",
  officeCase: "Case No.",
  officeIssued: "issued on filing",
  finePrint:
    "This office does not certify that any site meets an accessibility standard or law. Every inspector's file ends with §4, What automated testing cannot tell you.",
  stepsTitle: "Inspect → Correct → Re-inspect",
  sampleFound: "Condition found",
  sampleMade: "Correction made",
  sampleNote: "Re-tested in a browser: reachable with Tab, named “Save”, no new problems.",
} as const;

export const LIVE = {
  caseNo: "Case No.",
  premises: "Premises",
  onDuty: "Inspector on duty",
  offDuty: "none (between steps)",
  visitClosed: "none: the visit is closed",
  stopWord: { idle: "not yet", active: "in progress", done: "checked", attention: "needs attention" },
  retry: "retry",
  revise: "report and critic revise until the claims check out",
  visitBegan: "Visit began",
  visitPending: "Visit not begun",
  route: "Inspection route",
  routeCaption:
    "Each stop is checked off as its inspectors finish; the dashed line is the retry loop.",
  log: "Inspector's log",
  officeUse: "For office use only",
  officeCaseId: "Case id",
  officeReceived: "Received",
  officeBegan: "Began",
  officeClosed: "Closed",
  officePages: "Rooms budgeted",
  officeTokens: "Machine tokens used",
  stops: {
    detect: "I. Detect",
    triage: "II. Triage",
    draft: "III. Draft corrections",
    reinspect: "IV. Re-inspect",
    report: "V. File report",
  },
} as const;

export const SCORE = {
  title: "Inspection scorecard",
  initial: "Score at initial inspection",
  reinspection: "Score at re-inspection",
  noChange: "No change",
  points: (delta: number) => `${delta > 0 ? "+" : "−"}${Math.abs(delta)} points`,
  passed: "re-inspected: passed",
  partly: "partly corrected",
  failed: "re-inspected: failed",
  referred: "referred to a human",
  noAfterFinished: "No re-inspection score: no correction held, so nothing was re-inspected together.",
  noAfterYet: "The re-inspection score appears once the corrections that held are re-inspected together.",
  footnote:
    "Out of 100, from automated checks only. A higher score is not a statement that the site meets a standard.",
} as const;

export const TABS = {
  tags: "Violation tags",
  notices: "Correction notices",
  file: "Inspector's file",
  referred: "Referred to a human inspector",
} as const;

export const TAG = {
  tagNo: "Tag No.",
  codeSection: "Code section",
  location: "Location",
  evidence: "Evidence",
  severity: "Severity",
  foundBy: "Found by",
  statusNote: "Status note",
  findings: "Findings on this tag",
  none: "No violations were found by the automated checks on the audited pages.",
  inProgress: "No violation tags yet: the inspection is still under way.",
} as const;

export const NOTICE = {
  title: "Correction notice",
  formNumber: "Form JNS-7",
  found: "Condition found",
  made: "Correction made",
  madeAttrs: "Correction made: attribute changes",
  checklist: "Re-inspection checklist",
  verifierNote: "Verifier's note",
  newProblems: "New problems the correction caused",
  photos: "Photographic evidence",
  exhibitA: "Exhibit A: before",
  exhibitB: "Exhibit B: after",
  earlier: (n: number) =>
    `${n} earlier ${n === 1 ? "attempt" : "attempts"} (failed re-inspection and redrafted)`,
  attempt: "Attempt",
  change: (type: string) => `${type} change`,
  edit: "Edit",
  page: "page",
  addedCss: "Added CSS",
  exhibit: "Exhibit: screenshot",
  exhibitAlt: (which: string) => `${which}: screenshot of the affected element`,
  expired: "The screenshot links expired; reload the page to see them.",
  removed: "(removed)",
  none: "No corrections were attempted in this visit. The violation tags and the referrals say why.",
  cleared: "Cleared",
  reduced: "Reduced",
  notCleared: "Not cleared",
  undetermined: "Undetermined",
} as const;

export const FILE = {
  title: "Inspector's file",
  caseNo: "Case No.",
  premises: "Premises",
  inspected: "Inspected",
  filed: "Filed",
  certificate: "Certificate of Occupancy",
  standingRule:
    "Standing rule of this office: automated testing cannot show that a site is accessible, so this certificate is never issued by a machine.",
  noReferrals: "No issue was referred in this visit.",
  belowLine: "Do not write below this line",
  narrativeAi: "Inspector's narrative (machine-drafted, reviewed by the honesty check)",
  narrativeTemplate: "Standard findings",
  violations: "Violations on file",
  held: "Corrections that held on re-inspection",
  nextSteps: "Next steps",
  rooms: "Rooms inspected",
  roomsNot: "Rooms not inspected",
  section4: "§4 What automated testing cannot tell you",
  withheldBecause: "Why it is withheld",
  referred: (n: number) =>
    n === 0 ? "No issue was referred in this visit." : `${n} ${n === 1 ? "issue" : "issues"} referred to a human inspector.`,
  pending: "The inspection is still under way; the file is written when the visit closes.",
  unavailable: "The inspector's file could not be loaded.",
  partial: "This file is partial:",
  machineDrafted: "Machine-drafted wording, checked by code.",
  standard: "Written from the office's standard wording.",
  scoreLine: (before: string, after: string, method: string) =>
    `Score at initial inspection ${before}, at re-inspection ${after} (${method})`,
  stillOpen: "Still open for a person:",
  attempts: (n: number) => `${n} ${n === 1 ? "attempt" : "attempts"}`,
  recheckedWith: "re-inspected with",
  browserChecks: "browser checks",
  honesty: "Honesty check",
  criticClean: "The Honesty Critic found no claim that goes beyond the data.",
  criticOff: "The Honesty Critic did not run; code checks for wording and numbers still applied.",
  pdf: "Download the file as PDF",
  pdfNote: "A tagged PDF of this file, with the same withheld Certificate of Occupancy and §4.",
  pdfPreparing: "Preparing the PDF. This can take a few seconds the first time.",
  pdfDone: "PDF downloaded.",
} as const;

export const REFERRALS = {
  referrals: "Referrals",
  why: "Why it was referred:",
  partlyOpen: "Partly corrected; still open:",
  none: "No issue was referred to a human inspector in this visit.",
  inProgress: "No referrals yet: the inspection is still under way.",
  standing: "Always check by hand",
  standingNote: "Standing referrals, from §4 of every inspector's file.",
  standingLater: "The standing referrals appear with the inspector's file when the visit closes.",
} as const;

export const SHARE = {
  eyebrow: "True copy of the inspector's file",
  inspected: "Inspected",
  score: (before: string, after: string) => `automated score ${before} → ${after}`,
  running: "This inspection is still under way.",
  watch: "Watch it live",
  note: "This copy matches the file Janus holds for this case. It is a copy of a record, not a judgment of the site.",
} as const;

export const CABINET = {
  title: "Case file cabinet",
  intro: (name: string) =>
    `Signed in as ${name}. One folder per inspection, newest first. A true copy (share link) opens a read-only file.`,
  signedOut:
    "Sign in with GitHub to keep a history of your scans in a case file cabinet, share report links with your team, and audit up to 15 pages per scan.",
  list: "Case files, newest first",
  caseNo: "Case No.",
  premises: "Premises",
  score: "Automated score",
  open: "Open file",
  copy: "True copy (share link)",
  compare: "Compare with the earlier visit",
  empty: "The cabinet is empty: no inspections filed yet.",
  apply: "File an application to start your history.",
  more: "Open the next drawer (older cases)",
  loading: "Loading…",
  error: "Older cases could not be loaded. Try again.",
} as const;

/** "Case No. JNS-26-3F9A12C4": the year the case was received and the scan id's first 8 hex
 * digits. The id is not an access credential (reads need the owner or the share slug). */
export function caseNumber(scanId: string, createdAt?: string | null): string {
  const year = createdAt ? new Date(createdAt).getUTCFullYear() : NaN;
  const hex = scanId.replace(/-/g, "").slice(0, 8).toUpperCase();
  return Number.isFinite(year) ? `JNS-${String(year % 100).padStart(2, "0")}-${hex}` : `JNS-${hex}`;
}

/** Every string in the deck, for the honesty tests. */
export const COPY_DECK = {
  OFFICE,
  STAMPS,
  LANDING,
  LIVE,
  SCORE,
  TABS,
  TAG,
  NOTICE,
  FILE,
  REFERRALS,
  SHARE,
  CABINET,
};
