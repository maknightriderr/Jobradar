import { cookies } from "next/headers";
import { NextResponse } from "next/server";
import { SESSION_COOKIE, backendUrl, cookieOptions, sameOrigin } from "@/lib/session";

// Authenticated pass-through to the FastAPI backend (/api/v1/*). Only the path below /api/v1 is
// forwarded; cookies from the browser are never sent upstream, only the bearer token.
export const dynamic = "force-dynamic";
const SEGMENT = /^[A-Za-z0-9_.\-]+$/;
const FORWARD_RESPONSE_HEADERS = ["content-type", "content-disposition", "cache-control"];

async function handle(req: Request, ctx: { params: Promise<{ path: string[] }> }) {
  const { path } = await ctx.params;
  if (!path.length || path.some((s) => !SEGMENT.test(s) || s === "." || s === "..")) {
    return NextResponse.json({ detail: "Bad path" }, { status: 400 });
  }
  if (req.method !== "GET" && !sameOrigin(req)) return NextResponse.json({ detail: "Forbidden" }, { status: 403 });
  const token = (await cookies()).get(SESSION_COOKIE)?.value;
  if (!token) return NextResponse.json({ detail: "Not signed in" }, { status: 401 });

  const search = new URL(req.url).search;
  const headers: Record<string, string> = { authorization: `Bearer ${token}` };
  const ct = req.headers.get("content-type");
  if (ct) headers["content-type"] = ct;
  const xff = req.headers.get("x-forwarded-for");
  if (xff) headers["x-forwarded-for"] = xff;
  let upstream: Response;
  try {
    upstream = await fetch(`${backendUrl()}/api/v1/${path.join("/")}${search}`, {
      method: req.method,
      headers,
      body: ["GET", "HEAD"].includes(req.method) ? undefined : await req.arrayBuffer(),
      cache: "no-store",
      redirect: "manual",
    });
  } catch {
    return NextResponse.json({ detail: "The backend is not reachable" }, { status: 502 });
  }
  const out = new NextResponse(upstream.body, { status: upstream.status });
  for (const h of FORWARD_RESPONSE_HEADERS) {
    const v = upstream.headers.get(h);
    if (v) out.headers.set(h, v);
  }
  if (upstream.status === 401) out.cookies.set(SESSION_COOKIE, "", cookieOptions(0));
  return out;
}

export { handle as GET, handle as POST, handle as PUT, handle as DELETE, handle as PATCH };
