import { type NextRequest, NextResponse } from "next/server";

import { requestOrigin } from "@/lib/origin";
import { serverSupabase } from "@/lib/supabase/server";

/** POST only (a form button): signing out is a state change, never a link. */
export async function POST(request: NextRequest) {
  const supabase = await serverSupabase();
  await supabase.auth.signOut();
  return NextResponse.redirect(new URL("/?signed_out=1", requestOrigin(request)), 303);
}
