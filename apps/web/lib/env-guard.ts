/**
 * Secret keys must never reach the browser. NEXT_PUBLIC_* values are inlined into the client
 * bundle, and the web app never needs the Supabase secret key at all, so both are refused.
 */

const SECRET_NAMES = ["SUPABASE_SERVICE_ROLE_KEY", "SUPABASE_SECRET_KEY"];

function jwtRole(value: string): string | undefined {
  const parts = value.split(".");
  if (parts.length !== 3 || !parts[1]) return undefined;
  try {
    const json = atob(parts[1].replace(/-/g, "+").replace(/_/g, "/"));
    const claims: unknown = JSON.parse(json);
    if (claims && typeof claims === "object" && "role" in claims) {
      return String((claims as { role: unknown }).role);
    }
  } catch {
    return undefined;
  }
  return undefined;
}

/** Why `value` looks like a secret key, or undefined. */
export function secretReason(value: string): string | undefined {
  if (value.startsWith("sb_secret_")) return "a Supabase secret key (sb_secret_…)";
  if (jwtRole(value) === "service_role") return "a JWT with role service_role";
  return undefined;
}

export function assertPublicEnvIsSafe(env: Record<string, string | undefined>): void {
  const problems: string[] = [];
  for (const [name, value] of Object.entries(env)) {
    if (!value) continue;
    if (SECRET_NAMES.includes(name)) {
      problems.push(`${name} is set; the web app must not receive the Supabase secret key`);
    } else if (name.startsWith("NEXT_PUBLIC_")) {
      const why = secretReason(value);
      if (why) problems.push(`${name} looks like ${why}; it would be exposed to browsers`);
    }
  }
  if (problems.length) {
    throw new Error(`Unsafe environment:\n- ${problems.join("\n- ")}`);
  }
}
