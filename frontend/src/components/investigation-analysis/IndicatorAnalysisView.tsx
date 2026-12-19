"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  CategoryBadge,
  formatTimestamp,
  PriorityBadge,
  ReviewStatusBadge,
  StaleEvidenceBadge,
  StrengthBadge,
} from "@/components/Badges";
import { api } from "@/lib/api";
import { classifyApiError, listFindings } from "@/lib/investigationApi";
import {
  APPROVED_INDICATORS,
  INDICATOR_NON_PROOF_DISCLAIMER,
} from "@/lib/investigation-analysis/constants";
import { DEMO_INDICATORS } from "@/lib/investigation-analysis/demoFixtures";
import type { DemoIndicatorFixture } from "@/lib/investigation-analysis/localTypes";
import { createLatestRequestGuard } from "@/lib/investigation-analysis/logic";
import type {
  ApprovedIndicatorCategory,
  CaseItem,
  FindingRead,
  FindingReviewStatus,
} from "@/lib/types";
import { EmptyUnavailableState, LoadingState } from "./EmptyUnavailableState";
import { EvidenceSourceDrawer } from "./EvidenceSourceDrawer";
import { InvestigationCaseHeader } from "./InvestigationCaseHeader";

interface IndicatorAnalysisViewProps {
  caseId: string;
}

type TriggerFilter = "all" | "triggered" | "not_triggered";

type DrawerTarget =
  | { kind: "live"; title: string; finding: FindingRead }
  | { kind: "demo"; title: string; fixture: DemoIndicatorFixture }
  | null;

