"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  CategoryBadge,
  DataClassBadge,
  formatBytes,
  formatTimestamp,
  INDICATOR_CATEGORY_LABELS,
  PriorityBadge,
  ReviewStatusBadge,
  StrengthBadge,
} from "@/components/Badges";
import { api } from "@/lib/api";
import {
  classifyApiError,
  listEntities,
  listFindings,
  listMessages,
  listTimelineEvents,
} from "@/lib/investigationApi";
import {
  AI_NON_AUTHORITY_DISCLAIMER,
  INDICATOR_NON_PROOF_DISCLAIMER,
  ML_STAGE_LABEL_META,
} from "@/lib/investigation-analysis/constants";
import {
  DEMO_INDICATORS,
  DEMO_ML_STAGES,
} from "@/lib/investigation-analysis/demoFixtures";
import type { ReportSectionAvailability } from "@/lib/investigation-analysis/localTypes";
import {
  buildDraftReportExportPayload,
  computeReportSectionStatuses,
  createLatestRequestGuard,
  type FetchState,
} from "@/lib/investigation-analysis/logic";
import type {
  ApprovedIndicatorCategory,
  CaseItem,
  CustodyVerifyResult,
  EntityLinkRead,
  EntityRead,
  EvidenceItem,
  FindingRead,
  MessageRead,
  TimelineEventRead,
} from "@/lib/types";
import { LoadingState } from "./EmptyUnavailableState";
import { InvestigationCaseHeader } from "./InvestigationCaseHeader";
import { MultilingualText } from "./MultilingualText";

interface InvestigationReportViewProps {
  caseId: string;
}

const MESSAGES_DISPLAY_LIMIT = 10;
const ENTITIES_DISPLAY_LIMIT = 20;
const TIMELINE_DISPLAY_LIMIT = 20;

const AVAILABILITY_STYLE: Record<
  ReportSectionAvailability,
  { label: string; className: string }
> = {
  live: {
    label: "Live API Data",
    className: "border-emerald-200 bg-emerald-50 text-emerald-900",
  },
  partial: {
    label: "Partial Data",
    className: "border-sky-200 bg-sky-50 text-sky-900",
  },
  unavailable: {
    label: "Unavailable",
    className: "border-slate-300 bg-slate-100 text-slate-700",
  },
  demo: {
    label: "Demo Fixture",
    className: "border-amber-300 bg-amber-100 text-amber-950",
  },
};

function SectionBadge({ status }: { status: ReportSectionAvailability }) {
  const meta = AVAILABILITY_STYLE[status];
  return (
    <span
      className={`inline-flex items-center rounded-full border px-2 py-0.5 text-[11px] font-semibold ${meta.className}`}
    >
      {meta.label}
    </span>
  );
}

function SectionHeading({
  number,
  id,
  title,
  status,
}: {
  number: number;
  id: string;
  title: string;
  status: ReportSectionAvailability;
}) {
  return (
    <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 pb-2.5">
      <h2 id={id} className="text-base font-bold text-slate-900">
        {number}. {title}
      </h2>
      <SectionBadge status={status} />
    </div>
  );
}

