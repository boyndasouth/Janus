import type { Metadata } from "next";

import { ScanHistory } from "@/components/dashboard/ScanHistory";
import { SignInButton } from "@/components/layout/AuthMenu";
import { serverCall } from "@/lib/server-api";
import { currentViewer } from "@/lib/supabase/server";

export const metadata: Metadata = { title: "Your scans" };
export const dynamic = "force-dynamic";

export default async function Dashboard() {
  const viewer = await currentViewer();
  if (!viewer) {
    return (
      <div className="mx-auto max-w-6xl px-4 py-16 sm:px-6">
        <h1 className="font-display text-4xl font-semibold">Your scans</h1>
        <p className="mt-3 max-w-xl text-ink-soft">
          Sign in with GitHub to keep a history of your scans, share report links with your team,
          and audit up to 15 pages per scan.
        </p>
        <div className="mt-6">
          <SignInButton next="/dashboard" />
        </div>
      </div>
    );
  }
  const first = await serverCall((api) => api.GET("/api/me/scans", { params: { query: { limit: 20 } } }), {
    token: viewer.token,
  });
  return (
    <div className="mx-auto max-w-6xl px-4 py-12 sm:px-6">
      <h1 className="font-display text-4xl font-semibold">Your scans</h1>
      <p className="mt-2 text-ink-soft">Signed in as {viewer.name}. Share links open a read-only report.</p>
      <ScanHistory first={first} />
    </div>
  );
}
