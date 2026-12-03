/**
 * Environment for the web app. NEXT_PUBLIC_* values are inlined at build time, so each one is
 * read with a literal `process.env.NAME` (Next.js only replaces literal references).
 */

function required(name: string, value: string | undefined): string {
  if (!value) throw new Error(`${name} is not set (see .env.example)`);
  return value.replace(/\/+$/, "");
}

/** Values the browser may see. */
export const publicEnv = {
  get apiUrl(): string {
    return required("NEXT_PUBLIC_API_URL", process.env.NEXT_PUBLIC_API_URL);
  },
  get supabaseUrl(): string {
    return required("NEXT_PUBLIC_SUPABASE_URL", process.env.NEXT_PUBLIC_SUPABASE_URL);
  },
  get supabaseAnonKey(): string {
    return required("NEXT_PUBLIC_SUPABASE_ANON_KEY", process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY);
  },
};

/** Where server code reaches the API: `http://api:8000` inside compose, else the public URL. */
export function apiInternalUrl(): string {
  return (process.env.API_INTERNAL_URL || publicEnv.apiUrl).replace(/\/+$/, "");
}