export function InvestigationReportView({ caseId }: InvestigationReportViewProps) {
  const [loading, setLoading] = useState(true);
  const [demoMode, setDemoMode] = useState(false);
  const [generatedAt, setGeneratedAt] = useState<string>("");

  const [caseStatus, setCaseStatus] = useState<FetchState>("error");
  const [evidenceStatus, setEvidenceStatus] = useState<FetchState>("error");
  const [messagesStatus, setMessagesStatus] = useState<FetchState>("error");
  const [entitiesStatus, setEntitiesStatus] = useState<FetchState>("error");
  const [timelineStatus, setTimelineStatus] = useState<FetchState>("error");
  const [findingsStatus, setFindingsStatus] = useState<FetchState>("error");

  const [caseData, setCaseData] = useState<CaseItem | null>(null);
  const [evidence, setEvidence] = useState<EvidenceItem[]>([]);
  const [messages, setMessages] = useState<MessageRead[]>([]);
  const [messagesTotal, setMessagesTotal] = useState(0);
  const [entities, setEntities] = useState<EntityRead[]>([]);
  const [entitiesTotal, setEntitiesTotal] = useState(0);
  const [timeline, setTimeline] = useState<TimelineEventRead[]>([]);
  const [timelineTotal, setTimelineTotal] = useState(0);
  const [findings, setFindings] = useState<FindingRead[]>([]);
  const [findingsTotal, setFindingsTotal] = useState(0);
  const [custodyChecks, setCustodyChecks] = useState<Record<string, CustodyVerifyResult>>({});
  const [custodyFailedChecks, setCustodyFailedChecks] = useState(0);
  const [apiErrors, setApiErrors] = useState<string[]>([]);
  const [draftNotes, setDraftNotes] = useState("");
  const [exportMessage, setExportMessage] = useState<string | null>(null);

  const requestGuardRef = useRef(createLatestRequestGuard());

  const loadReportData = useCallback(async () => {
    const requestId = requestGuardRef.current.next();
    setLoading(true);
    setApiErrors([]);
    const errors: string[] = [];
    const encodedId = encodeURIComponent(caseId);

    const [caseRes, evRes, msgRes, entRes, tlRes, findRes] = await Promise.allSettled([
      api<CaseItem>(`/api/v1/cases/${encodedId}`),
      api<EvidenceItem[]>(`/api/v1/cases/${encodedId}/evidence`),
      listMessages(caseId, { limit: 25, offset: 0 }),
      listEntities(caseId, { limit: 50, offset: 0 }),
      listTimelineEvents(caseId, { limit: 50, offset: 0 }),
      listFindings(caseId, { limit: 200, offset: 0 }),
    ]);

    if (!requestGuardRef.current.isLatest(requestId)) return;

    if (caseRes.status === "fulfilled") {
      setCaseData(caseRes.value);
      setCaseStatus("ok");
    } else {
      setCaseData(null);
      setCaseStatus("error");
      errors.push(`Case details: ${classifyApiError(caseRes.reason).message}`);
    }

    let loadedEvidence: EvidenceItem[] = [];
    if (evRes.status === "fulfilled") {
      loadedEvidence = evRes.value;
      setEvidence(evRes.value);
      setEvidenceStatus("ok");
    } else {
      setEvidence([]);
      setEvidenceStatus("error");
      errors.push(`Evidence inventory: ${classifyApiError(evRes.reason).message}`);
    }

    if (msgRes.status === "fulfilled") {
      setMessages(msgRes.value.items);
      setMessagesTotal(msgRes.value.total);
      setMessagesStatus("ok");
    } else {
      setMessages([]);
      setMessagesTotal(0);
      setMessagesStatus("error");
      errors.push(`Messages: ${classifyApiError(msgRes.reason).message}`);
    }

    if (entRes.status === "fulfilled") {
      setEntities(entRes.value.items);
      setEntitiesTotal(entRes.value.total);
      setEntitiesStatus("ok");
    } else {
      setEntities([]);
      setEntitiesTotal(0);
      setEntitiesStatus("error");
      errors.push(`Entities: ${classifyApiError(entRes.reason).message}`);
    }

    if (tlRes.status === "fulfilled") {
      setTimeline(tlRes.value.items);
      setTimelineTotal(tlRes.value.total);
      setTimelineStatus("ok");
    } else {
      setTimeline([]);
      setTimelineTotal(0);
      setTimelineStatus("error");
      errors.push(`Timeline: ${classifyApiError(tlRes.reason).message}`);
    }

    if (findRes.status === "fulfilled") {
      setFindings(findRes.value.items);
      setFindingsTotal(findRes.value.total);
      setFindingsStatus("ok");
    } else {
      setFindings([]);
      setFindingsTotal(0);
      setFindingsStatus("error");
      errors.push(`Indicators: ${classifyApiError(findRes.reason).message}`);
    }

    if (loadedEvidence.length > 0) {
      const checks = await Promise.allSettled(
        loadedEvidence.slice(0, 15).map((item) =>
          api<CustodyVerifyResult>(
            `/api/v1/evidence/${encodeURIComponent(item.id)}/custody/verify`
          )
        )
      );
      if (!requestGuardRef.current.isLatest(requestId)) return;
      const map: Record<string, CustodyVerifyResult> = {};
      let failed = 0;
      checks.forEach((res) => {
        if (res.status === "fulfilled") {
          map[res.value.evidence_id] = res.value;
        } else {
          failed += 1;
        }
      });
      setCustodyChecks(map);
      setCustodyFailedChecks(failed);
    } else {
      setCustodyChecks({});
      setCustodyFailedChecks(0);
    }

    setApiErrors(errors);
    setGeneratedAt(new Date().toISOString());
    setLoading(false);
  }, [caseId]);

  useEffect(() => {
    const guard = requestGuardRef.current;
    setCaseData(null);
    setEvidence([]);
    setMessages([]);
    setMessagesTotal(0);
    setEntities([]);
    setEntitiesTotal(0);
    setTimeline([]);
    setTimelineTotal(0);
    setFindings([]);
    setFindingsTotal(0);
    setCustodyChecks({});
    setCustodyFailedChecks(0);
    setApiErrors([]);
    setDraftNotes("");
    setExportMessage(null);
    setCaseStatus("error");
    setEvidenceStatus("error");
    setMessagesStatus("error");
    setEntitiesStatus("error");
    setTimelineStatus("error");
    setFindingsStatus("error");
    void loadReportData();
    return () => {
      guard.invalidate();
    };
  }, [loadReportData]);

  const relationshipLinks: EntityLinkRead[] = useMemo(() => {
    const seen = new Set<string>();
    const out: EntityLinkRead[] = [];
    for (const ent of entities) {
      for (const link of ent.provenance.links) {
        if (!seen.has(link.id)) {
          seen.add(link.id);
          out.push(link);
        }
      }
    }
    return out;
  }, [entities]);

  const sections = useMemo(
    () =>
      computeReportSectionStatuses({
        demoMode,
        caseStatus,
        caseLoaded: caseData !== null,
        evidenceStatus,
        evidenceCount: evidence.length,
        messagesStatus,
        messagesLoaded: messages.length,
        messagesTotal,
        messagesDisplayed: Math.min(messages.length, MESSAGES_DISPLAY_LIMIT),
        entitiesStatus,
        entitiesLoaded: entities.length,
        entitiesTotal,
        entitiesDisplayed: Math.min(entities.length, ENTITIES_DISPLAY_LIMIT),
        relationshipLinksCount: relationshipLinks.length,
        timelineStatus,
        timelineLoaded: timeline.length,
        timelineTotal,
        timelineDisplayed: Math.min(timeline.length, TIMELINE_DISPLAY_LIMIT),
        findingsStatus,
        findingsLoaded: findings.length,
        findingsTotal,
        custodyCheckedCount: Object.keys(custodyChecks).length,
        custodyFailedChecks,
      }),
    [
      caseData,
      caseStatus,
      custodyChecks,
      custodyFailedChecks,
      demoMode,
      entities.length,
      entitiesStatus,
      entitiesTotal,
      evidence.length,
      evidenceStatus,
      findings.length,
      findingsStatus,
      findingsTotal,
      messages.length,
      messagesStatus,
      messagesTotal,
      relationshipLinks.length,
      timeline.length,
      timelineStatus,
      timelineTotal,
    ]
  );

  function statusFor(num: number): ReportSectionAvailability {
    return sections.find((s) => s.number === num)?.availability ?? "unavailable";
  }

  function handlePrint() {
    window.print();
  }

  function handleExportDraftJson() {
    const payload = buildDraftReportExportPayload({
      demoMode,
      caseId,
      exportedAt: new Date().toISOString(),
      disclaimer: INDICATOR_NON_PROOF_DISCLAIMER,
      aiNotice: AI_NON_AUTHORITY_DISCLAIMER,
      sectionStatuses: sections,
      caseData,
      evidence,
      messagesPreview: messages.slice(0, MESSAGES_DISPLAY_LIMIT),
      entities: entities.slice(0, ENTITIES_DISPLAY_LIMIT),
      relationshipLinks,
      timeline: timeline.slice(0, TIMELINE_DISPLAY_LIMIT),
      liveFindings: findings,
      demoIndicators: DEMO_INDICATORS,
      demoMlStages: DEMO_ML_STAGES,
      custodyChecks,
      draftNotes,
    });

    const blob = new Blob([JSON.stringify(payload, null, 2)], {
      type: "application/json;charset=utf-8",
    });
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = `kaaval-draft-report-${caseData?.case_number || caseId}.json`;
    document.body.appendChild(link);
    link.click();
    document.body.removeChild(link);
    URL.revokeObjectURL(url);
    setExportMessage(
      "Downloaded draft JSON preview. Live and demo arrays are strictly separated. This is NOT an official signed forensic PDF report."
    );
  }

  const reviewedFindingsCount = findings.filter(
    (f) => f.review_status !== "pending"
  ).length;
  const custodyValidCount = Object.values(custodyChecks).filter((c) => c.valid).length;
  const encodedCaseId = encodeURIComponent(caseId);

  return (
    <div className="space-y-6">
      <InvestigationCaseHeader
        caseId={caseId}
        caseData={caseData}
        activeModule="reports"
        title="Investigation Reports"
        subtitle="Structured 12-section report preview combining available live case data with transparent unavailability notices. Official server-side PDF report generation is not yet implemented in the backend."
        demoMode={demoMode}
        actions={
          <>
            <button
              type="button"
              onClick={() => setDemoMode((cur) => !cur)}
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
              onClick={handleExportDraftJson}
              className="rounded-lg border border-slate-300 bg-white px-3 py-2 text-xs font-semibold text-slate-800 hover:bg-slate-100"
            >
              Export Draft JSON
            </button>
            <button
              type="button"
              onClick={handlePrint}
              className="rounded-lg bg-slate-900 px-3 py-2 text-xs font-semibold text-white hover:bg-slate-800"
            >
              Print / Save via Browser
            </button>
          </>
        }
      />

      {exportMessage && (
        <div
          role="status"
          className="rounded-xl border border-slate-300 bg-white px-4 py-2.5 text-xs text-slate-700 print:hidden"
        >
          {exportMessage}
        </div>
      )}

      <section className="rounded-xl border border-slate-300 bg-white p-5 shadow-xs">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="space-y-1">
            <div className="flex flex-wrap items-center gap-2">
              <span
                className={`inline-flex items-center rounded-full border px-2.5 py-0.5 text-xs font-bold uppercase ${
                  demoMode
                    ? "border-amber-400 bg-amber-100 text-amber-950"
                    : "border-slate-300 bg-slate-100 text-slate-800"
                }`}
              >
                {demoMode
                  ? "Demonstration Preview — Not Official"
                  : "Draft Preview — Not an Official Forensic Report"}
              </span>
              <span className="font-mono text-xs text-slate-500">
                Preview v0.1 (Browser-assembled)
              </span>
            </div>
            <p className="text-xs text-slate-600">
              Official backend PDF/report building (<code>BUILD_REPORT</code> worker) is
              currently deferred. Server-side report version history is not yet available.
            </p>
          </div>
          <div className="text-right text-xs text-slate-500">
            <p className="font-semibold text-slate-700">Preview Assembled</p>
            <p>
              {generatedAt
                ? formatTimestamp(generatedAt, caseData?.tz)
                : "Assembling..."}
            </p>
          </div>
        </div>

        <div className="mt-4 grid gap-2 border-t border-slate-200 pt-4 sm:grid-cols-2 lg:grid-cols-4 print:hidden">
          {sections.map((sec) => (
            <a
              key={sec.id}
              href={`#${sec.id}`}
              className="flex items-center justify-between gap-2 rounded-lg border border-slate-200 bg-slate-50 px-2.5 py-2 text-xs hover:bg-slate-100"
            >
              <span className="truncate font-medium text-slate-800">
                {sec.number}. {sec.title}
              </span>
              <SectionBadge status={sec.availability} />
            </a>
          ))}
        </div>
      </section>

      {apiErrors.length > 0 && !demoMode && (
        <div
          role="status"
          className="rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-xs text-amber-950 print:hidden"
        >
          <p className="font-semibold">
            Some live API endpoints could not be loaded ({apiErrors.length}):
          </p>
          <ul className="mt-1 list-disc pl-5">
            {apiErrors.map((err, i) => (
              <li key={i}>{err}</li>
            ))}
          </ul>
        </div>
      )}

      {loading ? (
        <LoadingState label="Assembling 12-section report preview from available APIs..." />
      ) : (
        <div className="space-y-5">
          {/* 1. Case Details */}
          <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
            <SectionHeading
              number={1}
              id="sec-1"
              title="Case Details"
              status={statusFor(1)}
            />
            {caseData ? (
              <dl className="mt-4 grid gap-3 text-xs sm:grid-cols-2 lg:grid-cols-3">
                <div>
                  <dt className="text-slate-500">Case Number</dt>
                  <dd className="mt-0.5 font-mono font-semibold text-slate-900">
                    {caseData.case_number}
                  </dd>
                </div>
                <div>
                  <dt className="text-slate-500">Case ID</dt>
                  <dd className="mt-0.5 break-all font-mono text-slate-800">
                    {caseData.id}
                  </dd>
                </div>
                <div>
                  <dt className="text-slate-500">Title</dt>
                  <dd className="mt-0.5 font-medium text-slate-900">
                    {caseData.title || "Untitled case"}
                  </dd>
                </div>
                <div>
                  <dt className="text-slate-500">Data Classification</dt>
                  <dd className="mt-0.5">
                    <DataClassBadge value={caseData.data_class} />
                  </dd>
                </div>
                <div>
                  <dt className="text-slate-500">Status / Timezone</dt>
                  <dd className="mt-0.5 text-slate-800">
                    {caseData.status} &middot; {caseData.tz}
                  </dd>
                </div>
                <div>
                  <dt className="text-slate-500">Created</dt>
                  <dd className="mt-0.5 text-slate-800">
                    {formatTimestamp(caseData.created_at, caseData.tz)}
                  </dd>
                </div>
              </dl>
            ) : (
              <p className="mt-3 text-xs text-slate-600">
                Case metadata unavailable from backend API. Requested Case ID:{" "}
                <span className="font-mono font-semibold">{caseId}</span>.
              </p>
            )}
          </section>

          {/* 2. Investigation Summary */}
          <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
            <SectionHeading
              number={2}
              id="sec-2"
              title="Investigation Summary"
              status={statusFor(2)}
            />
            <p className="mt-3 text-xs leading-relaxed text-slate-600">
           {demoMode ? (
             <>
               This summary combines live API counts (Evidence Files and Messages
               Total, when loaded) with{" "}
               <strong>synthetic demo fixture counts</strong> (marked{" "}
               <span className="font-semibold">(Demo)</span>). Demo fixture records
               are NOT real case evidence and do <strong>not</strong> represent
               findings or legal conclusions.
             </>
           ) : (
             <>
               This summary reports factual counts returned by the live backend API
               only. It does <strong>not</strong> include demo fixture records or
               generate automated legal conclusions or determinations of wrongdoing.
             </>
           )}
         </p>
            <p className="mt-3 text-xs leading-relaxed text-slate-600">
           {demoMode ? (
             <>
               This summary combines live API counts (Evidence Files and Messages
               Total, when loaded) with{" "}
               <strong>synthetic demo fixture counts</strong> (marked{" "}
               <span className="font-semibold">(Demo)</span>). Demo fixture records
               are NOT real case evidence and do <strong>not</strong> represent
               findings or legal conclusions.
             </>
           ) : (
             <>
               This summary reports factual counts returned by the live backend API
               only. It does <strong>not</strong> include demo fixture records or
               generate automated legal conclusions or determinations of wrongdoing.
             </>
           )}
         </p>
            <p className="mt-3 text-xs leading-relaxed text-slate-600">
           {demoMode ? (
             <>
               This summary combines live API counts (Evidence Files and Messages
               Total, when loaded) with{" "}
               <strong>synthetic demo fixture counts</strong> (marked{" "}
               <span className="font-semibold">(Demo)</span>). Demo fixture records
               are NOT real case evidence and do <strong>not</strong> represent
               findings or legal conclusions.
             </>
           ) : (
             <>
               This summary reports factual counts returned by the live backend API
               only. It does <strong>not</strong> include demo fixture records or
               generate automated legal conclusions or determinations of wrongdoing.
             </>
           )}
         </p>
            <p className="mt-3 text-xs leading-relaxed text-slate-600">
           {demoMode ? (
             <>
               This summary combines live API counts (Evidence Files and Messages
               Total, when loaded) with{" "}
               <strong>synthetic demo fixture counts</strong> (marked{" "}
               <span className="font-semibold">(Demo)</span>). Demo fixture records
               are NOT real case evidence and do <strong>not</strong> represent
               findings or legal conclusions.
             </>
           ) : (
             <>
               This summary reports factual counts returned by the live backend API
               only. It does <strong>not</strong> include demo fixture records or
               generate automated legal conclusions or determinations of wrongdoing.
             </>
           )}
         </p>
            <p className="mt-3 text-xs leading-relaxed text-slate-600">
           {demoMode ? (
             <>
               This summary combines live API counts (Evidence Files and Messages
               Total, when loaded) with{" "}
               <strong>synthetic demo fixture counts</strong> (marked{" "}
               <span className="font-semibold">(Demo)</span>). Demo fixture records
               are NOT real case evidence and do <strong>not</strong> represent
               findings or legal conclusions.
             </>
           ) : (
             <>
               This summary reports factual counts returned by the live backend API
               only. It does <strong>not</strong> include demo fixture records or
               generate automated legal conclusions or determinations of wrongdoing.
             </>
           )}
         </p>
            <div className="mt-3 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
              <div className="rounded-lg border border-slate-200 bg-slate-50 p-3 text-xs">
                <p className="text-slate-500">Evidence Files</p>
                <p className="mt-1 text-lg font-bold text-slate-900">
                  {evidenceStatus === "ok" ? evidence.length : "—"}
                </p>
              </div>
              <div className="rounded-lg border border-slate-200 bg-slate-50 p-3 text-xs">
                <p className="text-slate-500">Messages Total</p>
                <p className="mt-1 text-lg font-bold text-slate-900">
                  {messagesStatus === "ok" ? messagesTotal : "—"}
                </p>
              </div>
              <div className="rounded-lg border border-slate-200 bg-slate-50 p-3 text-xs">
                <p className="text-slate-500">Rule Findings</p>
                <p className="mt-1 text-lg font-bold text-slate-900">
                  {demoMode
                    ? `${DEMO_INDICATORS.filter((d) => d.triggered).length} (Demo)`
                    : findingsStatus === "ok"
                    ? findingsTotal
                    : "—"}
                </p>
              </div>
              <div className="rounded-lg border border-slate-200 bg-slate-50 p-3 text-xs">
                <p className="text-slate-500">Findings Reviewed</p>
                <p className="mt-1 text-lg font-bold text-slate-900">
                  {demoMode
                    ? "Unavailable (Demo)"
                    : findingsStatus === "ok"
                    ? `${reviewedFindingsCount} / ${findings.length}`
                    : "—"}
                </p>
              </div>
            </div>
          </section>

          {/* 3. Evidence Inventory */}
          <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
            <SectionHeading
              number={3}
              id="sec-3"
              title="Evidence Inventory"
              status={statusFor(3)}
            />
            {evidenceStatus !== "ok" ? (
              <p className="mt-3 text-xs text-slate-600">
                Evidence inventory API is currently unavailable.
              </p>
            ) : evidence.length === 0 ? (
              <p className="mt-3 text-xs text-slate-600">
                Live API confirmed zero evidence records uploaded for this case.
              </p>
            ) : (
              <div className="mt-3 overflow-x-auto">
                <table className="min-w-full divide-y divide-slate-200 text-left text-xs">
                  <thead className="bg-slate-50 font-semibold uppercase text-slate-600">
                    <tr>
                      <th className="px-3 py-2">Filename</th>
                      <th className="px-3 py-2">Evidence ID</th>
                      <th className="px-3 py-2">Type</th>
                      <th className="px-3 py-2">Size</th>
                      <th className="px-3 py-2">SHA-256</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-200">
                    {evidence.map((item) => (
                      <tr key={item.id}>
                        <td className="px-3 py-2 font-medium text-slate-900">
                          {item.original_filename}
                        </td>
                        <td className="px-3 py-2 font-mono text-[11px] text-slate-600">
                          {item.id}
                        </td>
                        <td className="px-3 py-2 font-mono text-slate-700">
                          {item.file_type}
                        </td>
                        <td className="px-3 py-2 text-slate-700">
                          {formatBytes(item.file_size)}
                        </td>
                        <td className="max-w-[200px] truncate px-3 py-2 font-mono text-[11px] text-slate-500">
                          {item.sha256_hash}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>

          {/* 4. Relevant Conversations */}
          <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
            <SectionHeading
              number={4}
              id="sec-4"
              title="Relevant Conversations"
              status={statusFor(4)}
            />
            {messagesStatus === "ok" ? (
              messages.length === 0 ? (
                <p className="mt-3 text-xs text-slate-600">
                  Live API confirmed zero extracted messages for this case.
                </p>
              ) : (
                <div className="mt-3 space-y-2.5">
                  {messages.slice(0, MESSAGES_DISPLAY_LIMIT).map((msg) => (
                    <article
                      key={msg.id}
                      className="rounded-lg border border-slate-200 bg-slate-50 p-3 text-xs"
                    >
                      <div className="mb-1.5 flex flex-wrap justify-between gap-2 text-slate-500">
                        <span className="font-semibold text-slate-800">
                          {msg.sender || "Unknown sender"}
                        </span>
                        <span>
                          {msg.timestamp
                            ? formatTimestamp(msg.timestamp, caseData?.tz)
                            : "Time unavailable"}
                        </span>
                      </div>
                      <MultilingualText text={msg.content} />
                      <p className="mt-1.5 font-mono text-[11px] text-slate-500">
                        Msg ID: {msg.id} &middot; Evidence:{" "}
                        {msg.provenance.evidence?.original_filename ||
                          msg.evidence_file_id ||
                          "Unavailable"}
                      </p>
                    </article>
                  ))}
                  {messagesTotal > Math.min(messages.length, MESSAGES_DISPLAY_LIMIT) && (
                    <p className="text-[11px] text-slate-500">
                      Showing {Math.min(messages.length, MESSAGES_DISPLAY_LIMIT)} of{" "}
                      {messagesTotal} total messages.
                    </p>
                  )}
                </div>
              )
            ) : demoMode ? (
              <div className="mt-3 space-y-2.5">
                {DEMO_INDICATORS.flatMap((d) => d.supportingMessages).map((msg, idx) => (
                  <article
                    key={`${msg.id}-${idx}`}
                    className="rounded-lg border border-amber-200 bg-amber-50/40 p-3 text-xs"
                  >
                    <div className="mb-1.5 flex flex-wrap justify-between gap-2 text-slate-500">
                      <span className="font-semibold text-slate-800">{msg.sender}</span>
                      <span>{msg.languageLabel}</span>
                    </div>
                    <MultilingualText text={msg.content} languageHint={msg.languageLabel} />
                    <p className="mt-1.5 font-mono text-[11px] text-slate-500">
                      Ref: {msg.id} &middot; Evidence: {msg.evidenceRef}
                    </p>
                  </article>
                ))}
              </div>
            ) : (
              <p className="mt-3 text-xs text-slate-600">
                Extracted messages API is currently unavailable.
              </p>
            )}
          </section>

          {/* 5. Extracted Entities */}
          <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
            <SectionHeading
              number={5}
              id="sec-5"
              title="Extracted Entities"
              status={statusFor(5)}
            />
            {entitiesStatus !== "ok" ? (
              <p className="mt-3 text-xs text-slate-600">
                Extracted entities API is currently unavailable.
              </p>
            ) : entities.length === 0 ? (
              <p className="mt-3 text-xs text-slate-600">
                Live API confirmed zero extracted entities for this case.
              </p>
            ) : (
              <div className="mt-3 overflow-x-auto">
                <table className="min-w-full divide-y divide-slate-200 text-left text-xs">
                  <thead className="bg-slate-50 font-semibold uppercase text-slate-600">
                    <tr>
                      <th className="px-3 py-2">Type</th>
                      <th className="px-3 py-2">Value</th>
                      <th className="px-3 py-2">Entity ID</th>
                      <th className="px-3 py-2">Linked Messages</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-200">
                    {entities.slice(0, ENTITIES_DISPLAY_LIMIT).map((ent) => (
                      <tr key={ent.id}>
                        <td className="px-3 py-2 font-mono font-semibold text-slate-700">
                          {ent.entity_type}
                        </td>
                        <td className="px-3 py-2 text-slate-900">{ent.value}</td>
                        <td className="px-3 py-2 font-mono text-[11px] text-slate-500">
                          {ent.id}
                        </td>
                        <td className="px-3 py-2 text-slate-700">
                          {ent.provenance.source_messages_total}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
                {entitiesTotal > Math.min(entities.length, ENTITIES_DISPLAY_LIMIT) && (
                  <p className="mt-2 text-[11px] text-slate-500">
                    Showing {Math.min(entities.length, ENTITIES_DISPLAY_LIMIT)} of{" "}
                    {entitiesTotal} total entities.
                  </p>
                )}
              </div>
            )}
          </section>

          {/* 6. Relationship Graph */}
          <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
            <SectionHeading
              number={6}
              id="sec-6"
              title="Relationship Graph"
              status={statusFor(6)}
            />
            <p className="mt-2 text-xs text-slate-600">
              Visual graph rendering is owned by another developer&apos;s module. When
              backend entity links exist, they are summarized in tabular form below.
            </p>
            {relationshipLinks.length === 0 ? (
              <p className="mt-2 rounded-lg border border-slate-200 bg-slate-50 px-3 py-2 text-xs text-slate-600">
                No entity relationship links returned for this case.
              </p>
            ) : (
              <ul className="mt-3 space-y-1.5 text-xs">
                {relationshipLinks.slice(0, 20).map((link) => (
                  <li
                    key={link.id}
                    className="rounded-lg border border-slate-200 bg-slate-50 px-3 py-2 font-mono text-[11px] text-slate-700"
                  >
                    {link.source_entity_id} &rarr; [{link.relation_type}] &rarr;{" "}
                    {link.target_entity_id}
                  </li>
                ))}
              </ul>
            )}
          </section>

          {/* 7. Investigation Timeline */}
          <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
            <SectionHeading
              number={7}
              id="sec-7"
              title="Investigation Timeline"
              status={statusFor(7)}
            />
            {timelineStatus !== "ok" ? (
              <p className="mt-3 text-xs text-slate-600">
                Timeline API is currently unavailable.
              </p>
            ) : timeline.length === 0 ? (
              <p className="mt-3 text-xs text-slate-600">
                Live API confirmed zero timeline events for this case.
              </p>
            ) : (
              <div className="mt-3 space-y-2">
                <ol className="space-y-2 text-xs">
                  {timeline.slice(0, TIMELINE_DISPLAY_LIMIT).map((ev) => (
                    <li
                      key={ev.id}
                      className="rounded-lg border border-slate-200 bg-slate-50 p-3"
                    >
                      <div className="flex flex-wrap justify-between gap-2">
                        <span className="font-mono font-semibold text-slate-800">
                          {ev.event_type}
                        </span>
                        <span className="text-slate-500">
                          {formatTimestamp(ev.event_time, caseData?.tz)}
                        </span>
                      </div>
                      <p className="mt-1 text-slate-700">{ev.description}</p>
                      <p className="mt-1 font-mono text-[11px] text-slate-500">
                        Event ID: {ev.id} &middot; Evidence:{" "}
                        {ev.evidence?.original_filename ||
                          ev.evidence_file_id ||
                          "Unavailable"}
                      </p>
                    </li>
                  ))}
                </ol>
                {timelineTotal > Math.min(timeline.length, TIMELINE_DISPLAY_LIMIT) && (
                  <p className="text-[11px] text-slate-500">
                    Showing {Math.min(timeline.length, TIMELINE_DISPLAY_LIMIT)} of{" "}
                    {timelineTotal} total timeline events.
                  </p>
                )}
              </div>
            )}
          </section>

          {/* 8. Indicator Analysis */}
          <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
            <SectionHeading
              number={8}
              id="sec-8"
              title="Indicator Analysis"
              status={statusFor(8)}
            />
            <p className="mt-2 text-xs text-slate-600">
              {INDICATOR_NON_PROOF_DISCLAIMER}{" "}
              <Link
                href={`/cases/${encodedCaseId}/investigation/indicators`}
                className="font-semibold text-slate-900 underline print:hidden"
              >
                Open full Indicator Analysis
              </Link>
            </p>
            {demoMode ? (
              <div className="mt-3 space-y-2">
                {DEMO_INDICATORS.filter((d) => d.triggered).map((item) => (
                  <div
                    key={item.id}
                    className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-amber-200 bg-amber-50/40 px-3 py-2 text-xs"
                  >
                    <div className="flex flex-wrap items-center gap-2">
                      <CategoryBadge value={item.indicatorType} />
                      <ReviewStatusBadge value={item.reviewStatus} />
                    </div>
                    <span className="font-mono text-[11px] text-slate-500">{item.id}</span>
                  </div>
                ))}
              </div>
            ) : findingsStatus !== "ok" ? (
              <p className="mt-3 text-xs text-slate-600">
                Findings API is currently unavailable.
              </p>
            ) : findings.length === 0 ? (
              <p className="mt-3 text-xs text-slate-600">
                Live API confirmed zero deterministic rule-engine findings for this case.
              </p>
            ) : (
              <div className="mt-3 space-y-2">
                {findings.map((finding) => (
                  <div
                    key={finding.id}
                    className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-200 bg-slate-50 px-3 py-2 text-xs"
                  >
                    <div className="flex flex-wrap items-center gap-2">
                      <CategoryBadge value={finding.indicator_type} />
                      <PriorityBadge value={finding.priority} />
                      <StrengthBadge
                        band={finding.strength_band}
                        strength={finding.detection_strength}
                      />
                      <ReviewStatusBadge value={finding.review_status} />
                    </div>
                    <span className="font-mono text-[11px] text-slate-500">
                      {finding.id}
                    </span>
                  </div>
                ))}
              </div>
            )}
          </section>

          {/* 9. ML Stage Findings */}
          <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
            <SectionHeading
              number={9}
              id="sec-9"
              title="ML Stage Findings"
              status={statusFor(9)}
            />
            <p className="mt-2 text-xs text-slate-600">{AI_NON_AUTHORITY_DISCLAIMER}</p>
            {demoMode ? (
              <div className="mt-3 grid gap-2 sm:grid-cols-2 lg:grid-cols-5">
                {DEMO_ML_STAGES.map((stage) => {
                  const meta = ML_STAGE_LABEL_META[stage.label];
                  return (
                    <div
                      key={stage.stage}
                      className="rounded-lg border border-amber-200 bg-amber-50/40 p-3 text-xs"
                    >
                      <p className="font-semibold capitalize text-slate-900">
                        {stage.stage}
                      </p>
                      <span
                        className={`mt-1.5 inline-flex rounded-full border px-2 py-0.5 text-[11px] font-semibold ${meta.badgeClass}`}
                      >
                        {meta.label}
                      </span>
                    </div>
                  );
                })}
              </div>
            ) : (
              <p className="mt-3 rounded-lg border border-slate-200 bg-slate-50 px-3 py-2 text-xs text-slate-600">
                ML stage inference API is not deployed in the current backend. All five
                stages (Trust, Isolation, Secrecy, Sexualization, Coercion) are treated
                as <strong>unknown</strong> (not absent).
              </p>
            )}
          </section>

          {/* 10. Human Review Decisions */}
          <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
            <SectionHeading
              number={10}
              id="sec-10"
              title="Human Review Decisions"
              status={statusFor(10)}
            />
            {demoMode ? (
              <p className="mt-3 rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-xs text-amber-950">
                Demo preview mode does not include official backend human review
                decisions. Exit Demo Preview to inspect live backend review records.
              </p>
            ) : findingsStatus !== "ok" ? (
              <p className="mt-3 text-xs text-slate-600">
                Backend human review decisions are currently unavailable.
              </p>
            ) : findings.length === 0 ? (
              <p className="mt-3 text-xs text-slate-600">
                Live API confirmed zero findings awaiting or holding review decisions.
              </p>
            ) : (
              <div className="mt-3 overflow-x-auto">
                <table className="min-w-full divide-y divide-slate-200 text-left text-xs">
                  <thead className="bg-slate-50 font-semibold uppercase text-slate-600">
                    <tr>
                      <th className="px-3 py-2">Category</th>
                      <th className="px-3 py-2">Finding ID</th>
                      <th className="px-3 py-2">Review Status</th>
                      <th className="px-3 py-2">History Entries</th>
                      <th className="px-3 py-2">Last Reviewed</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-200">
                    {findings.map((f) => (
                      <tr key={f.id}>
                        <td className="px-3 py-2 font-medium text-slate-900">
                          {INDICATOR_CATEGORY_LABELS[
                            f.indicator_type as ApprovedIndicatorCategory
                          ] ?? f.indicator_type}
                        </td>
                        <td className="px-3 py-2 font-mono text-[11px] text-slate-500">
                          {f.id}
                        </td>
                        <td className="px-3 py-2">
                          <ReviewStatusBadge value={f.review_status} />
                        </td>
                        <td className="px-3 py-2 text-slate-700">
                          {f.review_history.length}
                        </td>
                        <td className="px-3 py-2 text-slate-600">
                          {f.reviewed_at
                            ? formatTimestamp(f.reviewed_at, caseData?.tz)
                            : "Not yet reviewed"}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>

          {/* 11. Chain-of-Custody Summary */}
          <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
            <SectionHeading
              number={11}
              id="sec-11"
              title="Chain-of-Custody Summary"
              status={statusFor(11)}
            />
            {Object.keys(custodyChecks).length === 0 ? (
              <p className="mt-3 text-xs text-slate-600">
                No custody verification results available yet. Open{" "}
                <Link
                  href={`/cases/${encodedCaseId}`}
                  className="font-semibold text-slate-900 underline"
                >
                  the Case Workspace
                </Link>{" "}
                to inspect individual custody chains.
              </p>
            ) : (
              <div className="mt-3 space-y-2 text-xs">
                <p className="text-slate-700">
                  Verified chains: <strong>{custodyValidCount}</strong> valid out of{" "}
                  <strong>{Object.keys(custodyChecks).length}</strong> checked
                  {evidence.length > Object.keys(custodyChecks).length
                    ? ` (${evidence.length} total evidence files)`
                    : ""}
                  .
                </p>
                {Object.values(custodyChecks).map((res) => (
                  <div
                    key={res.evidence_id}
                    className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-slate-200 bg-slate-50 px-3 py-2"
                  >
                    <span className="font-mono text-[11px] text-slate-700">
                      {res.evidence_id}
                    </span>
                    <span
                      className={`rounded-full border px-2 py-0.5 text-[11px] font-semibold ${
                        res.valid
                          ? "border-emerald-200 bg-emerald-50 text-emerald-900"
                          : "border-rose-200 bg-rose-50 text-rose-900"
                      }`}
                    >
                      {res.valid
                        ? `VALID (${res.event_count} events)`
                        : `FAILED at seq ${res.failed_seq ?? "?"}`}
                    </span>
                  </div>
                ))}
              </div>
            )}
          </section>

          {/* 12. Limitations & Investigator Notes */}
          <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
            <SectionHeading
              number={12}
              id="sec-12"
              title="Limitations & Investigator Notes"
              status={statusFor(12)}
            />
            <ul className="mt-3 list-disc space-y-1 pl-5 text-xs leading-relaxed text-slate-700">
              <li>
                Deterministic rule-engine flags are advisory triage signals, not legal
                proof of wrongdoing.
              </li>
              <li>
                ML stage classification (DeBERTa/MuRIL) is not yet deployed in the
                backend; absent, unknown, and not_applicable states are never merged.
              </li>
              <li>
                Audio transcript segments are not yet integrated into the message-level
                intelligence pipeline (per repository README).
              </li>
              <li>
                Server-side report building (<code>BUILD_REPORT</code>) and official PDF
                export are deferred; use Browser Print for draft printouts.
              </li>
            </ul>
            <div className="mt-4">
              <label
                htmlFor="report-draft-notes"
                className="block text-xs font-medium text-slate-700"
              >
                Investigator Draft Notes (local browser preview only — not saved to server)
              </label>
              <textarea
                id="report-draft-notes"
                rows={4}
                value={draftNotes}
                onChange={(e) => setDraftNotes(e.target.value)}
                placeholder="Document context, limitations, language nuances, or follow-up actions before printing this draft..."
                className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-slate-900 focus:outline-none"
              />
            </div>
          </section>
        </div>
      )}
    </div>
  );
}