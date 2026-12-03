import { Examples } from "@/components/landing/Examples";
import { ScanForm } from "@/components/landing/ScanForm";
import { Badge } from "@/components/ui/StatusBadge";
import { serverCall } from "@/lib/server-api";
import type { ScanSummary } from "@/lib/types";

export const dynamic = "force-dynamic";

async function examples(): Promise<ScanSummary[]> {
  try {
    return await serverCall((api) => api.GET("/api/examples"));
  } catch {
    return []; // the landing page never fails because the API is down
  }
}

const STEPS = [
  {
    name: "Audit",
    text: "Ten agents read the site the way people use it: axe checks, a keyboard walk, the accessibility tree a screen reader hears, and a look at every image.",
  },
  {
    name: "Fix",
    text: "Each problem gets a small change to the page's own HTML, CSS or attributes. Native elements first, no overlay script, nothing hidden.",
  },
  {
    name: "Prove",
    text: "Every fix is applied in a fresh browser and re-tested. A fix that does not pass, or breaks something else, is rejected and shown as rejected.",
  },
];

type Search = Promise<Record<string, string | string[] | undefined>>;

export default async function Home({ searchParams }: { searchParams: Search }) {
  const [params, list] = await Promise.all([searchParams, examples()]);
  return (
    <div className="mx-auto max-w-6xl px-4 sm:px-6">
      {params.auth === "failed" && (
        <p role="alert" className="mt-6 rounded-sm border border-rejected/50 bg-rejected-soft p-3">
          GitHub sign-in did not complete. You can try again, or keep scanning without an account.
        </p>
      )}
      {params.signed_out === "1" && (
        <p role="status" className="mt-6 rounded-sm border border-rule bg-surface p-3">
          You are signed out.
        </p>
      )}

      <section aria-labelledby="hero-heading" className="grid gap-10 pt-14 pb-12 lg:grid-cols-[1.15fr_1fr] lg:items-center">
        <div>
          <p className="font-mono text-sm tracking-wide text-ink-soft uppercase">
            Accessibility, fixed at the source
          </p>
          <h1 id="hero-heading" className="mt-3 font-display text-5xl leading-[1.05] font-semibold tracking-tight sm:text-6xl">
            Find the barriers.
            <br />
            Fix them in code.
            <br />
            <span className="italic">Prove</span> every fix.
          </h1>
          <p className="mt-5 max-w-xl text-lg text-ink-soft">
            Paste a public address. Janus audits up to five pages, writes real code changes,
            re-tests each one in a browser, and tells you plainly what still needs a person.
          </p>
          <div className="mt-8">
            <ScanForm />
            <Examples scans={list} />
          </div>
        </div>

        <figure aria-labelledby="sample-caption" className="rounded-sm border border-rule-strong bg-surface">
          <div className="janus-split grid grid-cols-2">
            <div className="p-4">
              <p className="font-mono text-xs tracking-wide text-before uppercase">Before</p>
              <pre className="mt-2 overflow-x-auto font-mono text-sm leading-relaxed">
                <code>{`<div class="btn"\n  onclick="save()">\n  Save\n</div>`}</code>
              </pre>
            </div>
            <div className="p-4">
              <p className="font-mono text-xs tracking-wide text-after uppercase">After</p>
              <pre className="mt-2 overflow-x-auto font-mono text-sm leading-relaxed">
                <code>{`<button type="button"\n  class="btn"\n  onclick="save()">\n  Save\n</button>`}</code>
              </pre>
            </div>
          </div>
          <figcaption id="sample-caption" className="flex flex-wrap items-center gap-2 border-t border-rule p-4 text-sm">
            <Badge tone="verified">Verified</Badge>
            <span className="text-ink-soft">
              Re-tested in a browser: reachable with Tab, named “Save”, no new problems.
            </span>
          </figcaption>
        </figure>
      </section>

      <section aria-labelledby="steps-heading" className="border-t border-rule pt-12">
        <h2 id="steps-heading" className="font-display text-3xl font-semibold">
          Audit → Fix → Prove
        </h2>
        <ol className="mt-6 grid gap-8 md:grid-cols-3">
          {STEPS.map((step, n) => (
            <li key={step.name} className="border-t-2 border-ink pt-4">
              <p className="font-mono text-sm text-ink-soft">0{n + 1}</p>
              <h3 className="mt-1 font-display text-2xl font-semibold">{step.name}</h3>
              <p className="mt-2 text-ink-soft">{step.text}</p>
            </li>
          ))}
        </ol>
      </section>

      <section aria-labelledby="honest-heading" className="mt-14 rounded-sm border border-human/50 bg-human-soft p-5">
        <h2 id="honest-heading" className="font-display text-xl font-semibold">
          What Janus will not tell you
        </h2>
        <p className="mt-2 max-w-3xl">
          Automated checks find some barriers, not all. Janus never claims a site meets a legal
          standard. Every report ends with what a person still has to review: captions,
          reading order, plain language, and anything the checks cannot see.
        </p>
      </section>
    </div>
  );
}