export function IndicatorAnalysisView({ caseId }: IndicatorAnalysisViewProps) {
  const [caseData, setCaseData] = useState<CaseItem | null>(null);
  const [findings, setFindings] = useState<FindingRead[]>([]);
  const [totalFindings, setTotalFindings] = useState(0);
  const [loading, setLoading] = useState(true);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [demoMode, setDemoMode] = useState(false);

  const [searchQuery, setSearchQuery] = useState("");
  const [triggerFilter, setTriggerFilter] = useState<TriggerFilter>("all");
  const [reviewFilter, setReviewFilter] = useState<"all" | FindingReviewStatus>("all");
  const [staleOnly, setStaleOnly] = useState(false);
  const [drawerTarget, setDrawerTarget] = useState<DrawerTarget>(null);

  const requestGuardRef = useRef(createLatestRequestGuard());

  const loadData = useCallback(async () => {
    const requestId = requestGuardRef.current.next();
    setLoading(true);
    setErrorMessage(null);
    try {
      const [caseRes, findingsRes] = await Promise.all([
        api<CaseItem>(`/api/v1/cases/${encodeURIComponent(caseId)}`),
        listFindings(caseId, { limit: 200, offset: 0 }),
      ]);
      if (!requestGuardRef.current.isLatest(requestId)) return;
      setCaseData(caseRes);
      setFindings(findingsRes.items);
      setTotalFindings(findingsRes.total);
    } catch (err) {
      if (!requestGuardRef.current.isLatest(requestId)) return;
      const classified = classifyApiError(
        err,
        "Unable to load deterministic indicator findings from the backend API."
      );
      setErrorMessage(classified.message);
      setCaseData(null);
      setFindings([]);
      setTotalFindings(0);
    } finally {
      if (requestGuardRef.current.isLatest(requestId)) {
        setLoading(false);
      }
    }
  }, [caseId]);

  useEffect(() => {
    const guard = requestGuardRef.current;
    // Clear previous case state immediately when caseId changes
    setCaseData(null);
    setFindings([]);
    setTotalFindings(0);
    setDrawerTarget(null);
    setErrorMessage(null);
    void loadData();
    return () => {
      guard.invalidate();
    };
  }, [loadData]);

  const liveByCategory = useMemo(() => {
    const map = new Map<ApprovedIndicatorCategory, FindingRead[]>();
    for (const item of APPROVED_INDICATORS) {
      map.set(item.key, []);
    }
    for (const finding of findings) {
      const key = finding.indicator_type as ApprovedIndicatorCategory;
      if (map.has(key)) {
        map.get(key)!.push(finding);
      }
    }
    return map;
  }, [findings]);

  const visibleLiveRows = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    return APPROVED_INDICATORS.map((def) => {
      const allForDef = liveByCategory.get(def.key) ?? [];
      const matchingFindings = allForDef.filter((f) => {
        if (reviewFilter !== "all" && f.review_status !== reviewFilter) return false;
        if (staleOnly && !f.evidence_stale) return false;
        if (q) {
          const hay = [
            def.title,
            def.key,
            def.description,
            f.description ?? "",
            f.detector_type,
            f.id,
          ]
            .join(" ")
            .toLowerCase();
          if (!hay.includes(q)) return false;
        }
        return true;
      });
      const triggered = allForDef.length > 0;
      return { def, allForDef, matchingFindings, triggered };
    }).filter(({ def, triggered, matchingFindings }) => {
      if (triggerFilter === "triggered" && !triggered) return false;
      if (triggerFilter === "not_triggered" && triggered) return false;
      if (reviewFilter !== "all" && matchingFindings.length === 0) return false;
      if (staleOnly && matchingFindings.length === 0) return false;
      if (q) {
        const defMatches = `${def.title} ${def.key} ${def.description}`
          .toLowerCase()
          .includes(q);
        if (!defMatches && matchingFindings.length === 0) return false;
      }
      return true;
    });
  }, [liveByCategory, reviewFilter, searchQuery, staleOnly, triggerFilter]);

  const visibleDemoRows = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    return APPROVED_INDICATORS.map((def) => {
      const fixture = DEMO_INDICATORS.find((d) => d.indicatorType === def.key) ?? null;
      return { def, fixture };
    }).filter(({ def, fixture }) => {
      const triggered = Boolean(fixture?.triggered);
      if (triggerFilter === "triggered" && !triggered) return false;
      if (triggerFilter === "not_triggered" && triggered) return false;
      if (reviewFilter !== "all" && fixture?.reviewStatus !== reviewFilter) return false;
      if (staleOnly) return false;
      if (q) {
        const hay = `${def.title} ${def.key} ${def.description} ${fixture?.explanation ?? ""}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }, [reviewFilter, searchQuery, staleOnly, triggerFilter]);

  const liveTriggeredCategoryCount = useMemo(
    () =>
      APPROVED_INDICATORS.filter((def) => (liveByCategory.get(def.key)?.length ?? 0) > 0)
        .length,
    [liveByCategory]
  );

  const demoTriggeredCount = useMemo(
    () => DEMO_INDICATORS.filter((d) => d.triggered).length,
    []
  );

  const encodedCaseId = encodeURIComponent(caseId);

  return (
    <div className="space-y-6">
      <InvestigationCaseHeader
        caseId={caseId}
        caseData={caseData}
        activeModule="indicators"
        title="Indicator Analysis"
        subtitle="Deterministic rule-engine indicators (rules-v1) across the seven approved behavioral categories. Kept separate from ML stage predictions and human review decisions."
        demoMode={demoMode}
        actions={
          <>
            <button
              type="button"
              onClick={() => {
                setDrawerTarget(null);
                setDemoMode((cur) => !cur);
              }}
              className={`rounded-lg border px-3 py-2 text-xs font-semibold transition ${
                demoMode
                  ? "border-amber-400 bg-amber-100 text-amber-950 hover:bg-amber-200"
                  : "border-slate-300 bg-white text-slate-700 hover:bg-slate-100"
              }`}
            >
              {demoMode ? "Exit Demo Preview" : "Preview Demo Fixture"}
            </button>
            <button
              type="button"
              onClick={() => void loadData()}
              disabled={loading}
              className="rounded-lg bg-slate-900 px-3 py-2 text-xs font-semibold text-white hover:bg-slate-800 disabled:opacity-60"
            >
              Refresh Live Data
            </button>
          </>
        }
      />

      <div
        role="note"
        className="rounded-xl border border-slate-300 bg-white px-4 py-3 text-xs leading-relaxed text-slate-700 shadow-xs"
      >
        <span className="font-semibold text-slate-900">Important Interpretation Notice:</span>{" "}
        {INDICATOR_NON_PROOF_DISCLAIMER}
      </div>

      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
          <p className="text-xs font-medium text-slate-500">Approved Rule Categories</p>
          <p className="mt-1 text-2xl font-bold text-slate-900">
            {APPROVED_INDICATORS.length}
          </p>
          <p className="mt-0.5 text-[11px] text-slate-500">Deterministic rule engine</p>
        </div>

        <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
          <p className="text-xs font-medium text-slate-500">
            {demoMode ? "Triggered (Demo)" : "Categories Triggered"}
          </p>
          <p className="mt-1 text-2xl font-bold text-slate-900">
            {demoMode
              ? demoTriggeredCount
              : loading || errorMessage
              ? "—"
              : liveTriggeredCategoryCount}
          </p>
          <p className="mt-0.5 text-[11px] text-slate-500">
            {demoMode ? "Synthetic preview only" : "Out of 7 categories"}
          </p>
        </div>

        <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
          <p className="text-xs font-medium text-slate-500">
            {demoMode ? "Data Source" : "Returned Finding Records"}
          </p>
          <p className="mt-1 text-2xl font-bold text-slate-900">
            {demoMode ? "DEMO" : loading || errorMessage ? "—" : totalFindings}
          </p>
          <p className="mt-0.5 text-[11px] text-slate-500">
            {demoMode ? "Not real case evidence" : "From /api/v1/cases/{id}/findings"}
          </p>
        </div>

        <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
          <p className="text-xs font-medium text-slate-500">Authority Status</p>
          <p className="mt-1 text-sm font-semibold text-slate-900">Advisory Signal</p>
          <p className="mt-0.5 text-[11px] text-slate-500">
            Requires human review before adjudication
          </p>
        </div>
      </div>

      <section className="rounded-xl border border-slate-200 bg-white p-4 shadow-xs">
        <div className="grid gap-3 md:grid-cols-4">
          <div>
            <label
              htmlFor="indicator-search"
              className="block text-xs font-medium text-slate-700"
            >
              Search Indicators
            </label>
            <input
              id="indicator-search"
              type="text"
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              placeholder="e.g. secrecy, location..."
              className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-1.5 text-sm focus:border-slate-900 focus:outline-none"
            />
          </div>

          <div>
            <label
              htmlFor="trigger-filter"
              className="block text-xs font-medium text-slate-700"
            >
              Trigger Status
            </label>
            <select
              id="trigger-filter"
              value={triggerFilter}
              onChange={(e) => setTriggerFilter(e.target.value as TriggerFilter)}
              className="mt-1 block w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm focus:border-slate-900 focus:outline-none"
            >
              <option value="all">All 7 categories</option>
              <option value="triggered">Triggered only</option>
              <option value="not_triggered">Not triggered only</option>
            </select>
          </div>

          <div>
            <label
              htmlFor="review-filter"
              className="block text-xs font-medium text-slate-700"
            >
              Review Status
            </label>
            <select
              id="review-filter"
              value={reviewFilter}
              onChange={(e) =>
                setReviewFilter(e.target.value as "all" | FindingReviewStatus)
              }
              className="mt-1 block w-full rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm focus:border-slate-900 focus:outline-none"
            >
              <option value="all">All statuses</option>
              <option value="pending">Pending</option>
              <option value="accepted">Accepted</option>
              <option value="rejected">Rejected</option>
              <option value="needs_review">Needs Review</option>
            </select>
          </div>

          <div className="flex flex-col justify-end gap-2">
            <label className="inline-flex items-center gap-2 text-xs font-medium text-slate-700">
              <input
                type="checkbox"
                checked={staleOnly}
                onChange={(e) => setStaleOnly(e.target.checked)}
                className="h-4 w-4 rounded border-slate-300 text-slate-900"
              />
              Evidence stale only
            </label>
            <button
              type="button"
              onClick={() => {
                setSearchQuery("");
                setTriggerFilter("all");
                setReviewFilter("all");
                setStaleOnly(false);
              }}
              className="w-fit text-xs font-medium text-slate-600 hover:text-slate-900 hover:underline"
            >
              Clear filters
            </button>
          </div>
        </div>
      </section>

      {demoMode ? (
        <section className="space-y-4">
          {visibleDemoRows.length === 0 ? (
            <EmptyUnavailableState
              title="No demo indicator rows match your filters"
              description="Try clearing the search text or changing the trigger/review filter."
            />
          ) : (
            visibleDemoRows.map(({ def, fixture }) => {
              const triggered = Boolean(fixture?.triggered);
              return (
                <article
                  key={def.key}
                  className="rounded-xl border border-amber-200 bg-white p-5 shadow-xs"
                >
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div className="space-y-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <CategoryBadge value={def.key} />
                        <span className="font-mono text-xs text-slate-500">{def.key}</span>
                        <span
                          className={`inline-flex items-center rounded-full border px-2.5 py-0.5 text-xs font-semibold ${
                            triggered
                              ? "border-amber-300 bg-amber-50 text-amber-900"
                              : "border-slate-200 bg-slate-100 text-slate-600"
                          }`}
                        >
                          {triggered ? "Triggered (Demo)" : "Not Triggered (Demo)"}
                        </span>
                        {fixture && <ReviewStatusBadge value={fixture.reviewStatus} />}
                        {fixture?.strengthBand && (
                          <StrengthBadge
                            band={fixture.strengthBand}
                            strength={fixture.strength ?? undefined}
                          />
                        )}
                      </div>
                      <h2 className="text-base font-semibold text-slate-900">{def.title}</h2>
                      <p className="text-sm text-slate-600">{def.description}</p>
                      <p className="text-xs text-slate-500">Caveat: {def.caveat}</p>
                    </div>

                    {fixture && (
                      <button
                        type="button"
                        onClick={() =>
                          setDrawerTarget({
                            kind: "demo",
                            title: `${def.title} (${fixture.id})`,
                            fixture,
                          })
                        }
                        className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-100"
                      >
                        Inspect Messages ({fixture.supportingMessages.length})
                      </button>
                    )}
                  </div>

                  {fixture && (
                    <div className="mt-4 rounded-lg border border-amber-100 bg-amber-50/50 p-3 text-xs text-slate-700">
                      <p>{fixture.explanation}</p>
                      <p className="mt-1 font-mono text-[11px] text-slate-500">
                        Fixture ID: {fixture.id} &middot; Source Evidence:{" "}
                        {fixture.evidenceFiles.length > 0
                          ? fixture.evidenceFiles.map((e) => e.evidenceId).join(", ")
                          : "None linked"}
                      </p>
                    </div>
                  )}
                </article>
              );
            })
          )}
        </section>
      ) : loading ? (
        <LoadingState label="Loading deterministic indicator findings for this case..." />
      ) : errorMessage ? (
        <EmptyUnavailableState
          tone="error"
          title="Could not load indicator findings from the backend API"
          description={`${errorMessage} Make sure the backend server is running and you are signed in to this case. You can also switch to Demo Preview Mode to inspect the interface using clearly separated synthetic sample data.`}
          action={
            <>
              <button
                type="button"
                onClick={() => void loadData()}
                className="rounded-lg bg-slate-900 px-3 py-2 text-xs font-semibold text-white hover:bg-slate-800"
              >
                Retry Live API
              </button>
              <button
                type="button"
                onClick={() => {
                  setDrawerTarget(null);
                  setDemoMode(true);
                }}
                className="rounded-lg border border-amber-400 bg-amber-100 px-3 py-2 text-xs font-semibold text-amber-950 hover:bg-amber-200"
              >
                Preview Demo Fixture
              </button>
            </>
          }
        />
      ) : (
        <section className="space-y-4">
          {totalFindings > findings.length && (
            <div
              role="note"
              className="rounded-xl border border-sky-200 bg-sky-50 px-4 py-2.5 text-xs text-sky-900"
            >
              Showing the first {findings.length} of {totalFindings} returned findings for
              this case.
            </div>
          )}

          {findings.length === 0 && (
            <EmptyUnavailableState
              tone="unavailable"
              title="No triggered rule-engine findings recorded for this case yet"
              description="Either analysis has not been run on this case's evidence yet, or no deterministic rules matched the extracted messages. All seven approved categories are still listed below for transparency."
              action={
                <Link
                  href={`/cases/${encodedCaseId}`}
                  className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs font-semibold text-slate-800 hover:bg-slate-100"
                >
                  Open Case Evidence &amp; Run Analysis
                </Link>
              }
            />
          )}

          {visibleLiveRows.length === 0 ? (
            <EmptyUnavailableState
              title="No indicators match your current filters"
              description="Clear or adjust the filters above to inspect all seven approved indicator categories."
            />
          ) : (
            visibleLiveRows.map(({ def, allForDef, matchingFindings, triggered }) => {
              const displayList =
                reviewFilter !== "all" || staleOnly || searchQuery.trim()
                  ? matchingFindings
                  : allForDef;

              return (
                <article
                  key={def.key}
                  className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs"
                >
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div className="space-y-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <CategoryBadge value={def.key} />
                        <span className="font-mono text-xs text-slate-500">{def.key}</span>
                        <span
                          className={`inline-flex items-center rounded-full border px-2.5 py-0.5 text-xs font-semibold ${
                            triggered
                              ? "border-amber-300 bg-amber-50 text-amber-900"
                              : "border-slate-200 bg-slate-100 text-slate-600"
                          }`}
                        >
                          {triggered ? `Triggered (${allForDef.length})` : "Not Triggered"}
                        </span>
                      </div>
                      <h2 className="text-base font-semibold text-slate-900">{def.title}</h2>
                      <p className="text-sm text-slate-600">{def.description}</p>
                      <p className="text-xs text-slate-500">Caveat: {def.caveat}</p>
                    </div>
                  </div>

                  {!triggered ? (
                    <p className="mt-3 rounded-lg border border-slate-200 bg-slate-50 px-3 py-2 text-xs text-slate-600">
                      No deterministic rule-engine finding was returned for{" "}
                      <span className="font-mono">{def.key}</span> in this case.
                    </p>
                  ) : (
                    <div className="mt-4 space-y-3">
                      {displayList.map((finding) => (
                        <div
                          key={finding.id}
                          className="rounded-lg border border-slate-200 bg-slate-50 p-4"
                        >
                          <div className="flex flex-wrap items-start justify-between gap-3">
                            <div className="space-y-1.5">
                              <div className="flex flex-wrap items-center gap-2">
                                <PriorityBadge value={finding.priority} />
                                <ReviewStatusBadge value={finding.review_status} />
                                <StrengthBadge
                                  band={finding.strength_band}
                                  strength={finding.detection_strength}
                                />
                                {finding.evidence_stale && (
                                  <StaleEvidenceBadge staleAt={finding.evidence_stale_at} />
                                )}
                              </div>
                              <p className="text-xs text-slate-700">
                                {finding.description ||
                                  "No additional rule description supplied by the detector."}
                              </p>
                              <div className="flex flex-wrap gap-x-4 gap-y-1 font-mono text-[11px] text-slate-500">
                                <span>Finding ID: {finding.id}</span>
                                <span>Detector: {finding.detector_type}</span>
                                <span>
                                  Detected: {formatTimestamp(finding.detected_at, caseData?.tz)}
                                </span>
                                <span>
                                  Messages: {finding.provenance.source_messages_total}
                                </span>
                                <span>
                                  Evidence Files: {finding.provenance.evidence_files.length}
                                </span>
                              </div>
                              {finding.provenance.evidence_files.length > 0 && (
                                <p className="text-[11px] text-slate-600">
                                  Source Evidence:{" "}
                                  {finding.provenance.evidence_files
                                    .map((ev) => ev.original_filename)
                                    .join(", ")}
                                </p>
                              )}
                            </div>

                            <div className="flex flex-wrap items-center gap-2">
                              <button
                                type="button"
                                onClick={() =>
                                  setDrawerTarget({
                                    kind: "live",
                                    title: `${def.title} (${finding.id})`,
                                    finding,
                                  })
                                }
                                className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-100"
                              >
                                Inspect Evidence
                              </button>
                              <Link
                                href={`/cases/${encodedCaseId}/investigation/review`}
                                className="rounded-lg bg-slate-900 px-3 py-1.5 text-xs font-semibold text-white hover:bg-slate-800"
                              >
                                Review Finding
                              </Link>
                            </div>
                          </div>
                        </div>
                      ))}
                    </div>
                  )}
                </article>
              );
            })
          )}
        </section>
      )}

      <EvidenceSourceDrawer
        open={drawerTarget !== null}
        onClose={() => setDrawerTarget(null)}
        title={drawerTarget?.title ?? ""}
        caseId={caseId}
        timeZone={caseData?.tz}
        isDemo={drawerTarget?.kind === "demo"}
        evidenceStale={
          drawerTarget?.kind === "live" ? drawerTarget.finding.evidence_stale : false
        }
        evidenceStaleAt={
          drawerTarget?.kind === "live" ? drawerTarget.finding.evidence_stale_at : null
        }
        liveMessages={
          drawerTarget?.kind === "live"
            ? drawerTarget.finding.provenance.source_messages
            : []
        }
        liveEvidenceFiles={
          drawerTarget?.kind === "live"
            ? drawerTarget.finding.provenance.evidence_files
            : []
        }
        snapshots={
          drawerTarget?.kind === "live"
            ? drawerTarget.finding.provenance.evidence_snapshots
            : []
        }
        demoMessages={
          drawerTarget?.kind === "demo" ? drawerTarget.fixture.supportingMessages : []
        }
        demoEvidenceFiles={
          drawerTarget?.kind === "demo" ? drawerTarget.fixture.evidenceFiles : []
        }
      />
    </div>
  );
}