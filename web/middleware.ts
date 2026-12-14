import { NextResponse, type NextRequest } from "next/server";

// Pages require a session cookie; the backend validates the token itself on every API call.
export function middleware(req: NextRequest) {
  if (req.cookies.get("cos_session")?.value) return NextResponse.next();
  const url = req.nextUrl.clone();
  url.pathname = "/login";
  url.search = "";
  return NextResponse.redirect(url);
}

export const config = {
  matcher: ["/((?!login|api/auth|api/backend|_next/static|_next/image|favicon.ico).*)"],
};
