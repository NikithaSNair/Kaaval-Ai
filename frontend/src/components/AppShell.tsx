"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useState,
} from "react";
import { api, ApiError } from "@/lib/api";
import { clearToken, getSessionClaims, getToken, isTokenValid } from "@/lib/auth";
import { logoutSession } from "@/lib/authService";
import type { UserProfile, UserRole } from "@/lib/types";

interface AppShellProps {
  children: React.ReactNode;
}

const AuthContext = createContext<UserProfile | null>(null);

const ROLE_BADGE_STYLE: Record<UserRole, string> = {
  admin: "bg-purple-100 text-purple-800 border-purple-200",
  investigator: "bg-sky-100 text-sky-800 border-sky-200",
  viewer: "bg-slate-100 text-slate-700 border-slate-200",
};

export function AppShell({ children }: AppShellProps) {
  const router = useRouter();
  const pathname = usePathname();
  const [user, setUser] = useState<UserProfile | null>(null);
  const [checking, setChecking] = useState(true);
  const [sessionError, setSessionError] = useState<string | null>(null);
  const [verifyAttempt, setVerifyAttempt] = useState(0);

  const retryVerification = useCallback(() => {
    setSessionError(null);
    setChecking(true);
    setVerifyAttempt((n) => n + 1);
  }, []);

  useEffect(() => {
    let cancelled = false;

    async function verifySession() {
      const token = getToken();
      if (!isTokenValid(token)) {
        clearToken();
        router.replace("/login");
        return;
      }

      try {
        const profile = await api<UserProfile>("/api/v1/auth/me");
        if (!cancelled) {
          setUser(profile);
          setSessionError(null);
          setChecking(false);
        }
      } catch (err) {
        if (cancelled) return;
        if (err instanceof ApiError && err.status === 401) {
          clearToken();
          router.replace("/login");
          return;
        }
        const message =
          err instanceof ApiError
            ? err.message
            : "Unable to verify session with server. Check connectivity and try again.";
        setSessionError(message);
        setChecking(false);
      }
    }

    void verifySession();
    return () => {
      cancelled = true;
    };
  }, [router, verifyAttempt]);

  async function handleSignOut() {
    await logoutSession();
    router.replace("/login");
  }

  if (checking) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-slate-50">
        <p className="text-sm font-medium text-slate-600">Verifying session...</p>
      </div>
    );
  }

  if (sessionError || !user) {
    return (
      <div className="flex min-h-screen items-center justify-center bg-slate-50 px-4">
        <div
          role="alert"
          className="w-full max-w-md rounded-xl border border-rose-200 bg-white p-6 shadow-xs"
        >
          <h1 className="text-base font-semibold text-slate-900">
            Session verification failed
          </h1>
          <p className="mt-2 text-sm text-rose-700">
            {sessionError || "Unable to verify authenticated session."}
          </p>
          <div className="mt-5 flex flex-wrap items-center gap-3">
            <button
              type="button"
              onClick={retryVerification}
              className="rounded-lg bg-slate-900 px-4 py-2 text-sm font-semibold text-white hover:bg-slate-800"
            >
              Retry
            </button>
            <button
              type="button"
              onClick={handleSignOut}
              className="rounded-lg border border-slate-300 bg-white px-4 py-2 text-sm font-medium text-slate-700 hover:bg-slate-100"
            >
              Sign out
            </button>
          </div>
        </div>
      </div>
    );
  }

  const canWrite = user.role === "admin" || user.role === "investigator";

  return (
    <AuthContext.Provider value={user}>
      <div className="min-h-screen bg-slate-50">
      <header className="border-b border-slate-200 bg-white">
        <div className="mx-auto flex max-w-6xl items-center justify-between px-4 py-3 sm:px-6">
          <div className="flex items-center gap-6">
            <Link
              href="/cases"
              className="text-base font-semibold tracking-tight text-slate-900"
            >
              Kaaval AI
            </Link>
            <nav aria-label="Primary navigation" className="flex items-center gap-4 text-sm">
              <Link
                href="/cases"
                className={`rounded-md px-2.5 py-1.5 font-medium transition ${
                  pathname.startsWith("/cases")
                    ? "bg-slate-900 text-white"
                    : "text-slate-600 hover:bg-slate-100 hover:text-slate-900"
                }`}
              >
                Cases
              </Link>
              {canWrite ? (
                <span className="hidden rounded-md bg-emerald-50 px-2 py-1 text-xs font-medium text-emerald-700 sm:inline-block">
                  Ingest &amp; Analyze Enabled
                </span>
              ) : (
                <span className="hidden rounded-md bg-slate-100 px-2 py-1 text-xs font-medium text-slate-600 sm:inline-block">
                  Read-only Access
                </span>
              )}
              {user.role === "admin" && (
                <span className="hidden rounded-md bg-purple-50 px-2 py-1 text-xs font-medium text-purple-700 sm:inline-block">
                  Admin Privileges
                </span>
              )}
              {user.is_demo && (
                <span className="hidden rounded-md border border-amber-200 bg-amber-50 px-2 py-1 text-xs font-medium text-amber-800 sm:inline-block">
                  Demo Account
                </span>
              )}
            </nav>
          </div>

          <div className="flex items-center gap-3">
            <div className="hidden text-right sm:block">
              <p className="text-xs font-medium text-slate-800">
                {user.email}
                {user.officer_id ? ` · ${user.officer_id}` : ""}
              </p>
              {user.organisation && (
                <p className="text-[11px] text-slate-500">{user.organisation}</p>
              )}
            </div>
            <span
              className={`rounded-full border px-2.5 py-0.5 text-xs font-semibold uppercase ${ROLE_BADGE_STYLE[user.role]}`}
            >
              {user.role}
            </span>
            <button
              type="button"
              onClick={handleSignOut}
              className="rounded-md border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-100 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-slate-900"
            >
              Sign out
            </button>
          </div>
        </div>
      </header>

      <main className="mx-auto max-w-6xl px-4 py-6 sm:px-6">{children}</main>
      </div>
    </AuthContext.Provider>
  );
}

export function useCurrentUser(): UserProfile | null {
  return useContext(AuthContext);
}

export function useCurrentRole(): UserRole | null {
  const ctxUser = useContext(AuthContext);
  if (ctxUser?.role) return ctxUser.role;
  const claims = getSessionClaims();
  return claims?.role ?? null;
}
