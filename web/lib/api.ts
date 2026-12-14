"use client";

import { useCallback, useEffect, useRef, useState } from "react";

export class ApiError extends Error {
  constructor(public status: number, message: string, public code?: string) {
    super(message);
  }
}

function messageOf(detail: unknown): { message: string; code?: string } {
  if (!detail) return { message: "Request failed" };
  if (typeof detail === "string") return { message: detail };
  if (Array.isArray(detail)) return { message: detail.map((d) => d?.msg ?? String(d)).join("; ") };
  if (typeof detail === "object" && detail !== null && "message" in detail) {
    const d = detail as { message: string; code?: string };
    return { message: d.message, code: d.code };
  }
  return { message: JSON.stringify(detail) };
}

export async function api<T = unknown>(path: string, init: RequestInit & { json?: unknown } = {}): Promise<T> {
  const { json, ...rest } = init;
  const res = await fetch(`/api/backend/${path.replace(/^\/+/, "")}`, {
    ...rest,
    headers: json !== undefined ? { "content-type": "application/json", ...(rest.headers ?? {}) } : rest.headers,
    body: json !== undefined ? JSON.stringify(json) : rest.body,
    cache: "no-store",
  });
  if (res.status === 401 && typeof window !== "undefined") {
    window.location.href = "/login";
  }
  const data = res.headers.get("content-type")?.includes("json") ? await res.json() : await res.text();
  if (!res.ok) {
    const { message, code } = messageOf((data as { detail?: unknown })?.detail ?? data);
    throw new ApiError(res.status, message, code);
  }
  return data as T;
}

/** Fetch + optional polling ("real-time" agent updates without websockets). */
export function useApi<T>(path: string | null, opts: { refreshMs?: number } = {}) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(Boolean(path));
  const alive = useRef(true);

  const load = useCallback(async () => {
    if (!path) return;
    try {
      const d = await api<T>(path);
      if (alive.current) {
        setData(d);
        setError(null);
      }
    } catch (e) {
      if (alive.current) setError((e as Error).message);
    } finally {
      if (alive.current) setLoading(false);
    }
  }, [path]);

  useEffect(() => {
    alive.current = true;
    setLoading(Boolean(path));
    load();
    if (!opts.refreshMs) return () => void (alive.current = false);
    const id = setInterval(() => {
      if (document.visibilityState === "visible") load();
    }, opts.refreshMs);
    return () => {
      alive.current = false;
      clearInterval(id);
    };
  }, [load, opts.refreshMs, path]);

  return { data, error, loading, reload: load, setData };
}

export function qs(params: Record<string, string | number | boolean | null | undefined>): string {
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v !== null && v !== undefined && v !== "") p.set(k, String(v));
  const s = p.toString();
  return s ? `?${s}` : "";
}
