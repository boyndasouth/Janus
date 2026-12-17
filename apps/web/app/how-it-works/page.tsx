import type { Metadata } from "next";

import { CheckIcon, CrossIcon } from "@/components/icons";
import { StaticGraph } from "@/components/scan/StaticGraph";
import { AGENTS } from "@/lib/events/agents";
import { isReplayed, latestEvals, metricRows, pageLabel } from "@/lib/evals";

export const metadata: Metadata = { title: "How it works" };

const STACK = [
  ["Frontend", "Next.js (App Router), TypeScript, Tailwind; types generated from the API's OpenAPI schema"],
  ["API", "FastAPI and Pydantic v2 on Python 3.12; Server-Sent Events for live progress"],
  ["Agents", "CrewAI Flow with a router loop for retries; every agent answers in a typed schema"],
  ["Models", "LiteLLM router: Gemini first, Groq and OpenRouter as fallbacks; budgets per scan"],
  ["Browser", "Playwright and Chromium; axe-core, a keyboard walk, the accessibility tree, contrast math"],
  ["Data", "Supabase Postgres and Storage; GitHub sign-in; an arq queue on Redis"],
  ["Graph", "React Flow draws the agent pipeline"],
];

const CREWS = ["Discovery", "Detection", "Remediation", "Reporting"];

