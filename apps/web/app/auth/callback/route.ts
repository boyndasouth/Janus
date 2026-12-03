import { type NextRequest, NextResponse } from "next/server";

import { requestOrigin } from "@/lib/origin";
import { safeNext } from "@/lib/safe-next";
import { serverSupabase } from "@/lib/supabase/server";

/** GitHub OAuth (PKCE) lands here: exchange the code for a session cookie, then go back. */
export async function GET(request: NextRequest) {
  const { searchParams } = request.nextUrl;
  const origin = requestOrigin(request);
  const next = safeNext(searchParams.get("next"));
  const code = searchParams.get("code");
  if (code) {
    const supabase = await serverSupabase();
    const { error } = await supabase.auth.exchangeCodeForSession(code);
    if (!error) return NextResponse.redirect(new URL(next, origin));
  }
  return NextResponse.redirect(new URL("/?auth=failed", origin));
}
