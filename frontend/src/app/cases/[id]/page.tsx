"use client";

import Link from "next/link";
import { useParams, useSearchParams } from "next/navigation";
import { DragEvent, Suspense, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { AppShell, useCurrentRole } from "@/components/AppShell";
import {
  DataClassBadge,
  formatBytes,
  formatTimestamp,
  JobStatusBadge,
} from "@/components/Badges";
import { buildDemoEvidenceItems } from "@/components/investigation/conversations/demoConversations";
import {
  buildConversationHref,
  buildTimelineHref,
  isDemoId,
} from "@/components/investigation/languageUtils";
import { api, ApiError, uploadEvidenceWithProgress } from "@/lib/api";
import type {
  CaseItem,
  CustodyEventItem,
  CustodyVerifyResult,
  EvidenceItem,
  JobItem,
} from "@/lib/types";

function CaseDetailContent() {
  const params = useParams<{ id: string }>();
  const searchParams = useSearchParams();
  const caseId = params.id;
  const evidenceParam = searchParams.get("evidence") ?? "";
  const demoParam = searchParams.get("demo") === "1";
  const role = useCurrentRole();
  const canWrite = role === "admin" || role === "investigator";

  const [caseData, setCaseData] = useState<CaseItem | null>(null);
  const [jobs, setJobs] = useState<JobItem[]>([]);
  const [evidenceList, setEvidenceList] = useState<EvidenceItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [dismissedDemoRef, setDismissedDemoRef] = useState(false);

  const [analyzing, setAnalyzing] = useState(false);
  const analyzingRef = useRef(false);

  // Drag-and-drop upload state
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const [dragActive, setDragActive] = useState(false);
  const [sourceLabel, setSourceLabel] = useState("");
  const [uploading, setUploading] = useState(false);
  const [uploadProgress, setUploadProgress] = useState(0);
  const [uploadMessage, setUploadMessage] = useState<string | null>(null);
  const [uploadError, setUploadError] = useState<string | null>(null);

  // Custody timeline & verify state
  const [selectedEvidence, setSelectedEvidence] = useState<EvidenceItem | null>(null);
  const [custodyEvents, setCustodyEvents] = useState<CustodyEventItem[]>([]);
  const [custodyLoading, setCustodyLoading] = useState(false);
  const [verifyResult, setVerifyResult] = useState<CustodyVerifyResult | null>(null);
  const [verifying, setVerifying] = useState(false);
  const [copiedHashId, setCopiedHashId] = useState<string | null>(null);
  const [dismissedMissingRef, setDismissedMissingRef] = useState(false);
  const autoSelectedEvidenceRef = useRef<string | null>(null);
  const evidenceCardRefs = useRef<Record<string, HTMLDivElement | null>>({});

  const loadAll = useCallback(async () => {
    setError(null);
    try {
      const [c, j, e] = await Promise.all([
        api<CaseItem>(`/api/v1/cases/${caseId}`),
        api<JobItem[]>(`/api/v1/cases/${caseId}/jobs`),
        api<EvidenceItem[]>(`/api/v1/cases/${caseId}/evidence`),
      ]);
      setCaseData(c);
      setJobs(j);
      setEvidenceList(e);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to load case");
    } finally {
      setLoading(false);
    }
  }, [caseId]);

  useEffect(() => {
    loadAll();
  }, [loadAll]);

  useEffect(() => {
    setDismissedDemoRef(false);
    setDismissedMissingRef(false);
  }, [evidenceParam, demoParam]);

  const demoEvidenceRef = useMemo<{
    requestedId: string;
    item: EvidenceItem | null;
  } | null>(() => {
    if (dismissedDemoRef) return null;
    const isSyntheticRef =
      isDemoId(evidenceParam) ||
      (demoParam && Boolean(evidenceParam) && !evidenceList.some((ev) => ev.id === evidenceParam));
    if (!isSyntheticRef) return null;
    const demoItems = buildDemoEvidenceItems(caseId);
    return {
      requestedId: evidenceParam,
      item: demoItems.find((ev) => ev.id === evidenceParam) ?? null,
    };
  }, [caseId, demoParam, dismissedDemoRef, evidenceList, evidenceParam]);

  const referencedLiveEvidence = useMemo<EvidenceItem | null>(() => {
    if (!evidenceParam || isDemoId(evidenceParam)) return null;
    return evidenceList.find((ev) => ev.id === evidenceParam) ?? null;
  }, [evidenceList, evidenceParam]);

  const missingLiveEvidenceRef =
    !loading &&
    !dismissedMissingRef &&
    Boolean(evidenceParam) &&
    !isDemoId(evidenceParam) &&
    !demoParam &&
    !referencedLiveEvidence;

  async function handleAnalyze() {
    if (analyzingRef.current || evidenceList.length === 0) return;
    analyzingRef.current = true;
    setAnalyzing(true);
    try {
      await api<JobItem>(`/api/v1/cases/${caseId}/analyze`, { method: "POST" });
      const updatedJobs = await api<JobItem[]>(`/api/v1/cases/${caseId}/jobs`);
      setJobs(updatedJobs);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to enqueue analysis");
    } finally {
      analyzingRef.current = false;
      setAnalyzing(false);
    }
  }

  async function handleFileUpload(file: File) {
    setUploadError(null);
    setUploadMessage(null);
    setUploading(true);
    setUploadProgress(0);

    try {
      const result = await uploadEvidenceWithProgress(
        caseId,
        file,
        { sourceLabel },
        (pct) => setUploadProgress(pct)
      );
      const childSummary =
        result.children.length > 0
          ? ` (+${result.children.length} extracted ZIP members)`
          : "";
      setUploadMessage(
        `${result.original_filename} stored (${result.deduplicated ? "deduplicated link" : "new blob"})${childSummary}`
      );
      setSourceLabel("");
      await loadAll();
    } catch (err) {
      setUploadError(err instanceof ApiError ? err.message : "Upload failed");
    } finally {
      setUploading(false);
    }
  }

  function handleDrop(event: DragEvent<HTMLDivElement>) {
    event.preventDefault();
    setDragActive(false);
    if (!canWrite || uploading) return;
    const file = event.dataTransfer.files?.[0];
    if (file) {
      void handleFileUpload(file);
    }
  }

  const loadCustody = useCallback(async (item: EvidenceItem) => {
    setSelectedEvidence(item);
    setVerifyResult(null);
    setCustodyLoading(true);
    try {
      const events = await api<CustodyEventItem[]>(
        `/api/v1/evidence/${item.id}/custody`
      );
      setCustodyEvents(events);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to load custody chain");
    } finally {
      setCustodyLoading(false);
    }
  }, []);

  useEffect(() => {
    if (!referencedLiveEvidence) return;
    if (autoSelectedEvidenceRef.current === referencedLiveEvidence.id) return;
    autoSelectedEvidenceRef.current = referencedLiveEvidence.id;
    void loadCustody(referencedLiveEvidence);
    const el = evidenceCardRefs.current[referencedLiveEvidence.id];
    if (el && typeof el.scrollIntoView === "function") {
      el.scrollIntoView({ behavior: "smooth", block: "center" });
    }
  }, [referencedLiveEvidence, loadCustody]);

  async function handleVerifyCustody() {
    if (!selectedEvidence) return;
    setVerifying(true);
    try {
      const res = await api<CustodyVerifyResult>(
        `/api/v1/evidence/${selectedEvidence.id}/custody/verify`
      );
      setVerifyResult(res);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Custody verification failed");
    } finally {
      setVerifying(false);
    }
  }

  async function handleCopyHash(id: string, hash: string) {
    try {
      await navigator.clipboard.writeText(hash);
      setCopiedHashId(id);
      setTimeout(() => setCopiedHashId((cur) => (cur === id ? null : cur)), 1500);
    } catch {
      // Clipboard unavailable
    }
  }

  if (loading) {
    return <p className="text-sm text-slate-600">Loading case workspace...</p>;
  }

  if (error && !caseData) {
    return (
      <div className="space-y-4">
        <div
          role="alert"
          className="rounded-lg border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-800"
        >
          {error}
        </div>
        <Link href="/cases" className="text-sm font-medium text-sky-700 hover:underline">
          &larr; Back to Cases
        </Link>
      </div>
    );
  }

  if (!caseData) return null;

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <Link href="/cases" className="text-xs font-medium text-slate-500 hover:text-slate-900">
              Cases
            </Link>
            <span className="text-xs text-slate-400">/</span>
            <span className="font-mono text-xs font-semibold text-slate-700">
              {caseData.case_number}
            </span>
            <DataClassBadge value={caseData.data_class} />
          </div>
          <h1 className="mt-1 text-2xl font-bold text-slate-900">
            {caseData.title || caseData.case_number}
          </h1>
          {caseData.description && (
            <p className="mt-1 text-sm text-slate-600">{caseData.description}</p>
          )}
          <p className="mt-2 text-xs text-slate-500">
            TZ: {caseData.tz} &middot; Date Order: {caseData.settings.dateOrder} &middot; Audio
            Max: {caseData.settings.audioMaxSec}s
          </p>
        </div>

        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={loadAll}
            className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm font-medium text-slate-700 hover:bg-slate-100"
          >
            Refresh
          </button>
          {canWrite && (
            <div className="flex flex-col items-end gap-1">
              <button
                type="button"
                onClick={handleAnalyze}
                disabled={analyzing || evidenceList.length === 0}
                title={
                  evidenceList.length === 0
                    ? "Upload evidence before running analysis."
                    : undefined
                }
                className="rounded-lg bg-slate-900 px-4 py-2 text-sm font-semibold text-white hover:bg-slate-800 disabled:cursor-not-allowed disabled:opacity-60"
              >
                {analyzing ? "Queueing..." : "Run Analysis"}
              </button>
              {evidenceList.length === 0 && (
                <span className="text-[11px] text-slate-500">
                  Upload evidence before running analysis.
                </span>
              )}
            </div>
          )}
        </div>
      </div>

      {error && (
        <div
          role="alert"
          className="rounded-lg border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-800"
        >
          {error}
        </div>
      )}

      {/* Investigation Modules */}
      <section
        aria-label="Investigation modules"
        className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs"
      >
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-base font-semibold text-slate-900">Investigation Modules</h2>
          <span className="text-xs text-slate-500">Case-scoped views</span>
        </div>
        <div className="mt-3 grid gap-3 sm:grid-cols-3">
          <Link
            href={`/cases/${encodeURIComponent(caseId)}/investigation/conversations`}
            className="rounded-lg border border-slate-200 bg-slate-50 p-3.5 transition hover:border-slate-400 hover:bg-white focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-slate-900"
          >
            <p className="text-sm font-semibold text-slate-900">Conversations &rarr;</p>
            <p className="mt-0.5 text-xs text-slate-600">
              Verbatim messages, scripts, normalized text, and source provenance.
            </p>
          </Link>
          <Link
            href={`/cases/${encodeURIComponent(caseId)}/investigation/timeline`}
            className="rounded-lg border border-slate-200 bg-slate-50 p-3.5 transition hover:border-slate-400 hover:bg-white focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-slate-900"
          >
            <p className="text-sm font-semibold text-slate-900">Investigation Timeline &rarr;</p>
            <p className="mt-0.5 text-xs text-slate-600">
              Chronological events, indicators, evidence links, and filters.
            </p>
          </Link>
          <Link
            href={`/cases/${encodeURIComponent(caseId)}/investigation/audit`}
            className="rounded-lg border border-slate-200 bg-slate-50 p-3.5 transition hover:border-slate-400 hover:bg-white focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-slate-900"
          >
            <p className="text-sm font-semibold text-slate-900">Case Audit Log &rarr;</p>
            <p className="mt-0.5 text-xs text-slate-600">
              Access, custody, analysis, and review activity (demo fixtures).
            </p>
          </Link>
        </div>
      </section>

      {demoEvidenceRef && (
        <section
          role="status"
          aria-label="Demonstration evidence reference"
          className="rounded-xl border border-amber-300 bg-amber-50 p-5 text-amber-950 shadow-xs"
        >
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div className="min-w-0 space-y-1">
              <p className="text-xs font-semibold uppercase tracking-wide text-amber-800">
                Demonstration Evidence Reference Preview
              </p>
              <h2 className="break-all text-base font-semibold text-amber-950">
                {demoEvidenceRef.item?.original_filename ?? demoEvidenceRef.requestedId}
              </h2>
              <p className="text-xs text-amber-900">
                Synthetic demonstration fixture referenced from an investigation view. It is{" "}
                <strong>not</strong> stored in backend Evidence Files or included in the live
                custody chain.
              </p>
            </div>
            <button
              type="button"
              onClick={() => setDismissedDemoRef(true)}
              className="shrink-0 rounded-lg border border-amber-400 bg-white px-3 py-1.5 text-xs font-semibold text-amber-950 hover:bg-amber-100"
            >
              Dismiss
            </button>
          </div>

          {demoEvidenceRef.item ? (
            <dl className="mt-3 grid gap-3 rounded-lg border border-amber-200 bg-white/80 p-3 text-xs sm:grid-cols-2 lg:grid-cols-4">
              <div>
                <dt className="text-amber-800">Reference ID</dt>
                <dd className="mt-0.5 break-all font-mono font-medium text-slate-900">
                  {demoEvidenceRef.item.id}
                </dd>
              </div>
              <div>
                <dt className="text-amber-800">Source Label</dt>
                <dd className="mt-0.5 font-medium text-slate-900">
                  {demoEvidenceRef.item.source_label ?? "Demo fixture"}
                </dd>
              </div>
              <div>
                <dt className="text-amber-800">File Type &amp; Size</dt>
                <dd className="mt-0.5 font-mono text-slate-900">
                  {demoEvidenceRef.item.file_type} &middot;{" "}
                  {formatBytes(demoEvidenceRef.item.file_size)}
                </dd>
              </div>
              <div>
                <dt className="text-amber-800">Processing Status</dt>
                <dd className="mt-0.5 font-medium capitalize text-slate-900">
                  {demoEvidenceRef.item.processing_status}
                </dd>
              </div>
              <div className="sm:col-span-2 lg:col-span-4">
                <dt className="text-amber-800">Placeholder SHA-256 (Synthetic)</dt>
                <dd className="mt-0.5 break-all font-mono text-[11px] text-slate-800">
                  {demoEvidenceRef.item.sha256_hash}
                </dd>
              </div>
            </dl>
          ) : (
            <p className="mt-3 rounded-lg border border-amber-200 bg-white/80 px-3 py-2 text-xs text-amber-900">
              No matching demonstration fixture was found for{" "}
              <span className="font-mono font-semibold">{demoEvidenceRef.requestedId}</span>.
            </p>
          )}

          <div className="mt-3 flex flex-wrap gap-2">
            <Link
              href={buildConversationHref(caseId, {
                evidenceId: demoEvidenceRef.requestedId,
                demo: true,
              })}
              className="inline-flex items-center rounded-lg bg-amber-900 px-3 py-1.5 text-xs font-semibold text-white hover:bg-amber-800"
            >
              Open in Conversations &rarr;
            </Link>
            <Link
              href={buildTimelineHref(caseId, {
                evidenceId: demoEvidenceRef.requestedId,
                demo: true,
              })}
              className="inline-flex items-center rounded-lg border border-amber-400 bg-white px-3 py-1.5 text-xs font-medium text-amber-950 hover:bg-amber-100"
            >
              Open in Timeline &rarr;
            </Link>
          </div>
        </section>
      )}

      {/* Investigation Analysis Modules */}
      <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 className="text-base font-semibold text-slate-900">
              Investigation Analysis
            </h2>
            <p className="mt-0.5 text-xs text-slate-500">
              Open case-scoped indicator findings, ML stage status, human review, or the
              draft report preview.
            </p>
          </div>
        </div>
        <div className="mt-3 grid gap-2 sm:grid-cols-2 lg:grid-cols-4">
          <Link
            href={`/cases/${encodeURIComponent(caseId)}/investigation/indicators`}
            className="rounded-lg border border-slate-200 bg-slate-50 px-3 py-2.5 text-xs font-semibold text-slate-800 hover:border-slate-300 hover:bg-slate-100"
          >
            Indicator Analysis &rarr;
          </Link>
          <Link
            href={`/cases/${encodeURIComponent(caseId)}/investigation/stage-analysis`}
            className="rounded-lg border border-slate-200 bg-slate-50 px-3 py-2.5 text-xs font-semibold text-slate-800 hover:border-slate-300 hover:bg-slate-100"
          >
            ML Stage Analysis &rarr;
          </Link>
          <Link
            href={`/cases/${encodeURIComponent(caseId)}/investigation/review`}
            className="rounded-lg border border-slate-200 bg-slate-50 px-3 py-2.5 text-xs font-semibold text-slate-800 hover:border-slate-300 hover:bg-slate-100"
          >
            Human Review &rarr;
          </Link>
          <Link
            href={`/cases/${encodeURIComponent(caseId)}/investigation/reports`}
            className="rounded-lg border border-slate-200 bg-slate-50 px-3 py-2.5 text-xs font-semibold text-slate-800 hover:border-slate-300 hover:bg-slate-100"
          >
            Investigation Reports &rarr;
          </Link>
        </div>
      </section>

      {/* Job Statuses */}
      <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
        <div className="flex items-center justify-between">
          <h2 className="text-base font-semibold text-slate-900">Job Queue Status</h2>
          <span className="text-xs text-slate-500">{jobs.length} jobs</span>
        </div>

        {jobs.length === 0 ? (
          <p className="mt-3 text-sm text-slate-500">No jobs enqueued for this case yet.</p>
        ) : (
          <div className="mt-3 overflow-x-auto">
            <table className="min-w-full divide-y divide-slate-200 text-left text-xs">
              <thead className="bg-slate-50 font-semibold text-slate-600 uppercase">
                <tr>
                  <th className="px-3 py-2">Type</th>
                  <th className="px-3 py-2">Queue Status</th>
                  <th className="px-3 py-2">Extraction Outcome</th>
                  <th className="px-3 py-2">Attempts</th>
                  <th className="px-3 py-2">Created</th>
                  <th className="px-3 py-2">Note</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-200">
                {jobs.map((job) => (
                  <tr key={job.id}>
                    <td className="px-3 py-2 font-mono font-semibold text-slate-800">
                      {job.type}
                    </td>
                    <td className="px-3 py-2">
                      <JobStatusBadge value={job.status} />
                    </td>
                    <td className="px-3 py-2">
                      {job.status_detail ? (
                        <span
                          className={`inline-flex rounded-md border px-2 py-0.5 font-medium ${
                            job.status_detail.severity === "error"
                              ? "border-rose-200 bg-rose-50 text-rose-800"
                              : "border-amber-200 bg-amber-50 text-amber-800"
                          }`}
                        >
                          {job.status_detail.code} ({job.status_detail.label})
                        </span>
                      ) : job.result_status ? (
                        <span className="font-mono text-slate-700">{job.result_status}</span>
                      ) : (
                        <span className="text-slate-400">—</span>
                      )}
                    </td>
                    <td className="px-3 py-2 text-slate-700">{job.attempts}</td>
                    <td className="px-3 py-2 text-slate-600">
                      {formatTimestamp(job.created_at, caseData.tz)}
                    </td>
                    <td className="px-3 py-2 text-rose-700">{job.error || "—"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {/* Drag & Drop Upload */}
      {canWrite && (
        <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
          <h2 className="text-base font-semibold text-slate-900">Upload Evidence</h2>
          <p className="mt-1 text-xs text-slate-500">
            Streamed with SHA-256 hashing and magic-signature validation (txt, jpg, png, pdf,
            wav/mp3/m4a/ogg, safe zip).
          </p>

          <div className="mt-3 max-w-sm">
            <label htmlFor="source-label" className="block text-xs font-medium text-slate-700">
              Source Label (optional)
            </label>
            <input
              id="source-label"
              type="text"
              value={sourceLabel}
              onChange={(e) => setSourceLabel(e.target.value)}
              placeholder="e.g. device_a_whatsapp"
              className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-1.5 text-sm focus:border-slate-900 focus:outline-none"
            />
          </div>

          <div
            onDragOver={(e) => {
              e.preventDefault();
              setDragActive(true);
            }}
            onDragLeave={() => setDragActive(false)}
            onDrop={handleDrop}
            className={`mt-4 flex flex-col items-center justify-center rounded-xl border-2 border-dashed p-6 text-center transition ${
              dragActive
                ? "border-slate-900 bg-slate-100"
                : "border-slate-300 bg-slate-50"
            }`}
          >
            <input
              ref={fileInputRef}
              type="file"
              className="sr-only"
              onChange={(e) => {
                const file = e.target.files?.[0];
                if (file) void handleFileUpload(file);
                e.target.value = "";
              }}
            />
            <p className="text-sm font-medium text-slate-800">
              Drag and drop an evidence file here
            </p>
            <button
              type="button"
              disabled={uploading}
              onClick={() => fileInputRef.current?.click()}
              className="mt-3 rounded-lg border border-slate-300 bg-white px-4 py-1.5 text-sm font-medium text-slate-800 hover:bg-slate-100 disabled:opacity-60"
            >
              {uploading ? "Uploading..." : "Select File"}
            </button>

            {uploading && (
              <div className="mt-4 w-full max-w-md">
                <div className="flex justify-between text-xs text-slate-600">
                  <span>Streaming upload</span>
                  <span>{uploadProgress}%</span>
                </div>
                <div className="mt-1 h-2 w-full overflow-hidden rounded-full bg-slate-200">
                  <div
                    className="h-full bg-slate-900 transition-all"
                    style={{ width: `${uploadProgress}%` }}
                  />
                </div>
              </div>
            )}
          </div>

          {uploadMessage && (
            <div className="mt-3 rounded-lg border border-emerald-200 bg-emerald-50 px-3 py-2 text-sm text-emerald-800">
              {uploadMessage}
            </div>
          )}
          {uploadError && (
            <div
              role="alert"
              className="mt-3 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-sm text-rose-800"
            >
              {uploadError}
            </div>
          )}
        </section>
      )}

      {/* Evidence List & Custody Timeline */}
      <div className="grid min-w-0 gap-6 lg:grid-cols-3">
        <section className="min-w-0 rounded-xl border border-slate-200 bg-white p-5 shadow-xs lg:col-span-2">
          <div className="flex items-center justify-between gap-2">
            <h2 className="text-base font-semibold text-slate-900">Evidence Files</h2>
            <span className="text-xs text-slate-500">{evidenceList.length} files</span>
          </div>

          {missingLiveEvidenceRef && (
            <div
              role="status"
              className="mt-3 flex flex-wrap items-center justify-between gap-2 rounded-lg border border-amber-300 bg-amber-50 px-3 py-2 text-xs text-amber-950"
            >
              <p className="min-w-0 break-all">
                Referenced evidence ID <code className="font-mono font-semibold">{evidenceParam}</code>{" "}
                was not found in this case.
              </p>
              <button
                type="button"
                onClick={() => setDismissedMissingRef(true)}
                className="shrink-0 rounded border border-amber-400 bg-white px-2 py-0.5 text-[11px] font-medium text-amber-950 hover:bg-amber-100"
              >
                Dismiss
              </button>
            </div>
          )}

          {evidenceList.length === 0 ? (
            <p className="mt-3 text-sm text-slate-500">No evidence uploaded yet.</p>
          ) : (
            <div className="mt-3 space-y-3">
              {evidenceList.map((item) => {
                const isSelected = selectedEvidence?.id === item.id;
                const isReferenced = referencedLiveEvidence?.id === item.id;
                return (
                  <div
                    key={item.id}
                    ref={(node) => {
                      evidenceCardRefs.current[item.id] = node;
                    }}
                    data-referenced={isReferenced ? "true" : "false"}
                    className={`rounded-lg border p-3.5 transition ${
                      isReferenced
                        ? "border-sky-600 bg-sky-50/50 ring-2 ring-sky-200"
                        : isSelected
                        ? "border-slate-900 bg-slate-50"
                        : "border-slate-200 bg-white"
                    }`}
                  >
                    <div className="flex flex-wrap items-start justify-between gap-2">
                      <div className="min-w-0">
                        <div className="flex flex-wrap items-center gap-2">
                          <p className="break-all text-sm font-semibold text-slate-900">
                            {item.original_filename}
                          </p>
                          {isReferenced && (
                            <span className="inline-flex items-center rounded border border-sky-300 bg-sky-100 px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide text-sky-900">
                              Referenced
                            </span>
                          )}
                        </div>
                        <p className="mt-0.5 text-xs text-slate-500">
                          Type: <span className="font-mono">{item.file_type}</span> &middot;{" "}
                          {formatBytes(item.file_size)} &middot; Status:{" "}
                          <span className="font-medium text-slate-800">
                            {item.processing_status}
                          </span>
                          {item.source_label ? ` · ${item.source_label}` : ""}
                          {item.parent_evidence_id ? " · Extracted from ZIP" : ""}
                        </p>
                      </div>
                      <button
                        type="button"
                        onClick={() => void loadCustody(item)}
                        className="shrink-0 rounded-md border border-slate-300 bg-white px-3 py-1 text-xs font-medium text-slate-800 hover:bg-slate-100"
                      >
                        Custody
                      </button>
                    </div>

                    <div className="mt-2 flex flex-wrap items-center gap-2 rounded bg-slate-100 px-2.5 py-1.5">
                      <span className="text-[11px] font-semibold text-slate-500 uppercase">
                        SHA-256
                      </span>
                      <code className="break-all font-mono text-xs text-slate-800">
                        {item.sha256_hash}
                      </code>
                      <button
                        type="button"
                        onClick={() => handleCopyHash(item.id, item.sha256_hash)}
                        className="ml-auto text-xs font-medium text-sky-700 hover:underline"
                      >
                        {copiedHashId === item.id ? "Copied" : "Copy"}
                      </button>
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </section>

        <section className="min-w-0 rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
          <div className="flex items-center justify-between gap-2">
            <h2 className="text-base font-semibold text-slate-900">Custody Timeline</h2>
            {selectedEvidence && (
              <button
                type="button"
                disabled={verifying}
                onClick={handleVerifyCustody}
                className="rounded-md bg-slate-900 px-3 py-1 text-xs font-semibold text-white hover:bg-slate-800 disabled:opacity-60"
              >
                {verifying ? "Verifying..." : "Verify"}
              </button>
            )}
          </div>

          {!selectedEvidence ? (
            <p className="mt-3 text-sm text-slate-500">
              Select &ldquo;Custody&rdquo; on an evidence item to inspect and verify its hash chain.
            </p>
          ) : (
            <div className="mt-3 space-y-3">
              <p className="truncate text-xs font-medium text-slate-700">
                File: {selectedEvidence.original_filename}
              </p>

              {verifyResult && (
                <div
                  role="status"
                  className={`rounded-lg border px-3 py-2 text-xs ${
                    verifyResult.valid
                      ? "border-emerald-200 bg-emerald-50 text-emerald-900"
                      : "border-rose-200 bg-rose-50 text-rose-900"
                  }`}
                >
                  {verifyResult.valid ? (
                    <p className="font-semibold">
                      Chain Verified ({verifyResult.event_count} events)
                    </p>
                  ) : (
                    <p className="font-semibold">
                      Verification Failed at seq #{verifyResult.failed_seq}
                    </p>
                  )}
                  {verifyResult.head_hash && (
                    <p className="mt-1 break-all font-mono text-[11px]">
                      Head: {verifyResult.head_hash}
                    </p>
                  )}
                </div>
              )}

              {custodyLoading ? (
                <p className="text-xs text-slate-500">Loading custody events...</p>
              ) : custodyEvents.length === 0 ? (
                <p className="text-xs text-slate-500">No custody events recorded.</p>
              ) : (
                <ol className="space-y-2 border-l-2 border-slate-200 pl-3">
                  {custodyEvents.map((ev) => (
                    <li key={ev.id} className="text-xs">
                      <p className="font-semibold text-slate-900">
                        #{ev.seq} {ev.action}
                      </p>
                      <p className="text-slate-500">
                        {formatTimestamp(ev.timestamp, caseData.tz)}
                      </p>
                      <p className="mt-0.5 break-all font-mono text-[11px] text-slate-600">
                        hash: {ev.event_hash.slice(0, 16)}&hellip;
                      </p>
                    </li>
                  ))}
                </ol>
              )}
            </div>
          )}
        </section>
      </div>
    </div>
  );
}

export default function CaseDetailPage() {
  return (
    <AppShell>
      <Suspense fallback={<p className="text-sm text-slate-600">Loading case workspace...</p>}>
        <CaseDetailContent />
      </Suspense>
    </AppShell>
  );
}
