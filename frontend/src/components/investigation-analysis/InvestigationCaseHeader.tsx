"use client";

import Link from "next/link";
import { DataClassBadge } from "@/components/Badges";
import type { CaseItem } from "@/lib/types";

export type InvestigationModuleKey =
  | "indicators"
  | "stage-analysis"
  | "review"
  | "reports";

interface InvestigationCaseHeaderProps {
  caseId: string;
  caseData: CaseItem | null;
  activeModule: InvestigationModuleKey;
  title: string;
  subtitle: string;
  demoMode?: boolean;
  actions?: React.ReactNode;
}

const MODULE_LINKS: readonly { key: InvestigationModuleKey; label: string; slug: string }[] = [
  { key: "indicators", label: "Indicator Analysis", slug: "indicators" },
  { key: "stage-analysis", label: "ML Stage Analysis", slug: "stage-analysis" },
  { key: "review", label: "Human Review", slug: "review" },
  { key: "reports", label: "Investigation Reports", slug: "reports" },
];

export function InvestigationCaseHeader({
  caseId,
  caseData,
  activeModule,
  title,
  subtitle,
  demoMode = false,
  actions,
}: InvestigationCaseHeaderProps) {
  const encodedId = encodeURIComponent(caseId);

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2 text-xs">
            <Link
              href="/cases"
              className="font-medium text-slate-500 hover:text-slate-900 print:hidden"
            >
              Cases
            </Link>
            <span className="text-slate-400 print:hidden">/</span>
            <Link
              href={`/cases/${encodedId}`}
              className="font-mono font-semibold text-slate-700 hover:text-slate-900 hover:underline"
            >
              {caseData?.case_number || caseId}
            </Link>
            {caseData && <DataClassBadge value={caseData.data_class} />}
            {demoMode && (
              <span className="inline-flex items-center rounded-full border border-amber-300 bg-amber-100 px-2.5 py-0.5 font-semibold text-amber-950">
                Demo Preview Mode
              </span>
            )}
          </div>

          <h1 className="mt-1.5 text-2xl font-bold tracking-tight text-slate-900">
            {title}
          </h1>
          <p className="mt-1 max-w-3xl text-sm text-slate-600">{subtitle}</p>
          {caseData && (
            <p className="mt-1.5 text-xs text-slate-500">
              Case Title:{" "}
              <span className="font-medium text-slate-700">
                {caseData.title || caseData.case_number}
              </span>{" "}
              &middot; TZ: {caseData.tz}
            </p>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-2 print:hidden">
          <Link
            href={`/cases/${encodedId}`}
            className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs font-medium text-slate-700 hover:bg-slate-100"
          >
            &larr; Back to Case
          </Link>
          {actions}
        </div>
      </div>

      <nav
        aria-label="Investigation analysis modules"
        className="flex flex-wrap gap-2 border-b border-slate-200 pb-3 print:hidden"
      >
        {MODULE_LINKS.map((tab) => {
          const active = tab.key === activeModule;
          return (
            <Link
              key={tab.key}
              href={`/cases/${encodedId}/investigation/${tab.slug}`}
              aria-current={active ? "page" : undefined}
              className={`rounded-lg border px-3 py-1.5 text-xs font-semibold transition ${
                active
                  ? "border-slate-900 bg-slate-900 text-white"
                  : "border-slate-200 bg-white text-slate-700 hover:bg-slate-100 hover:text-slate-900"
              }`}
            >
              {tab.label}
            </Link>
          );
        })}
      </nav>

      {demoMode && (
        <div
          role="note"
          className="rounded-xl border border-amber-300 bg-amber-50 px-4 py-3 text-xs leading-relaxed text-amber-950"
        >
          <span className="font-semibold">Demonstration Fixture Active:</span>{" "}
          You are viewing synthetic sample data (`DEMO-FIXTURE-*` IDs) for UI
          preview only. These records are NOT from the backend API, are NOT real
          case evidence, and are NOT permanently saved.
        </div>
      )}
    </div>
  );
}