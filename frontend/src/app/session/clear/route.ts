// 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
import { NextResponse, type NextRequest } from "next/server";

// Clears a stale/expired session cookie and returns to /login. Without this,
// an expired cookie would bounce between /login and /dashboard.
const COOKIE = process.env.AUTH_COOKIE_NAME ?? "atp_session";

export function GET(request: NextRequest) {
  const res = NextResponse.redirect(new URL("/login", request.url));
  res.cookies.delete(COOKIE);
  return res;
}