export default function HowItWorks() {
  const run = latestEvals();
  const replayed = run ? isReplayed(run) : false;
  return (
    <div className="mx-auto max-w-6xl px-4 py-12 sm:px-6">
      <h1 className="font-display text-5xl font-semibold tracking-tight">How it works</h1>
      <p className="mt-4 max-w-3xl text-lg text-ink-soft">
        Detection and verification are done by code: axe-core, a keyboard walk, the accessibility
        tree, contrast math. Language models judge, group, write fixes and write the report, and
        every fix they write is re-tested in a browser before it is called verified.
      </p>

      <section aria-labelledby="agents-heading" className="mt-12">
        <h2 id="agents-heading" className="font-display text-3xl font-semibold">Ten agents, four crews</h2>
        <figure className="mt-4 overflow-x-auto rounded-sm border border-rule bg-surface px-2">
          <div className="md:min-w-[880px]">
            <StaticGraph />
          </div>
          <figcaption className="px-2 pb-3 text-sm text-ink-soft">
            The scan pipeline. Rejected fixes loop back to the Fix Author (at most two retries);
            flagged claims loop back to the Compliance Reporter once.
          </figcaption>
        </figure>
        <div className="mt-6 grid gap-6 md:grid-cols-2">
          {CREWS.map((crew) => (
            <section key={crew} aria-labelledby={`crew-${crew}`}>
              <h3 id={`crew-${crew}`} className="font-mono text-sm tracking-wide text-ink-soft uppercase">{crew}</h3>
              <dl className="mt-2 flex flex-col gap-2">
                {AGENTS.filter((a) => a.crew === crew).map((a) => (
                  <div key={a.id}>
                    <dt className="font-medium">{a.name}</dt>
                    <dd className="text-ink-soft">{a.role}</dd>
                  </div>
                ))}
              </dl>
            </section>
          ))}
        </div>
      </section>

      <section aria-labelledby="evals-heading" className="mt-14">
        <h2 id="evals-heading" className="font-display text-3xl font-semibold">Measured, not claimed</h2>
        {run ? (
          <>
            <p className="mt-2 max-w-3xl text-ink-soft">
              From the latest {run.mode} eval run ({new Date(run.ran_at).toLocaleDateString("en", { dateStyle: "long", timeZone: "UTC" })}):
              {" "}{run.pages.filter((p) => p.labeled !== false).length} fixture pages with seeded
              problems{run.pages.some((p) => p.labeled === false) ? ", plus a small two-page site" : ""}
              {replayed ? ", replaying model responses recorded with real models, so the run is repeatable and free" : ""}.
              {run.models?.primary && (
                <> Models: <span className="font-mono text-sm">{run.models.primary}</span>
                  {run.models.fallbacks?.length ? <>, with {run.models.fallbacks.length} fallbacks</> : null}.</>
              )}
            </p>
            <div className="mt-4 overflow-x-auto">
              <table className="w-full border-collapse text-left">
                <caption className="sr-only">Eval metrics against their targets</caption>
                <thead>
                  <tr className="border-b border-rule-strong text-sm">
                    <th scope="col" className="py-2 pr-4 font-medium">Metric</th>
                    <th scope="col" className="py-2 pr-4 font-medium">Result</th>
                    <th scope="col" className="py-2 pr-4 font-medium">Target</th>
                    <th scope="col" className="py-2 font-medium">Met</th>
                  </tr>
                </thead>
                <tbody>
                  {metricRows(run).map((m) => (
                    <tr key={m.name} className="border-b border-rule align-top">
                      <th scope="row" className="py-2 pr-4 font-normal">
                        {m.name}
                        {m.note && <span className="block text-sm text-ink-soft">{m.note}</span>}
                      </th>
                      <td className="py-2 pr-4 font-mono tabular-nums">{m.value}</td>
                      <td className="py-2 pr-4 font-mono">{m.target}</td>
                      <td className="py-2">
                        {m.met === null ? (
                          <span className="text-ink-soft">tracked</span>
                        ) : m.met ? (
                          <span className="inline-flex items-center gap-1 text-verified"><CheckIcon />yes</span>
                        ) : (
                          <span className="inline-flex items-center gap-1 text-rejected"><CrossIcon />no</span>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <div className="mt-6 overflow-x-auto">
              <table className="w-full border-collapse text-left text-sm">
                <caption className="pb-2 text-left font-medium">Per fixture page</caption>
                <thead>
                  <tr className="border-b border-rule-strong">
                    <th scope="col" className="py-2 pr-4 font-medium">Page</th>
                    <th scope="col" className="py-2 pr-4 font-medium">Seeds found as expected</th>
                    <th scope="col" className="py-2 pr-4 font-medium">Fixes verified</th>
                    <th scope="col" className="py-2 pr-4 font-medium">False verifies</th>
                    <th scope="col" className="py-2 pr-4 font-medium">Requests</th>
                    {!replayed && <th scope="col" className="py-2 font-medium">Seconds</th>}
                  </tr>
                </thead>
                <tbody>
                  {run.pages.map((p) => (
                    <tr key={p.page} className="border-b border-rule">
                      <th scope="row" className="py-2 pr-4 font-mono font-normal">{pageLabel(p.page)}</th>
                      <td className="py-2 pr-4 tabular-nums">
                        {p.labeled === false ? "not labelled" : `${p.seeds.filter((s) => s.ok).length} of ${p.seeds.length}`}
                      </td>
                      <td className="py-2 pr-4 tabular-nums">{p.verified} of {p.attempted}</td>
                      <td className="py-2 pr-4 tabular-nums">{p.false_verified}</td>
                      <td className="py-2 pr-4 tabular-nums">{p.requests}</td>
                      {!replayed && <td className="py-2 tabular-nums">{p.seconds}</td>}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </>
        ) : (
          <p className="mt-2 text-ink-soft">No eval results are available in this build yet.</p>
        )}
        <p className="mt-4 max-w-3xl text-sm text-ink-soft">
          Fixtures are small pages built to contain known problems. Results on real sites vary, and
          no score here means a site meets a standard.
          {replayed ? " Timings are left out: a replayed run measures the browser tools, not the models." : ""}
        </p>
      </section>

      <section aria-labelledby="trace-heading" className="mt-14">
        <h2 id="trace-heading" className="font-display text-3xl font-semibold">Every scan is traced</h2>
        <p className="mt-2 max-w-3xl text-ink-soft">
          Each scan sends one trace to Langfuse: a span per flow step, tool, agent and model call,
          with timings, token counts and cost. Page content, prompts, URLs and selectors are never
          sent.
        </p>
        <figure className="mt-4">
          {/* eslint-disable-next-line @next/next/no-img-element -- static screenshot, images are unoptimized */}
          <img
            src="/langfuse-trace.png"
            width={659}
            height={481}
            loading="lazy"
            className="h-auto w-full max-w-3xl rounded border border-rule"
            alt="A Langfuse trace of one scan: a tree with the scan at the top, then the steps plan, detect, cluster, triage, prepare fixes, author fixes, verify fixes, final audit, write report and honesty check. Under them are the tool spans (axe, aria snapshot, keyboard walk, capture images), the agent spans and their model calls, each with its duration and, for model calls, tokens and cost."
          />
          <figcaption className="mt-2 text-sm text-ink-soft">A production scan in Langfuse.</figcaption>
        </figure>
      </section>

      <section aria-labelledby="stack-heading" className="mt-14">
        <h2 id="stack-heading" className="font-display text-3xl font-semibold">Stack</h2>
        <dl className="mt-4 grid gap-x-8 gap-y-3 md:grid-cols-[auto_1fr]">
          {STACK.map(([k, v]) => (
            <div key={k} className="contents">
              <dt className="font-medium">{k}</dt>
              <dd className="text-ink-soft">{v}</dd>
            </div>
          ))}
        </dl>
        <p className="mt-6 max-w-3xl text-sm text-ink-soft">
          Tracing: every scan is one Langfuse trace (OpenTelemetry), with a span per pipeline
          step, tool and agent, and each model call recorded with its model, tokens and cost.
          Traces never contain page content, prompts, addresses or user details.
        </p>
      </section>
    </div>
  );
}
