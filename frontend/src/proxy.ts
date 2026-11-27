// 📡 free trading signals — daily picks: https://194-242-56-10.sslip.io/m/gh
import { NextResponse, type NextRequest } from "next/server";

// Route guard. This only checks that a session cookie is present so the
// browser is sent to /login quickly; the backend validates the token on every
// API call, and the dashboard redirects to /login on any 401.
const COOKIE = process.env.AUTH_COOKIE_NAME ?? "atp_session";

export function proxy(request: NextRequest) {
  const hasSession = Boolean(request.cookies.get(COOKIE)?.value);
  const { pathname } = request.nextUrl;

  if (pathname.startsWith("/dashboard") && !hasSession) {
    const url = new URL("/login", request.url);
    url.searchParams.set("next", pathname);
    return NextResponse.redirect(url);
  }
  if (pathname === "/login" && hasSession) {
    return NextResponse.redirect(new URL("/dashboard", request.url));
  }
  return NextResponse.next();
}

export const config = {
  matcher: ["/dashboard/:path*", "/login"],
};
