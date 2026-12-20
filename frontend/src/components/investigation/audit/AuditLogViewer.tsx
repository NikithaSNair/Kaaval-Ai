"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { formatTimestamp } from "@/components/Badges";
import { InvestigationCaseHeader } from "@/components/investigation/InvestigationCaseHeader";
import {
  buildEvidenceHref,
  getDateRangeError,
  isAbortError,
  matchesDateRange,
  safeCsvCell,
} from "@/components/investigation/languageUtils";
import {
  type AuditActionType,
  type AuditResultStatus,
  buildDemoAuditEntries,
  DEMO_AUDIT_CASE_REF,
  DEMO_AUDIT_NOTICE,
  type DemoAuditLogEntry,
} from "@/components/investigation/audit/demoAuditLog";
import { api, ApiError } from "@/lib/api";
import { classifyApiError } from "@/lib/investigationApi";
import type { CaseItem } from "@/lib/types";

const ACTION_OPTIONS: Array<{ value: AuditActionType; label: string }> = [
  { value: "login", label: "Login & MFA" },
  { value: "case_creation", label: "Case Creation" },
  { value: "evidence_upload", label: "Evidence Upload" },
  { value: "evidence_access", label: "Evidence Access" },
  { value: "custody_verification", label: "Custody Verification" },
  { value: "analysis", label: "Analysis" },
  { value: "review", label: "Human Review" },
  { value: "report_generation", label: "Report Generation" },
];

const STATUS_BADGE_STYLE: Record<AuditResultStatus, string> = {
  success: "border-emerald-200 bg-emerald-50 text-emerald-800",
  warning: "border-amber-200 bg-amber-50 text-amber-900",
  denied: "border-rose-200 bg-rose-50 text-rose-900",
  failed: "border-rose-300 bg-rose-100 text-rose-950",
};

const ROLE_BADGE_STYLE: Record<DemoAuditLogEntry["role"], string> = {
  admin: "border-purple-200 bg-purple-50 text-purple-800",
  investigator: "border-sky-200 bg-sky-50 text-sky-800",
  viewer: "border-slate-200 bg-slate-100 text-slate-700",
};

