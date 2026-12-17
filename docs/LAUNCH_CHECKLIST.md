# Launch checklist (owner, by hand)

Things only the owner can do before the repo goes public. Tick them in order; the
security checks come last on purpose, right before the repo becomes public.

## 1. Push and CI
- [ ] Review the `milestone-7` commits, then push the branch. **Pushing needs your explicit OK;
      Claude does not push on its own.**
- [ ] CI is green on `milestone-7` in the Actions tab (the LICENSE and `.env.example` commit
      triggers it; Markdown-only pushes are skipped by `paths-ignore`). If needed, run
      the workflow by hand (`workflow_dispatch`).
- [ ] Merge into `main` and confirm CI is green on `main`, so the README badge shows passing.

## 2. Screenshots, GIF and video
- [ ] Retake `docs/screenshots/live-scan.png` from production (the current one is a local dev
      run of fixture 01 and shows the Next.js dev "N" badge).
- [ ] Retake `docs/screenshots/tab-fixes.png` if you want it in the README: the current one
      predates the Milestone 6 label fix and shows "Topic" twice.
- [ ] Record the 90-second video using [DEMO.md](DEMO.md) (after the 24 h cache expires; costs
      ~10–20 real LLM requests per attempt). Add captions.
- [x] Update docs/DEMO.md wording to the new labels (the `ui-inspection` redesign was merged on
      2026-12-17, PR #17).
- [ ] Retake the README screenshot in the new design (`live-scan.png`, first item above), then
      drop the "taken before the December 2026 redesign" note under it.
- [ ] Export a 5–10 s GIF of the live inspection route and log; add it near the top of the README
      (or replace the screenshot).
- [ ] **Check `docs/screenshots/langfuse-trace.png` (and `apps/web/public/langfuse-trace.png`)
      shows no hostnames, keys, project ids, emails or user data.** Retake or crop if it does.

## 3. GitHub settings
- [ ] Repository description, e.g. "Accessibility remediation crew: audits a site, writes source
      fixes, re-tests each fix in a headless browser, reports what still needs a human."
      (No "compliant" or "WCAG compliance".)
- [ ] Website field: `https://janus-liard.vercel.app`.
- [ ] Topics, e.g. `accessibility`, `a11y`, `wcag`, `multi-agent`, `crewai`, `litellm`,
      `playwright`, `axe-core`, `fastapi`, `nextjs`, `supabase`, `llm-evals`.
- [ ] Social preview image (Settings → General → Social preview, 1280×640): a crop of the
      production live-scan screenshot.
- [ ] Repository variable `JANUS_HOST` = `janus-protom.duckdns.org` (Settings → Secrets and
      variables → Actions → Variables). Until it is set, the daily `keepalive` workflow does
      nothing and the Supabase prod project can pause after about a week of inactivity.
- [ ] Run the `keepalive` workflow once by hand and check it passes.

## 4. Production checks
- [ ] When the `partly_fixed` change ships, deploy in this order: the web (Vercel) first, then
      `bash scripts/migrate_prod.sh` (migration 0003), then `bash scripts/deploy.sh` on the VM
      ([DECISIONS.md §9](DECISIONS.md)). The dev Supabase project needs 0003 too
      (`docker compose --profile tools run --rm migrate`).
- [ ] When the re-scan comparison ships, run `bash scripts/migrate_prod.sh` (migration 0004)
      **before** `bash scripts/deploy.sh`: the new API reads `scans.rescan_of` and
      `findings_recorded` and fails without them, while the old API works with the migrated
      database (the change only adds). The dev Supabase project needs 0004 too.
- [ ] On the VM, set `USER_AGENT=JanusBot/0.1 (+https://janus-liard.vercel.app/bot)` in
      `.env.prod` (it still points at `/how-it-works`), redeploy, and open `/bot` on Vercel.
- [ ] Phone walkthrough of the live site (the Milestone 6 DoD item still open).
- [ ] OCI console: the instance's CPU chart shows the hourly keepalive bursts
      ([DEPLOY.md §9](DEPLOY.md#9-idle-reclaim-protection)).
- [ ] Supabase prod Auth: Site URL and Redirect URLs still match the Vercel URL.
- [ ] `bash scripts/prod_smoke.sh janus-protom.duckdns.org https://janus-liard.vercel.app`
      passes (free checks).

## 5. Right before making the repo public
- [ ] `python scripts/check_secrets.py --history` reports 0 findings (it did on 2026-12-07;
      re-run after any new commits). Read its exit code on its own, not through a pipe.
- [ ] `git status --ignored`: `.env`, `.env.prod` and `scripts/oci_retry_launch.*` are ignored
      and were never committed (`git log --all -- .env .env.prod` prints nothing).
- [ ] Rotate any key that was ever pasted into a chat, an issue or a screenshot.
- [ ] Make the repository public (Settings → General → Danger Zone → Change visibility).
- [ ] Open the README logged out: images load, Mermaid renders, the CI badge shows, links work.
