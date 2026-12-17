# Demo script (~90 seconds)

A storyboard for recording a walkthrough of the live app. It shows a real scan from start to finish: the live inspection, one verified fix with its diff, the score before and after, the honest report, and what still needs a human. Screen names match the "Office of Web Inspection" design; the voiceover stays in plain language.

**URL to scan:** `https://www.w3.org/WAI/demos/bad/before/home.html` (the W3C's deliberately inaccessible demo site), **1 page**.

## Before you record

- **Cache.** The same URL scanned in the last 24 hours returns the earlier result immediately, with no live trace. The production example of this URL ran on 2026-12-07 at about 02:23 UTC, so record **after 2026-12-08 ~02:30 UTC**, or after any later scan of it has aged out.
- **Cost.** A 1-page scan makes real LLM calls: roughly 10–20 requests on the free tiers. Do one dry run, then record. Each recording attempt costs the same again.
- **Variance.** Model output differs between runs. Before narrating, check which fixes verified in *this* run. In the 2026-12-07 production example (3 pages) the verified fixes were the page language (`html-has-lang`) and keyboard focus removed by script; the alt text, form labels, contrast, link names and the main landmark needed a human. Adjust the voiceover to what you see.
- **Fallback (zero cost).** If quota runs out or a run goes badly, open the existing example, https://janus-liard.vercel.app/r/c9YYnd3Pl65H, and narrate from 0:45 on. A share page has the four tabs and the score in its header, but no inspection route, log or scorecard.
- **Setup.** Signed out, light theme, browser zoom 110–125% so the text is readable in a video, a 1280–1440 px wide window. Close other tabs. Turn notifications off.
- **Words to avoid** (the app's own rule): never say "compliant", "fully accessible" or "ADA certified". Say "automated checks", "verified fix", "needs a human".

## Storyboard

| Time | Screen | Voiceover |
|---|---|---|
| 0:00–0:08 | Landing page, hero ("Find the barriers. Fix them in code. Prove every fix."), then "Inspect → Correct → Re-inspect". | "Most accessibility tools either list problems or hide them behind a widget. Janus fixes them in the source, and proves each fix works." |
| 0:08–0:15 | On the "Application for Inspection" form, paste the W3C BAD URL into "Address of premises", set "Number of rooms to inspect" to 1 and press "File application". | "This is the W3C's deliberately broken demo site. One page." |
| 0:15–0:30 | Live inspection: on the "Inspection route", I. Detect and II. Triage go from "in progress" to "checked", and the "Inspector's log" fills in, newest step first. | "Detection is deterministic: axe-core, a real keyboard walk, the accessibility tree. The AI agents group the findings and pick what's worth fixing first." |
| 0:30–0:45 | The route reaches III. Draft corrections and IV. Re-inspect, with the dashed retry line between them; the log shows "fix … verified" and any "rejected" lines. | "The Fix Author writes a patch. The Verifier applies it to a fresh copy of the page in a headless browser and re-runs the same checks. If the problem stays, moves, or anything new breaks, the fix is rejected." |
| 0:45–0:58 | **Correction notices** tab: scroll to a notice stamped "Re-inspected: passed" (e.g. page language). Point at "Condition found" and "Correction made", the "Re-inspection checklist" (e.g. `axe rule: html-has-lang`: Cleared, 1 → 0) and the "Photographic evidence" (Exhibit A: before, Exhibit B: after). | "Here's a verified fix: a one-attribute diff, the check that failed before and passes after, and the browser evidence." |
| 0:58–1:06 | "Inspection scorecard": the scores at initial inspection and at re-inspection, and the counts for "re-inspected: passed", "re-inspected: failed" and "referred to a human". | "The score comes from re-auditing with every verified fix applied together. It's from automated checks only, so it's not a claim that the site meets a standard." |
| 1:06–1:18 | **Referred to a human inspector** tab: alt text, contrast, or a fix the Fix Author declined. | "And this is the honest part. Whether alt text is accurate, whether contrast fixes fit the design: automated testing can't decide that, so Janus hands it to a person instead of guessing." |
| 1:18–1:27 | **Inspector's file** tab: show the Certificate of Occupancy stamped "Withheld — pending human inspection", then scroll to "§4 What automated testing cannot tell you". | "The report is checked in code: every claim must cite the scan's evidence, every number must come from the data, and words like 'compliant' are blocked." |
| 1:27–1:30 | Click "Copy share link"; end on the URL. | "Every scan gets a share link. Try it at janus-liard.vercel.app." |

## After recording

- Trim dead time while the scan runs (keep at least one moment of the inspection route changing).
- Add captions (the app is an accessibility tool; the video should be accessible too).
- Export a short silent GIF (5–10 s of the live inspection route and log) for the top of the README, and the full video for the repo description or a portfolio page.
