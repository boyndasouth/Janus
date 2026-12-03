import type { Metadata } from "next";

import { ScanLive } from "@/components/scan/ScanLive";

export const metadata: Metadata = { title: "Live scan" };

type Props = {
  params: Promise<{ id: string }>;
  searchParams: Promise<Record<string, string | string[] | undefined>>;
};

export default async function ScanPage({ params, searchParams }: Props) {
  const [{ id }, query] = await Promise.all([params, searchParams]);
  const slug = typeof query.slug === "string" && query.slug ? query.slug : null;
  return (
    <div className="mx-auto max-w-7xl px-4 sm:px-6">
      <ScanLive scanId={id} slug={slug} />
    </div>
  );
}
