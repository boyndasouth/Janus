import type { Metadata } from "next";

import { CompareLoader } from "@/components/compare/CompareLoader";

export const metadata: Metadata = { title: "Compare scans" };

type Props = {
  params: Promise<{ id: string }>;
  searchParams: Promise<Record<string, string | string[] | undefined>>;
};

function one(value: string | string[] | undefined): string | null {
  return typeof value === "string" && value ? value : null;
}

export default async function ComparePage({ params, searchParams }: Props) {
  const [{ id }, query] = await Promise.all([params, searchParams]);
  return (
    <div className="mx-auto max-w-5xl px-4 sm:px-6">
      <CompareLoader
        scanId={id}
        withId={one(query.with)}
        slug={one(query.slug)}
        withSlug={one(query.with_slug)}
      />
    </div>
  );
}
