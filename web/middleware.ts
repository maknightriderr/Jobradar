import { NextResponse, type NextRequest } from "next/server";
import { AUTH_COOKIE, expectedToken } from "@/lib/auth";

export async function middleware(req: NextRequest) {
  const expected = await expectedToken();
  if (!expected) {
    return new NextResponse("Set DASHBOARD_PASSWORD in the environment to protect your resume data.", { status: 503 });
  }
  if (req.cookies.get(AUTH_COOKIE)?.value === expected) return NextResponse.next();
  const url = req.nextUrl.clone();
  url.pathname = "/login";
  url.search = "";
  return NextResponse.redirect(url);
}

export const config = {
  matcher: ["/((?!login|_next/static|_next/image|favicon.ico).*)"],
};
