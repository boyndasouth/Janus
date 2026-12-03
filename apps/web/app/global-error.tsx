"use client";

import Link from "next/link";

/** An error in the root layout itself: a minimal page with its own <html>, and no details. */
export default function GlobalError({ reset }: { error: Error & { digest?: string }; reset: () => void }) {
  return (
    <html lang="en">
      <body style={{ fontFamily: "system-ui, sans-serif", margin: "4rem auto", maxWidth: "40rem", padding: "0 1rem", color: "#1a1a1a", background: "#f6f2e9" }}>
        <main>
          <h1>Something went wrong</h1>
          <p>Janus could not load this page. Please try again in a minute.</p>
          <p>
            <button type="button" onClick={reset} style={{ font: "inherit", textDecoration: "underline", background: "none", border: 0, padding: 0, cursor: "pointer" }}>
              Try again
            </button>
            {" · "}
            <Link href="/">Go to the start page</Link>
          </p>
        </main>
      </body>
    </html>
  );
}