export function AuditLogViewer() {
  const params = useParams<{ id: string }>();
  const caseId = params.id;

  const [caseData, setCaseData] = useState<CaseItem | null>(null);
  const [loadingCase, setLoadingCase] = useState(true);
  const [caseError, setCaseError] = useState<string | null>(null);
  const [searchQuery, setSearchQuery] = useState("");
  const [actionFilter, setActionFilter] = useState<AuditActionType | "all">("all");
  const [officerFilter, setOfficerFilter] = useState("all");
  const [statusFilter, setStatusFilter] = useState<AuditResultStatus | "all">("all");
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  const [selectedEntryId, setSelectedEntryId] = useState<string | null>(null);

  const requestSeqRef = useRef(0);
  const abortControllerRef = useRef<AbortController | null>(null);
  const dateRangeError = getDateRangeError(dateFrom, dateTo);

  useEffect(() => {
    return () => {
      requestSeqRef.current += 1;
      abortControllerRef.current?.abort();
    };
  }, []);

  const loadCaseContext = useCallback(async () => {
    const requestId = ++requestSeqRef.current;
    abortControllerRef.current?.abort();
    const controller = new AbortController();
    abortControllerRef.current = controller;

    setLoadingCase(true);
    setCaseError(null);
    try {
      const caseRes = await api<CaseItem>(`/api/v1/cases/${encodeURIComponent(caseId)}`, {
        signal: controller.signal,
      });
      if (requestId !== requestSeqRef.current) return;
      setCaseData(caseRes);
    } catch (err) {
      if (requestId !== requestSeqRef.current || isAbortError(err)) return;
      const classified = classifyApiError(err, "Failed to load case context.");
      setCaseData(null);
      setCaseError(
        err instanceof ApiError
          ? classified.message
          : "Unable to load live case metadata. Showing synthetic demonstration audit fixtures only."
      );
    } finally {
      if (requestId === requestSeqRef.current) {
        setLoadingCase(false);
      }
    }
  }, [caseId]);

  useEffect(() => {
    void loadCaseContext();
  }, [loadCaseContext]);

  const entries = useMemo(() => buildDemoAuditEntries(), []);

  const officerOptions = useMemo(() => {
    const set = new Set<string>();
    for (const entry of entries) {
      set.add(entry.officerName);
    }
    return Array.from(set).sort();
  }, [entries]);

  const filteredEntries = useMemo(() => {
    if (dateRangeError) return [];
    const q = searchQuery.trim().toLowerCase();
    return entries
      .filter((entry) => {
        if (actionFilter !== "all" && entry.action !== actionFilter) return false;
        if (officerFilter !== "all" && entry.officerName !== officerFilter) return false;
        if (statusFilter !== "all" && entry.status !== statusFilter) return false;
        if (!matchesDateRange(entry.timestamp, dateFrom, dateTo)) return false;
        if (q) {
          const haystack = [
            entry.officerName,
            entry.officerEmail,
            entry.officerId,
            entry.actionLabel,
            entry.resourceLabel,
            entry.caseReference,
            entry.summary,
          ]
            .join(" ")
            .toLowerCase();
          if (!haystack.includes(q)) return false;
        }
        return true;
      })
      .sort((a, b) => b.timestamp.localeCompare(a.timestamp));
  }, [entries, actionFilter, officerFilter, statusFilter, dateFrom, dateTo, dateRangeError, searchQuery]);

  useEffect(() => {
    if (filteredEntries.length === 0) {
      setSelectedEntryId(null);
      return;
    }
    if (!selectedEntryId || !filteredEntries.some((e) => e.id === selectedEntryId)) {
      setSelectedEntryId(filteredEntries[0].id);
    }
  }, [filteredEntries, selectedEntryId]);

  const selectedEntry = useMemo(
    () => filteredEntries.find((e) => e.id === selectedEntryId) ?? null,
    [filteredEntries, selectedEntryId]
  );

  function resetFilters() {
    setSearchQuery("");
    setActionFilter("all");
    setOfficerFilter("all");
    setStatusFilter("all");
    setDateFrom("");
    setDateTo("");
  }

  function exportFilteredCsv() {
    const header = [
      "timestamp",
      "officer_id",
      "officer_name",
      "role",
      "action",
      "resource",
      "case_reference",
      "status",
      "summary",
      "data_source",
    ];
    const rows = filteredEntries.map((entry) =>
      [
        entry.timestamp,
        entry.officerId,
        entry.officerName,
        entry.role,
        entry.actionLabel,
        entry.resourceLabel,
        entry.caseReference,
        entry.status,
        entry.summary,
        "DEMONSTRATION_DATA",
      ]
        .map(safeCsvCell)
        .join(",")
    );
    const csv = [header.join(","), ...rows].join("\n");
    const blob = new Blob([csv], { type: "text/csv;charset=utf-8;" });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = `DEMO_audit_log_${DEMO_AUDIT_CASE_REF}.csv`;
    link.click();
    URL.revokeObjectURL(url);
  }

  const caseTz = caseData?.tz || "Asia/Kolkata";
  const deniedCount = entries.filter((e) => e.status === "denied" || e.status === "failed").length;
  const warningCount = entries.filter((e) => e.status === "warning").length;

  return (
    <div className="min-w-0 space-y-6">
      <InvestigationCaseHeader
        caseId={caseId}
        caseData={caseData}
        activeTab="audit"
        title="Case Audit Log"
        subtitle="Track authentication, case lifecycle, evidence handling, custody verification, analysis execution, human reviews, and report exports."
        isDemoMode={true}
        onRefresh={() => void loadCaseContext()}
        refreshing={loadingCase}
      />

      <div
        role="status"
        className="rounded-xl border border-amber-300 bg-amber-50 px-4 py-3 text-sm text-amber-950"
      >
        <p>
          <strong className="font-semibold">Demonstration Data Only:</strong> {DEMO_AUDIT_NOTICE}
        </p>
      </div>

      {caseError && (
        <div
          role="alert"
          className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-900"
        >
          <p className="min-w-0 break-words">
            <strong className="font-semibold">Case context unavailable:</strong> {caseError}
          </p>
          <button
            type="button"
            onClick={() => void loadCaseContext()}
            className="shrink-0 rounded-lg border border-rose-300 bg-white px-3 py-1.5 text-xs font-medium text-rose-900 hover:bg-rose-100"
          >
            Retry
          </button>
        </div>
      )}

      {/* Summary Metrics */}
      <section className="grid grid-cols-2 gap-4 sm:grid-cols-4">
        <div className="rounded-xl border border-slate-200 bg-white p-4">
          <p className="text-xs text-slate-500">Total Demo Entries</p>
          <p className="mt-1 text-2xl font-bold text-slate-900">{entries.length}</p>
        </div>
        <div className="rounded-xl border border-slate-200 bg-white p-4">
          <p className="text-xs text-slate-500">Filtered Shown</p>
          <p className="mt-1 text-2xl font-bold text-slate-900">{filteredEntries.length}</p>
        </div>
        <div className="rounded-xl border border-slate-200 bg-white p-4">
          <p className="text-xs text-slate-500">Warnings</p>
          <p className="mt-1 text-2xl font-bold text-amber-700">{warningCount}</p>
        </div>
        <div className="rounded-xl border border-slate-200 bg-white p-4">
          <p className="text-xs text-slate-500">Denied / Failed</p>
          <p className="mt-1 text-2xl font-bold text-rose-700">{deniedCount}</p>
        </div>
      </section>

      {/* Filter Bar */}
      <section
        aria-label="Audit log filters"
        className="min-w-0 rounded-xl border border-slate-200 bg-white p-4 shadow-xs"
      >
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-6">
          <div className="min-w-0 sm:col-span-2 lg:col-span-2">
            <label htmlFor="audit-search" className="block text-[11px] font-semibold uppercase tracking-wide text-slate-500">
              Search Audit Trail
            </label>
            <input
              id="audit-search"
              type="search"
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              placeholder="Search officer, resource, action, summary..."
              className="mt-1 w-full min-w-0 rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 placeholder:text-slate-400 focus:border-slate-900 focus:outline-none"
            />
          </div>

          <div>
            <label htmlFor="audit-action" className="block text-[11px] font-semibold uppercase tracking-wide text-slate-500">
              Action
            </label>
            <select
              id="audit-action"
              value={actionFilter}
              onChange={(e) => setActionFilter(e.target.value as AuditActionType | "all")}
              className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-2.5 py-2 text-sm text-slate-900 focus:border-slate-900 focus:outline-none"
            >
              <option value="all">All actions</option>
              {ACTION_OPTIONS.map((opt) => (
                <option key={opt.value} value={opt.value}>
                  {opt.label}
                </option>
              ))}
            </select>
          </div>

          <div>
            <label htmlFor="audit-officer" className="block text-[11px] font-semibold uppercase tracking-wide text-slate-500">
              Officer / User
            </label>
            <select
              id="audit-officer"
              value={officerFilter}
              onChange={(e) => setOfficerFilter(e.target.value)}
              className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-2.5 py-2 text-sm text-slate-900 focus:border-slate-900 focus:outline-none"
            >
              <option value="all">All users</option>
              {officerOptions.map((o) => (
                <option key={o} value={o}>
                  {o}
                </option>
              ))}
            </select>
          </div>

          <div>
            <label htmlFor="audit-status" className="block text-[11px] font-semibold uppercase tracking-wide text-slate-500">
              Result
            </label>
            <select
              id="audit-status"
              value={statusFilter}
              onChange={(e) => setStatusFilter(e.target.value as AuditResultStatus | "all")}
              className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-2.5 py-2 text-sm text-slate-900 focus:border-slate-900 focus:outline-none"
            >
              <option value="all">All results</option>
              <option value="success">Success</option>
              <option value="warning">Warning</option>
              <option value="denied">Denied</option>
              <option value="failed">Failed</option>
            </select>
          </div>

          <div className="flex items-end gap-2">
            <button
              type="button"
              onClick={resetFilters}
              className="w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs font-medium text-slate-700 hover:bg-slate-100"
            >
              Clear
            </button>
            <button
              type="button"
              onClick={exportFilteredCsv}
              className="w-full rounded-lg bg-slate-900 px-3 py-2 text-xs font-semibold text-white hover:bg-slate-800"
            >
              Export CSV
            </button>
          </div>
        </div>

        <div className="mt-3 flex flex-wrap items-center gap-3 border-t border-slate-100 pt-3 text-xs text-slate-600">
          <label className="inline-flex items-center gap-1.5">
            <span className="font-medium text-slate-500">From:</span>
            <input
              type="date"
              value={dateFrom}
              max={dateTo || undefined}
              aria-invalid={Boolean(dateRangeError)}
              aria-describedby={dateRangeError ? "audit-date-error" : undefined}
              onChange={(e) => setDateFrom(e.target.value)}
              className={`rounded border bg-white px-2 py-1 text-xs text-slate-800 focus:outline-none ${
                dateRangeError
                  ? "border-rose-500 focus:border-rose-600"
                  : "border-slate-300 focus:border-slate-900"
              }`}
            />
          </label>
          <label className="inline-flex items-center gap-1.5">
            <span className="font-medium text-slate-500">To:</span>
            <input
              type="date"
              value={dateTo}
              min={dateFrom || undefined}
              aria-invalid={Boolean(dateRangeError)}
              aria-describedby={dateRangeError ? "audit-date-error" : undefined}
              onChange={(e) => setDateTo(e.target.value)}
              className={`rounded border bg-white px-2 py-1 text-xs text-slate-800 focus:outline-none ${
                dateRangeError
                  ? "border-rose-500 focus:border-rose-600"
                  : "border-slate-300 focus:border-slate-900"
              }`}
            />
          </label>
          <span className="text-slate-500">
            Timezone: <strong className="text-slate-700">{caseTz}</strong>
          </span>
        </div>

        {dateRangeError && (
          <p
            id="audit-date-error"
            role="alert"
            className="mt-3 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs font-medium text-rose-900"
          >
            {dateRangeError}
          </p>
        )}
      </section>

      <div className="grid min-w-0 gap-4 2xl:grid-cols-12">
        {/* Audit Table */}
        <section
          aria-label="Audit entries table"
          className="min-w-0 overflow-hidden rounded-xl border border-slate-200 bg-white 2xl:col-span-8"
        >
          {filteredEntries.length === 0 ? (
            <div className="p-10 text-center text-sm text-slate-500">
              {dateRangeError
                ? `${dateRangeError} Update the From or To date to view audit entries.`
                : "No audit log entries match the active filters."}
            </div>
          ) : (
            <div className="w-full overflow-x-auto">
              <table className="w-full table-auto text-left text-sm">
                <thead className="border-b border-slate-200 bg-slate-50 text-[11px] font-semibold uppercase tracking-wide text-slate-500">
                  <tr>
                    <th scope="col" className="px-3 py-2.5">Timestamp</th>
                    <th scope="col" className="px-3 py-2.5">Officer / User</th>
                    <th scope="col" className="px-3 py-2.5">Action</th>
                    <th scope="col" className="px-3 py-2.5">Resource</th>
                    <th scope="col" className="px-3 py-2.5">Case Ref</th>
                    <th scope="col" className="px-3 py-2.5">Result</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-slate-100">
                  {filteredEntries.map((entry) => {
                    const isSelected = entry.id === selectedEntryId;
                    const formattedTs = formatTimestamp(entry.timestamp, caseTz);
                    return (
                      <tr
                        key={entry.id}
                        data-selected={isSelected ? "true" : "false"}
                        onClick={() => setSelectedEntryId(entry.id)}
                        className={`cursor-pointer transition-colors ${
                          isSelected ? "bg-sky-50/70" : "hover:bg-slate-50"
                        }`}
                      >
                        <td className="px-3 py-2.5 font-mono text-xs text-slate-700">
                          <button
                            type="button"
                            aria-pressed={isSelected}
                            aria-label={`Select audit entry: ${entry.actionLabel} by ${entry.officerName} at ${formattedTs}`}
                            onClick={(e) => {
                              e.stopPropagation();
                              setSelectedEntryId(entry.id);
                            }}
                            className="rounded text-left hover:underline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-slate-900"
                          >
                            {formattedTs}
                          </button>
                        </td>
                        <td className="px-3 py-2.5">
                          <p className="break-words text-xs font-semibold text-slate-900">
                            {entry.officerName}
                          </p>
                          <p className="font-mono text-[11px] text-slate-500">
                            {entry.officerId}
                          </p>
                        </td>
                        <td className="px-3 py-2.5 text-xs font-medium text-slate-900">
                          {entry.actionLabel}
                        </td>
                        <td className="max-w-[220px] break-all px-3 py-2.5 font-mono text-xs text-slate-700">
                          {entry.resourceLabel}
                        </td>
                        <td className="whitespace-nowrap px-3 py-2.5 font-mono text-xs text-slate-600">
                          {entry.caseReference}
                        </td>
                        <td className="whitespace-nowrap px-3 py-2.5">
                          <span
                            className={`inline-flex items-center rounded border px-2 py-0.5 text-[11px] font-semibold capitalize ${STATUS_BADGE_STYLE[entry.status]}`}
                          >
                            {entry.status}
                          </span>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </section>

        {/* Audit Detail Panel */}
        <aside
          aria-label="Audit entry details"
          className="min-w-0 rounded-xl border border-slate-200 bg-white p-4 sm:p-5 2xl:col-span-4"
        >
          <div className="border-b border-slate-200 pb-3">
            <h2 className="text-xs font-semibold uppercase tracking-wide text-slate-600">
              Audit Entry Detail
            </h2>
          </div>

          {!selectedEntry ? (
            <p className="py-8 text-center text-sm text-slate-500">
              Select an audit row to inspect actor metadata, resource reference, and outcome.
            </p>
          ) : (
            <div className="mt-4 space-y-4 text-xs">
              <div className="flex flex-wrap items-center gap-2">
                <span
                  className={`inline-flex items-center rounded border px-2 py-0.5 font-semibold capitalize ${STATUS_BADGE_STYLE[selectedEntry.status]}`}
                >
                  {selectedEntry.status}
                </span>
                <span
                  className={`inline-flex items-center rounded border px-2 py-0.5 font-medium uppercase ${ROLE_BADGE_STYLE[selectedEntry.role]}`}
                >
                  {selectedEntry.role}
                </span>
                <span className="inline-flex items-center rounded border border-amber-200 bg-amber-50 px-2 py-0.5 font-semibold uppercase text-amber-900">
                  Demo Fixture
                </span>
              </div>

              <div>
                <p className="text-[11px] font-semibold uppercase tracking-wide text-slate-500">
                  Action
                </p>
                <p className="mt-1 text-sm font-semibold text-slate-900">
                  {selectedEntry.actionLabel}
                </p>
                <p className="mt-1 leading-relaxed text-slate-700">{selectedEntry.summary}</p>
              </div>

              <dl className="grid grid-cols-1 gap-3 border-t border-slate-100 pt-3 sm:grid-cols-2">
                <div className="min-w-0">
                  <dt className="text-slate-500">Timestamp ({caseTz})</dt>
                  <dd className="mt-0.5 break-words font-mono text-slate-900">
                    {formatTimestamp(selectedEntry.timestamp, caseTz)}
                  </dd>
                </div>
                <div className="min-w-0">
                  <dt className="text-slate-500">Case Reference</dt>
                  <dd className="mt-0.5 break-all font-mono text-slate-900">
                    {selectedEntry.caseReference}
                  </dd>
                </div>
                <div className="min-w-0 sm:col-span-2">
                  <dt className="text-slate-500">Officer / User</dt>
                  <dd className="mt-0.5 break-words font-medium text-slate-900">
                    {selectedEntry.officerName} ({selectedEntry.officerId})
                  </dd>
                  <dd className="break-all font-mono text-[11px] text-slate-500">
                    {selectedEntry.officerEmail}
                  </dd>
                </div>
                <div className="min-w-0 sm:col-span-2">
                  <dt className="text-slate-500">Resource</dt>
                  <dd className="mt-0.5 break-all font-mono text-slate-900">
                    {selectedEntry.resourceLabel}
                  </dd>
                  <dd className="text-[11px] text-slate-500">
                    Type: {selectedEntry.resourceType}
                  </dd>
                </div>
              </dl>

              {selectedEntry.evidenceId && (
                <div className="border-t border-slate-100 pt-3">
                  <Link
                    href={buildEvidenceHref(caseId, selectedEntry.evidenceId, { demo: true })}
                    className="inline-flex items-center rounded-lg bg-slate-900 px-3 py-1.5 text-xs font-semibold text-white hover:bg-slate-800"
                  >
                    Open Related Evidence &rarr;
                  </Link>
                </div>
              )}

              <div className="rounded-lg border border-slate-200 bg-slate-50 p-3 text-[11px] text-slate-600">
                <p className="font-semibold text-slate-700">Integration Note</p>
                <p className="mt-1">
                  Once a backend case audit endpoint is added (e.g. returning actor, action,
                  resource, status, timestamp, and case reference), replace{" "}
                  <code className="font-mono">buildDemoAuditEntries</code> inside this module.
                </p>
              </div>
            </div>
          )}
        </aside>
      </div>
    </div>
  );
}
