# Design: "Inspection Tags" (branch `ui-inspection`, merged)

Status: approved by the owner on 2026-12-16; merged into `main` on 2026-12-17 (PR #17). This is frontend only (`apps/web`). It makes no API, Flow, validation or honesty-gate changes, and no real LLM requests.

Accessibility rules are building codes for the web, and the curb cut itself began as a code change. In this design Janus becomes a fictional municipal building-inspection office for websites:
- the site under test is the *premises*;
- a scan is an *inspection visit*;
- an issue is a *violation tag*;
- a verified fix is a *re-inspection*;
- the report is the *inspector's file*.

The Certificate of Occupancy is never issued. It is always **withheld, pending human inspection**, because automated testing cannot show that a site is accessible.

## 1. Concept and rules
Janus Office of Web Inspection is a fictional office. Its names (Form JNS-1, JNS-7, Case No. JNS-…) are made up and carry the Janus brand. There are no seals, no real agencies and no real form numbers. The pastiche is cosmetic: the semantics, wording rules and honesty gate stay the same. The humor stays deadpan, it sits in form numbers and rules, and it is never aimed at a finding.

**Copy rule:** every pastiche label that a newcomer might not understand gets plain-language help text next to it. For example, "2. Number of rooms to inspect" has the help text "Pages of the site to audit."

## 2. Palette (measured, WCAG 2.x contrast)
| Token | Light | Dark ("night shift") | Use |
|---|---|---|---|
| `--paper` | `#f3efe3` form paper | `#191e24` slate form | page |
| `--field` | `#fcfaf4` | `#20262e` | field boxes, tags |
| `--carbon` | `#f2e8c4` canary duplicate | `#262a22` olive slate | "Correction made" column |
| `--cabinet` | `#e6dfcc` | `#12161b` | office-use panels, folder tabs |
| `--ink` | `#1b1a17` | `#ebe6da` | text, referral stamps, focus ring |
| `--ink-soft` | `#4a463c` | `#b5afa2` | secondary text |
| `--stamp-red` | `#a0161b` | `#ff9089` | VIOLATION, FAILED, WITHHELD, removed code |
| `--ledger-blue` | `#1d4a8a` | `#93b9ff` | PASSED, DRAFTED, links, added code |
| `--rule` | `#cfc6b3` | `#343b45` | decorative rules only (not UI boundaries) |
| `--rule-strong` | `#7a7262` | `#7d8590` | field borders (UI parts, need 3:1) |
| `--del-bg` / `--ins-bg` | `#f7dedb` / `#dfe7f5` | `#3a2124` / `#1e2b44` | diff word highlights |

Measured contrast ratios (text needs ≥4.5, UI parts ≥3):

| fg \ bg (light) | paper | field | carbon | cabinet |
|---|---|---|---|---|
| ink | 15.14 | 16.67 | 14.18 | 13.09 |
| ink-soft | 8.18 | 9.01 | 7.67 | 7.07 |
| stamp-red | 6.96 | 7.66 | 6.52 | 6.02 |
| ledger-blue | 7.62 | 8.39 | 7.14 | 6.58 |
| rule-strong (UI) | 4.14 | 4.56 | 3.88 | 3.58 |

| fg \ bg (dark) | paper | field | carbon | cabinet |
|---|---|---|---|---|
| ink | 13.46 | 12.24 | 11.74 | 14.58 |
| ink-soft | 7.68 | 6.98 | 6.69 | 8.32 |
| stamp-red | 7.67 | 6.97 | 6.68 | 8.30 |
| ledger-blue | 8.48 | 7.71 | 7.39 | 9.19 |
| rule-strong (UI) | 4.49 | 4.09 | 3.92 | 4.87 |

Other pairs:
- Diff highlights: red on del-bg 6.26 (light) / 6.75 (dark); blue on ins-bg 7.04 / 7.16; ink on del-bg 13.61 / 11.85; ink on ins-bg 13.99 / 11.36.
- Primary button: field-colored text on ledger-blue 8.39 (light); paper-colored text on ledger-blue 8.48 (dark).

Red and blue together measure 1.09, so the two are never told apart by color. Every stamp is a word. I chose blue over green as the second ink because red against blue stays distinct for red-green color blindness, although the design does not depend on that.

**`prefers-contrast: more`:** paper and field go to `#ffffff`/`#000000` text (dark: `#000`/`#fff`), the carbon tint and the del/ins tints are removed (`<del>`/`<ins>` keep their strike-through and underline), rules become `--ink`, and stamps lose their rotation and get 2px borders.
**`forced-colors`:** stamps keep their borders (`border` survives forced colors), and decorative SVG uses `currentColor`.

## 3. Type
Two self-hosted families through `next/font/google` (no npm dependency): **Archivo** (variable, width axis) for headings, labels and stamps, and **IBM Plex Mono** for logs, selectors, code and case numbers. Fraunces and Plex Sans are dropped. Archivo is a sturdy grotesque, and its semi-expanded width reads as "form heading".

No text is smaller than 14px. Field numbers, fine print, timestamps and log entries are all 14px. Code goes from 13px to 14px.

| Role | Size / weight |
|---|---|
| h1 | clamp(2.25rem, 5vw, 3.5rem), Archivo 800, width 112 |
| h2 | 1.5rem, Archivo 700 |
| h3 | 1.25rem, Archivo 700 |
| body | 1rem / 1.55, Archivo 400 |
| form label | 0.875rem, Archivo 600, sentence case |
| field number | 0.875rem, Plex Mono 500 |
| stamp | 0.875–1rem, Archivo 800, `text-transform: uppercase`, tracking 0.06em |
| certificate stamp | clamp(1.5rem, 4vw, 2.5rem) |
| log / selectors / code | 0.875rem, Plex Mono 400 |

Stamp text is sentence case in the DOM ("Re-inspected: passed") and uppercase only through CSS, so screen readers don't spell out capitals. Running sentences are never uppercase.

## 4. Status-stamp vocabulary (maps the existing enums)
| Source enum → value | Stamp text | Ink | Replaces today's word |
|---|---|---|---|
| Cluster `open` | Violation | red | Open |
| Cluster `fixed_verified` | Re-inspected: passed | blue | Fix verified |
| Cluster `partly_fixed` | Partly corrected + Referred to human inspector (two stamps) | blue + ink | Partly fixed |
| Cluster `needs_human` | Referred to human inspector | ink | Needs a human |
| Cluster `not_attempted` | No correction attempted | ink | Not fixed in this scan |
| Cluster unknown | the status words, spelled out | ink | (same) |
| Finding `verified` / `rejected` / `needs_human` / `not_attempted` | Re-inspected: passed / Re-inspected: failed / Referred to human inspector / No correction attempted | blue / red / ink / ink | |
| Verification `verified` / `rejected` / `needs_human` | Re-inspected: passed / Re-inspected: failed / Referred to human inspector | blue / red / ink | Verified / Rejected / Needs a human |
| Proposal with no verification yet | Correction drafted, awaiting re-inspection | blue | Not verified yet |
| Page in `pages_not_audited` | Not inspected | ink | (list item) |
| Scan `queued` / `running` / `completed` / `partial` / `failed` | Awaiting inspector / Inspection in progress / Inspection completed / Inspection completed: partial / Inspection abandoned | ink / blue / ink / ink / red | Queued / Running / Completed / Partial results / Failed |
| Report certificate (every report) | Certificate of Occupancy: withheld — pending human inspection | red | (new) |
| Verifier check rows | Cleared (n → 0) / Reduced (n → m) / Not cleared (n → m) / Undetermined | in words | before/after table |

A stamp is an inline `<span>` with a double-rule border (`border: 3px double`), rotated between −2° and +3°. The rotation comes from a stable hash of its text, so it doesn't jitter between renders. The rotation is cosmetic: it is set to 0 under reduced motion and under `prefers-contrast: more`.

## 5. Copy deck (every new string, checked against the honesty rules)
All new strings live in one module, `apps/web/lib/copy/inspection.ts`, so the banned-phrase test can check them as data.

- **Site header:** "Janus" + "Office of Web Inspection". **Footer:** "Janus Office of Web Inspection is fictional. Forms JNS-1 and JNS-7 (Rev. 2026) are Janus forms, not government forms."
- **Landing:**
  - Hero eyebrow: "Permit counter · Window 1"
  - h1: "Find the barriers. Fix them in code. Prove every fix." (kept)
  - Form: "Application for Inspection", "Form JNS-1 (Rev. 2026)". Fieldset legend: "Premises".
  - Field 1: "1. Address of premises", help text "A public web address, e.g. https://example.gov/. Inspectors stay on the same site."
  - Field 2: "2. Number of rooms to inspect", help text "Pages of the site to audit. Up to 5; 15 when signed in."
  - Submit: "File application"; busy: "Filing…"
  - Side panel: "For office use only" (Received: on filing · Inspector: assigned on filing)
  - Fine print: "This office does not certify that any site meets an accessibility standard or law. Every inspector's file ends with §4, What automated testing cannot tell you."
  - Steps: "Inspect → Correct → Re-inspect", with the existing body text.
  - Sample: Condition found | Correction made, stamp "Re-inspected: passed".
- **Live inspection:**
  - Labels: "Case No. JNS-YY-XXXXXXXX" (first 8 hex of the scan id, uppercase), "Premises" (the h1 stays the host), "Inspector on duty: {agent names} ({step label})", "Visit began {date-time}"
  - Regions: "Inspection route" (stops I. Detect, II. Triage, III. Draft corrections, IV. Re-inspect, V. File report); "Inspector's log" (entries keep today's `describeEvent` wording); "Inspection scorecard"
  - Office-use panel: case id, received, began, closed, pages budgeted, machine tokens used.
- **Scorecard:** "Score at initial inspection", "Score at re-inspection", delta stamp "+N points" / "−N points" / "No change". Counts: "N re-inspected: passed · N partly corrected · N re-inspected: failed · N referred to a human". The existing footnote stays ("Out of 100, from automated checks only. A higher score is not a statement that the site meets a standard.").
- **Tabs:** "Violation tags (n)", "Correction notices (n)", "Inspector's file", "Referred to a human inspector (n)".
- **Tag fields:** "Tag No. NN", "Code section" (WCAG SC, or "Best practice"), "Location", "Severity", "Found by", "Evidence".
- **Correction notice:** "Correction notice", "Form JNS-7". Columns "Condition found" | "Correction made" (attribute-only edits: "Correction made: attribute changes"). Other labels: "Re-inspection checklist", "Verifier's note", "New problems the correction caused", "Photographic evidence", "Exhibit A: before", "Exhibit B: after", "N earlier attempts (failed re-inspection and redrafted)".
- **Inspector's file:**
  - Cover: "Inspector's file", "Case No.", "Premises", "Inspected", "Filed"
  - Certificate box: "Certificate of Occupancy", stamp "Withheld — pending human inspection"
  - Reason text: "{N} issue(s) referred to a human inspector. Standing rule of this office: automated testing cannot show that a site is accessible, so this certificate is never issued by a machine." When N = 0: "No issue was referred in this visit. Standing rule…"
  - "Do not write below this line"
  - Section labels: "Inspector's narrative (machine-drafted, reviewed by the honesty check)" (ai) / "Standard findings" (template); "Violations on file"; "Corrections that held on re-inspection"; "Next steps"; "Rooms inspected" / "Rooms not inspected"; "§4 What automated testing cannot tell you" (existing wording kept); "Honesty check" (kept); the disclaimer is kept verbatim.
- **Referrals:** sections "Referrals" and "Always check by hand" (kept); per item "What a person must check:" / "Why it was referred:".
- **Share page:** eyebrow "True copy of the inspector's file" (D3); note "This copy matches the file Janus holds for this case. It is a copy of a record, not a judgment of the site." (no "certif-" word).
- **Dashboard:** "Case file cabinet". Folder tab shows "Case No. …" plus date; label "Premises"; links "Open file", "True copy (share link)", "Compare with the earlier visit".

**Banned in all UI copy and tested:** the existing list (compliant, fully accessible, ADA certified, compliance except "Compliance Reporter"). New test-only additions:
- `passed inspection`, `certified accessible`, `\bapproved\b`
- `certificate … (issued|granted)` unless it follows "never"
- `\bcertif` anywhere except "Certificate of Occupancy" and "this certificate is never issued"

## 6. Motion
| Thing | With motion | `prefers-reduced-motion: reduce` |
|---|---|---|
| Stamp appearing live (status change during a scan) | one 160 ms "thunk": scale 1.12 → 1 and opacity 0 → 1, only on change, not on page load | none, static |
| Stamp rotation | static −2° to +3° | 0° |
| Route checkbox fill | 150 ms fill | instant |
| Active stop | 2 px ink underline; no pulse (the old `agent-active` pulse is removed) | same |
| Score count-up | kept (900 ms) | off (existing `useCountUp`) |

The global reduced-motion rule in `globals.css` stays. The e2e reduced-motion test changes to check that stamp rotation computes to 0, because the old pulse class is removed.

## 7. Sketches

**Application form (landing, desktop; on phone the office panel moves below):**
```
┌ APPLICATION FOR INSPECTION ─────────────── Form JNS-1 (Rev. 2026) ┐┌ FOR OFFICE USE ONLY ┐
│ Premises                                                          ││ Received: on filing │
│ ┌1. Address of premises──────────────────────────────────────────┐││ Inspector: assigned │
│ │ https://example.gov/                                           │││ Case No.: issued on │
│ └────────────────────────────────────────────────────────────────┘││   filing            │
│   A public web address. Inspectors stay on the same site.         │└─────────────────────┘
│ ┌2. Number of rooms to inspect┐  Pages of the site to audit.      │
│ │ 5 ▾                         │  Up to 5; 15 when signed in.      │
│ └─────────────────────────────┘           [ File application → ] │
│───────────────────────────────────────────────────────────────────│
│ This office does not certify that any site meets an accessibility │
│ standard or law. Every inspector's file ends with §4, What        │
│ automated testing cannot tell you.                     (14px min) │
└───────────────────────────────────────────────────────────────────┘
```

**Inspection in progress:**
```
Case No. JNS-26-3F9A12C4 · Visit began 16 Dec 2026, 14:02      [Copy share link]
Premises
fixtures:8080                                      ╔═══════════════════════════╗
Inspector on duty: Verifier (Verifying fixes)      ║ INSPECTION IN PROGRESS    ║ (rotated 2°)
                                                   ╚═══════════════════════════╝
┌─ clipboard ─────────────[▬clip▬]──────────────────────────────── INSPECTION ROUTE ┐
│ [✓] I. Detect   [✓] II. Triage   [✓] III. Draft corrections ⇄ [~] IV. Re-inspect   [ ] V. File report │
│   Auditor ✓       Triage Lead ✓    Fix Author ✓        retry    Verifier — working   Reporter · Critic │
└───────────────────────────────────────────────────────── (aria-hidden; text list below, sr-only) ┘
┌ INSPECTOR'S LOG (carbon sheet, mono) ───────────┐ ┌ INSPECTION SCORECARD ──────────┐
│ VERIFYING FIXES                                 │ │ Initial inspection  [  16 ]    │
│ 14:03:11  Verifier: fix for Form labels verified│ │ Re-inspection       [  26 ]    │
│ 14:02:58  Fix Author proposed fix #1 …          │ │            ╔═ +10 POINTS ═╗    │
│ WRITING FIXES …                                 │ │ 2 passed · 1 referred        │
└─────────────────────────────────────────────────┘ └────────────────────────────────┘
┌ FOR OFFICE USE ONLY: case id · received · began · closed · pages budgeted · machine tokens ┐
```

**Violation tag (`<li><article>` with an h3; the hole and string are aria-hidden SVG):**
```
      ○~~~~ string
   ╱‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾‾╲
  │  (o)  TAG No. 03           │
  │ ╔═════════════════════════╗│
  │ ║ REFERRED TO HUMAN       ║│   ← stamp, real text, rotated −1.5°
  │ ║ INSPECTOR               ║│
  │ ╚═════════════════════════╝│
  │ ## Images missing alt text │   (h3)
  │ Code section  WCAG 1.1.1   │   (dl)
  │ Location      /, /about    │
  │               img.hero …   │
  │ Severity      Serious      │
  │ Found by      vision inspector
  │ Evidence      reason text  │
  └────────────────────────────┘
```

**Correction notice (Form JNS-7):**
```
┌ CORRECTION NOTICE · Form JNS-7 ───────── Tag No. 01 · Attempt 1 · html change ┐
│ Form controls without labels                         WCAG 1.3.1, 4.1.2        │
│ ┌ Condition found (white sheet) ─────┬ Correction made (canary duplicate) ──┐ │
│ │ <input id="email">                 │ <label for="email">Email</label>      │ │
│ │                                    │ <input id="email">                    │ │
│ └────────────────────────────────────┴───────────────────────────────────────┘ │
│  (phone: Condition found stacks above Correction made; still one <table>,     │
│   rows rendered as blocks with each cell labelled by its header)              │
│ Re-inspection checklist                       ╔ RE-INSPECTED: PASSED ╗          │
│  • axe rule: label: Cleared (3 → 0)                                            │
│  • keyboard walk: Undetermined                                                 │
│ Photographic evidence   [Exhibit A: before]  [Exhibit B: after]   (pinned, tape is CSS)
└────────────────────────────────────────────────────────────────────────────────┘
```

**Report cover with the certificate:**
```
┌ INSPECTOR'S FILE ─────────────────────────────────────────────────────────────┐
│ Case No. JNS-26-3F9A12C4    Premises fixtures:8080                            │
│ Inspected 16 Dec 2026       Filed 16 Dec 2026                                 │
│ ┌ CERTIFICATE OF OCCUPANCY ─────────────────────────────────────────────────┐ │
│ │        ╔════════════════════════════════════════════╗                     │ │
│ │        ║  WITHHELD — PENDING HUMAN INSPECTION       ║   (red, rotated 2°) │ │
│ │        ╚════════════════════════════════════════════╝                     │ │
│ │ 2 issues referred to a human inspector. Standing rule of this office:     │ │
│ │ automated testing cannot show that a site is accessible, so this          │ │
│ │ certificate is never issued by a machine.                                 │ │
│ └───────────────────────────────────────────────────────────────────────────┘ │
│ ─────────────────────── Do not write below this line ──────────────────────── │
│ Inspector's narrative (machine-drafted, reviewed by the honesty check)        │
│ … Violations on file · Corrections that held · Next steps · Rooms ·           │
│ §4 What automated testing cannot tell you · Honesty check · disclaimer        │
└───────────────────────────────────────────────────────────────────────────────┘
```

**Referral list:**
```
REFERRED TO A HUMAN INSPECTOR (3)
Referrals
 1 ┌──────────────────────────────────────────────────────────────┐
   │ Images missing alt text            ╔ REFERRED ... ╗            │
   │ What a person must check: whether each image's text is accurate│
   │ Why it was referred: alt text needs a person's judgment        │
   └──────────────────────────────────────────────────────────────┘
Always check by hand (standing referrals, from §4)
 • Captions (WCAG 1.2.2): why…
```

## 8. Semantics and a11y notes
- **Form:** a `<fieldset>` with legend "Premises". Each field number is an `aria-hidden` span inside its `<label>`, so the accessible name is "Address of premises". Form name: "Application for Inspection".
- **Tags:** `<ul>` › `<li id=issue-…>` › `<article aria-labelledby>` with an h3. The `dl` keeps its fields.
- **Re-inspection checklist:** a `<ul>`, each `<li>` ends with its state in words.
- **Diffs:** stay a `<table>` with column headers. On a phone it stacks through CSS `display:block`, with `data-label` headers shown visibly per cell. The table role is kept with explicit `role="table"`/`row`/`cell`, because `display:block` drops table semantics in some browsers.
- **Route:** stays React Flow inside `aria-hidden`, with nothing focusable. The data changes from 10 agent nodes to 5 stop nodes that list their agents. `AgentList` (sr-only) stays the accessible source, under region name "Inspection route".
- **Decorative SVG:** the tag string and hole, the clipboard clip, the paper edges and the tape are all `aria-hidden="true" focusable="false"`, or CSS backgrounds.
- **Focus:** a 3px solid `--ink` outline with 3px offset. Ink measures ≥13:1 on every paper.

---

## 9. Deviations from the brief (approved)
- **D1 Fine print.** "does not certify compliance" trips the existing banned regex. I reworded it to "does not certify that any site meets an accessibility standard or law".
- **D2 "Not inspected" vs `not_attempted`.** A `not_attempted` issue *was* inspected, just not corrected. It gets **"No correction attempted"**. "Not inspected" goes to pages that were not audited.
- **D3 Share page.** I used "True copy of the inspector's file" instead of "Certified true copy". This keeps the word "certified" out of the UI entirely, which keeps the new `\bcertif` test simple.
- **D4 "Corrected".** A drafted but unverified fix would read as fixed, so it is stamped **"Correction drafted, awaiting re-inspection"**.
- **D5 Inks.** I chose red + blue (not green). "Referred" and "No correction attempted" use black ink, so there are 2 inks plus black.
- **D6 Office-use panel.** It shows *machine tokens used* rather than an LLM request count, because the count isn't in the API and the API can't change here.
- **D7 Route.** I kept React Flow, so the data, aria-hidden behavior and e2e invariant hold. It shows 5 stop nodes instead of 10 agent nodes, and each stop lists its agents in small print.

---

## 10. Owner's additions (2026-12-16)
1. **Checkpoint after commit 5.** Stop after landing + live inspection. Send light, dark and 390px screenshots of both screens. Commit 6 doesn't start until the owner says so. The screenshot test from commit 9 is therefore pulled forward into commit 5 (landing + live scan only), and later commits extend it.
2. **Banned-phrase scope.** The new patterns (`\bapproved\b`, `\bcertif`, `passed inspection`, `certified accessible`, certificate issued/granted) apply to user-facing strings only, through three sources:
   - (a) every value in the `lib/copy/inspection.ts` copy deck;
   - (b) the rendered DOM text (`textContent` plus `aria-label`/`alt`/`title`) of Vitest renders of each new screen: form, tags, notice, scorecard, report in every state, referrals, cabinet, share header;
   - (c) JSX text and string literals in `.tsx` files, extracted with the TypeScript compiler API (`typescript` is already a devDependency), which skips identifiers and comments.

   Any legitimate match goes into a named `EXCEPTIONS` list in the test with a reason, and I'll report each one. "Certificate of Occupancy" is the one I expect, so `\bcertif` will have it as an explicit exception. The existing whole-file test for the old banned list stays unchanged.
3. **Case number: checked, kept as the scan-id prefix.**
   - Every read path requires the signed-in owner or the share slug (`apps/api/janus/routes/access.py: can_read`, used by `readable_scan`, compare `with_slug` and the re-scan check in `routes/scans.py`). An id without the slug returns 404.
   - The full id is already public to anyone who can see the scan: it is in the `/scan/{id}` URL, in `ScanSummary.id` returned by `/api/r/{slug}`, and in the share page's "Watch it live" link.
   - The ids are `gen_random_uuid()` (v4). The 8-char prefix shows 32 of 122 random bits, and the full id grants nothing anyway. So nothing new is exposed, and no derivation from the slug is needed. (Deriving from the slug would have been worse: the slug *is* the credential.)
4. **No merge or push** without the owner's OK. Commit 10 also adds to `docs/LAUNCH_CHECKLIST.md`: "If ui-inspection is merged: retake README screenshots, update docs/DEMO.md wording to the new labels."
