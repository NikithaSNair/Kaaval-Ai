"use client";

import Link from "next/link";
import { DataClassBadge } from "@/components/Badges";
import type { CaseItem } from "@/lib/types";

export type InvestigationTab = "conversations" | "timeline" | "audit";

interface InvestigationCaseHeaderProps {
  caseId: string;
  caseData: CaseItem | null;
  activeTab: InvestigationTab;
  title: string;
  subtitle: string;
  isDemoMode?: boolean;
  onRefresh?: () => void;
  refreshing?: boolean;
}

const TABS: Array<{ id: InvestigationTab; label: string; segment: string }> = [
  { id: "conversations", label: "Conversations", segment: "conversations" },
  { id: "timeline", label: "Investigation Timeline", segment: "timeline" },
  { id: "audit", label: "Case Audit Log", segment: "audit" },
];

/**
 * Case-scoped header shared across the three assigned investigation routes.
 * Does NOT modify AppShell.tsx or global navigation.
 */
export function InvestigationCaseHeader({
  caseId,
  caseData,
  activeTab,
  title,
  subtitle,
  isDemoMode = false,
  onRefresh,
  refreshing = false,
}: InvestigationCaseHeaderProps) {
  const caseHref = `/cases/${encodeURIComponent(caseId)}`;

  return (
    <header className="space-y-4">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div className="min-w-0">
          <nav aria-label="Breadcrumb" className="flex flex-wrap items-center gap-2 text-xs">
            <Link
              href="/cases"
              className="font-medium text-slate-500 hover:text-slate-900"
            >
              Cases
            </Link>
            <span className="text-slate-400" aria-hidden="true">
              /
            </span>
            <Link
              href={caseHref}
              className="font-mono font-semibold text-slate-700 hover:text-sky-700 hover:underline"
            >
              {caseData?.case_number ?? caseId.slice(0, 12)}
            </Link>
            {caseData && <DataClassBadge value={caseData.data_class} />}
            <span className="text-slate-400" aria-hidden="true">
              /
            </span>
            <span className="font-medium text-slate-900">{title}</span>
            {isDemoMode && (
              <span className="inline-flex items-center rounded-md border border-amber-300 bg-amber-50 px-2 py-0.5 text-[11px] font-semibold uppercase tracking-wide text-amber-900">
                Demonstration Data
              </span>
            )}
          </nav>

          <h1 className="mt-1.5 text-2xl font-bold tracking-tight text-slate-900">
            {title}
          </h1>
          <p className="mt-1 text-sm text-slate-600">{subtitle}</p>
          {caseData && (
            <p className="mt-1.5 text-xs text-slate-500">
              Case: <span className="font-medium text-slate-700">{caseData.title || caseData.case_number}</span>
              {" · "}TZ: {caseData.tz}
              {" · "}Status: <span className="capitalize">{caseData.status}</span>
            </p>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <Link
            href={caseHref}
            className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs font-medium text-slate-700 hover:bg-slate-100 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-slate-900"
          >
            <svg
              aria-hidden="true"
              className="h-3.5 w-3.5"
              viewBox="0 0 24 24"
              fill="none"
              stroke="currentColor"
              strokeWidth="2"
              strokeLinecap="round"
              strokeLinejoin="round"
            >
              <path d="M19 12H5" />
              <path d="m12 19-7-7 7-7" />
            </svg>
            Back to Case Workspace
          </Link>
          {onRefresh && (
            <button
              type="button"
              onClick={onRefresh}
              disabled={refreshing}
              className="inline-flex items-center gap-1.5 rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs font-medium text-slate-700 hover:bg-slate-100 disabled:opacity-60 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-slate-900"
            >
              {refreshing ? "Refreshing..." : "Refresh"}
            </button>
          )}
        </div>
      </div>

      <nav
        aria-label="Investigation workspace modules"
        className="flex flex-wrap items-center gap-1 border-b border-slate-200"
      >
        {TABS.map((tab) => {
          const isActive = tab.id === activeTab;
          const href = `/cases/${encodeURIComponent(caseId)}/investigation/${tab.segment}`;
          return (
            <Link
              key={tab.id}
              href={href}
              aria-current={isActive ? "page" : undefined}
              className={`-mb-px border-b-2 px-3.5 py-2.5 text-sm font-medium transition-colors ${
                isActive
                  ? "border-slate-900 text-slate-900"
                  : "border-transparent text-slate-600 hover:border-slate-300 hover:text-slate-900"
              }`}
            >
              {tab.label}
            </Link>
          );
        })}
      </nav>
    </header>
  );
}
