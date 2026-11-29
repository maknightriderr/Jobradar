export const AUTH_COOKIE = "jr_auth";

// Cookie value = SHA-256 of a secret + the password; changing either logs everyone out.
export async function authToken(password: string): Promise<string> {
  const data = new TextEncoder().encode(`${process.env.AUTH_SECRET ?? "jobradar"}:${password}`);
  const digest = await crypto.subtle.digest("SHA-256", data);
  return Array.from(new Uint8Array(digest), (b) => b.toString(16).padStart(2, "0")).join("");
}

export async function expectedToken(): Promise<string | null> {
  const pw = process.env.DASHBOARD_PASSWORD;
  return pw ? authToken(pw) : null;
}
