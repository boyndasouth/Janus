import Link from "next/link";

export default function NotFound() {
  return (
    <div className="mx-auto max-w-6xl px-4 py-20 sm:px-6">
      <h1 className="font-display text-4xl font-semibold">Not found</h1>
      <p className="mt-3 max-w-xl text-ink-soft">
        This page or report does not exist, or the link is incomplete. Share links look like
        /r/ followed by a code.
      </p>
      <Link href="/" className="mt-6 inline-block underline underline-offset-4">
        Scan a site
      </Link>
    </div>
  );
}
