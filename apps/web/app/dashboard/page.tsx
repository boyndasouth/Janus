import type { Metadata } from "next";

import { ScanHistory } from "@/components/dashboard/ScanHistory";
import { SignInButton } from "@/components/layout/AuthMenu";
import { CABINET } from "@/lib/copy/inspection";
import { serverCall } from "@/lib/server-api";
import { currentViewer } from "@/lib/supabase/server";

export const metadata: Metadata = { title: CABINET.title };
export const dynamic = "force-dynamic";

export default async function Dashboard() {
  const viewer = await currentViewer();
  if (!viewer) {
    return (
      <div className="mx-auto max-w-6xl px-4 py-16 sm:px-6">
        <h1 className="font-display text-4xl font-bold">{CABINET.title}</h1>
        <p className="mt-3 max-w-xl text-ink-soft">{CABINET.signedOut}</p>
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
      <h1 className="font-display text-4xl font-bold">{CABINET.title}</h1>
      <p className="mt-2 max-w-2xl text-ink-soft">{CABINET.intro(viewer.name)}</p>
      <ScanHistory first={first} />
    </div>
  );
}
