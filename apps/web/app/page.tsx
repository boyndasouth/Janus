import { Examples } from "@/components/landing/Examples";
import { ScanForm } from "@/components/landing/ScanForm";
import { Stamp } from "@/components/ui/Stamp";
import { LANDING, STAMPS } from "@/lib/copy/inspection";
import { exampleScans } from "@/lib/examples";

const STEPS = [
  {
    name: "Inspect",
    text: "Ten agents read the site the way people use it: axe checks, a keyboard walk, the accessibility tree a screen reader hears, and a look at every image.",
  },
  {
    name: "Correct",
    text: "Each problem gets a small change to the page's own HTML, CSS or attributes. Native elements first, no overlay script, nothing hidden.",
  },
  {
    name: "Re-inspect",
    text: "Every fix is applied in a fresh browser and re-tested. A fix that does not pass, or breaks something else, is rejected and shown as rejected.",
  },
];

type Search = Promise<Record<string, string | string[] | undefined>>;

export default async function Home({ searchParams }: { searchParams: Search }) {
  const [params, list] = await Promise.all([searchParams, exampleScans()]);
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

      {/* DOM order = reading and focus order at every width: intro, application form, examples.
          The sample correction lives with the steps below, so the form is never pushed past it. */}
      <section
        aria-labelledby="hero-heading"
        className="grid gap-8 pt-10 pb-14 lg:grid-cols-[minmax(0,1.05fr)_minmax(0,1fr)] lg:gap-10 lg:pt-12"
      >
        <div>
          <p className="font-mono text-sm tracking-wide text-ink-soft uppercase">{LANDING.eyebrow}</p>
          <h1 id="hero-heading" className="mt-3 font-display text-4xl leading-[1.04] font-extrabold tracking-tight sm:text-5xl xl:text-6xl">
            Find the barriers.
            <br />
            Fix them in code.
            <br />
            Prove every fix.
          </h1>
          <p className="mt-5 max-w-xl text-lg text-ink-soft">
            Paste a public address. Janus audits up to five pages, writes real code changes,
            re-tests each one in a browser, and tells you plainly what still needs a person.
          </p>
        </div>
        <div>
          <ScanForm />
          <Examples scans={list} />
        </div>
      </section>

      <section aria-labelledby="steps-heading" className="border-t border-rule pt-12">
        <h2 id="steps-heading" className="font-display text-2xl font-bold text-balance sm:text-3xl">
          {LANDING.stepsTitle}
        </h2>
        <ol className="mt-6 grid gap-8 md:grid-cols-3">
          {STEPS.map((step, n) => (
            <li key={step.name} className="border-t-2 border-ink pt-4">
              <p className="font-mono text-sm text-ink-soft">Step {n + 1}</p>
              <h3 className="mt-1 font-display text-2xl font-bold">{step.name}</h3>
              <p className="mt-2 text-ink-soft">{step.text}</p>
            </li>
          ))}
        </ol>
        <figure aria-labelledby="sample-caption" className="sheet mt-10 max-w-3xl rounded-sm">
          <div className="grid sm:grid-cols-2">
            <div className="p-4">
              <p className="font-mono text-sm tracking-wide text-before uppercase">{LANDING.sampleFound}</p>
              <pre className="mt-2 overflow-x-auto font-mono text-sm leading-relaxed">
                <code>{`<div class="btn"\n  onclick="save()">\n  Save\n</div>`}</code>
              </pre>
            </div>
            <div className="carbon border-t border-rule-strong p-4 sm:border-t-0 sm:border-l">
              <p className="font-mono text-sm tracking-wide text-after uppercase">{LANDING.sampleMade}</p>
              <pre className="mt-2 overflow-x-auto font-mono text-sm leading-relaxed">
                <code>{`<button type="button"\n  class="btn"\n  onclick="save()">\n  Save\n</button>`}</code>
              </pre>
            </div>
          </div>
          <figcaption id="sample-caption" className="flex flex-col items-start gap-3 border-t border-rule-strong p-4 text-sm">
            <Stamp ink="ledger">{STAMPS.passed}</Stamp>
            <span className="text-ink-soft">{LANDING.sampleNote}</span>
          </figcaption>
        </figure>
      </section>

      <section aria-labelledby="honest-heading" className="carbon mt-14 rounded-sm border-2 border-ink p-5">
        <h2 id="honest-heading" className="font-display text-xl font-bold">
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
