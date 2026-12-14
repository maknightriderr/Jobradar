import { NextResponse } from "next/server";
import { SESSION_COOKIE, backendUrl, cookieOptions, sameOrigin } from "@/lib/session";

export async function POST(req: Request) {
  if (!sameOrigin(req)) return NextResponse.json({ detail: "Forbidden" }, { status: 403 });
  const body = await req.json().catch(() => null);
  if (!body?.email || !body?.password) return NextResponse.json({ detail: "Email and password required" }, { status: 422 });
  let r: Response;
  try {
    r = await fetch(`${backendUrl()}/api/v1/auth/login`, {
      method: "POST",
      headers: {
        "content-type": "application/json",
        "x-forwarded-for": req.headers.get("x-forwarded-for") ?? "",
      },
      body: JSON.stringify({ email: String(body.email), password: String(body.password) }),
      cache: "no-store",
    });
  } catch {
    return NextResponse.json({ detail: "The backend is not reachable" }, { status: 502 });
  }
  const data = await r.json().catch(() => ({}));
  if (!r.ok) return NextResponse.json({ detail: data.detail ?? "Login failed" }, { status: r.status });
  const res = NextResponse.json({ user: data.user });
  res.cookies.set(SESSION_COOKIE, data.access_token, cookieOptions(data.expires_in ?? 43200));
  return res;
}
