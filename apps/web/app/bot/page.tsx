import type { Metadata } from "next";

export const metadata: Metadata = { title: "JanusBot" };

const REPO_ISSUES = "https://github.com/boyndasouth/Janus/issues";

const DOES = [
  "Loads pages in a headless Chromium browser, with images, styles and scripts, like a visitor would.",
  "Runs accessibility checks on each page, presses Tab and Escape to test keyboard access, and takes screenshots as evidence.",
  "Tries each proposed fix inside its own copy of the page and loads the page again to re-test it. Nothing is changed on your site.",
  "Hides a cookie banner from a known consent platform in its own copy of the page while it tests keyboard access and takes screenshots. It does not accept or reject cookies; the banner itself is still checked.",
];

const DOES_NOT = [
  "Sign in, submit forms, press Enter or click links and buttons.",
  "Download files, play media, run service workers or keep WebSocket connections open.",
  "Audit pages outside the registrable domain of the address it was given. It still loads the images, styles and scripts those pages pull from other domains.",
  "Open private or internal network addresses, even when a page links to them.",
];

const LIMITS = [
  "At most 5 pages per scan for anonymous visitors and 15 for signed-in users.",
  "One page at a time, with a 20-second limit per page load.",
  "A page can be loaded several times in one scan: once to audit it and again for each fix being re-tested.",
  "A repeat request for the same address within 24 hours usually reuses the earlier result instead of visiting again.",
];

export default function BotPage() {
  return (
    <div className="mx-auto max-w-3xl px-4 py-12 sm:px-6">
      <h1 className="font-display text-5xl font-semibold tracking-tight">JanusBot</h1>
      <p className="mt-4 text-lg text-ink-soft">
        JanusBot is the crawler behind Janus, an accessibility auditor. It visits a site only when
        someone asks Janus to audit it, and identifies itself with this user agent:
      </p>
      <p className="mt-3">
        <code className="rounded-sm border border-rule bg-surface px-2 py-1 font-mono text-sm break-all">
          JanusBot/0.1 (+https://janus-liard.vercel.app/bot)
        </code>
      </p>

      <section aria-labelledby="does-heading" className="mt-12">
        <h2 id="does-heading" className="font-display text-3xl font-semibold">What it does</h2>
        <ul className="mt-4 list-disc space-y-2 pl-6">
          {DOES.map((item) => <li key={item}>{item}</li>)}
        </ul>
        <h3 className="mt-6 font-medium">What it does not do</h3>
        <ul className="mt-2 list-disc space-y-2 pl-6">
          {DOES_NOT.map((item) => <li key={item}>{item}</li>)}
        </ul>
      </section>

      <section aria-labelledby="limits-heading" className="mt-12">
        <h2 id="limits-heading" className="font-display text-3xl font-semibold">How much it visits</h2>
        <ul className="mt-4 list-disc space-y-2 pl-6">
          {LIMITS.map((item) => <li key={item}>{item}</li>)}
        </ul>
      </section>

      <section aria-labelledby="robots-heading" className="mt-12">
        <h2 id="robots-heading" className="font-display text-3xl font-semibold">Opting out with robots.txt</h2>
        <p className="mt-4">
          JanusBot reads <code className="font-mono text-sm">/robots.txt</code> and follows the
          group for <code className="font-mono text-sm">JanusBot</code>, or the{" "}
          <code className="font-mono text-sm">*</code> group when there is none. Wildcards
          (<code className="font-mono text-sm">*</code> and <code className="font-mono text-sm">$</code>)
          are supported. To keep it off your whole site:
        </p>
        <pre className="mt-4 overflow-x-auto rounded-sm border border-rule bg-surface p-4 font-mono text-sm">
          <code>{"User-agent: JanusBot\nDisallow: /"}</code>
        </pre>
        <p className="mt-4">
          robots.txt is read before any page is requested, including the address someone submits
          and every address it redirects to, so a disallowed page is never loaded. If robots.txt
          cannot be reached because of a server error or a network failure, JanusBot loads no
          pages on that site.
        </p>
      </section>

      <section aria-labelledby="contact-heading" className="mt-12">
        <h2 id="contact-heading" className="font-display text-3xl font-semibold">Contact</h2>
        <p className="mt-4">
          To report a problem with JanusBot, open an issue on{" "}
          <a href={REPO_ISSUES} className="underline underline-offset-4">the Janus repository on GitHub</a>.
        </p>
      </section>
    </div>
  );
}
