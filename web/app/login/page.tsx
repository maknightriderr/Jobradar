"use client";

import { useActionState } from "react";
import { login } from "@/lib/actions";

export default function LoginPage() {
  const [state, action, pending] = useActionState(login, null);
  return (
    <main className="flex min-h-screen items-center justify-center px-4">
      <form action={action} className="card w-full max-w-sm space-y-4">
        <h1 className="text-xl font-bold text-indigo-600">JobRadar</h1>
        <div>
          <label className="label" htmlFor="password">
            Password
          </label>
          <input id="password" name="password" type="password" className="input" autoFocus required />
        </div>
        {state && !state.ok && <p className="text-sm text-red-600">{state.message}</p>}
        <button className="btn w-full" disabled={pending}>
          {pending ? "Checking…" : "Log in"}
        </button>
      </form>
    </main>
  );
}
