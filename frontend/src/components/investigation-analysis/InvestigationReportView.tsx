"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useState } from "react";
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
  APPROVED_ML_STAGES,
  INDICATOR_NON_PROOF_DISCLAIMER,
  ML_STAGE_LABEL_META,
} from "@/lib/investigation-analysis/constants";
import {
  DEMO_INDICATORS,
  DEMO_ML_STAGES,
} from "@/lib/investigation-analysis/demoFixtures";
import type {
  ReportSectionAvailability,
  ReportSectionStatus,
} from "@/lib/investigation-analysis/localTypes";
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

  const [caseData, setCaseData] = useState<CaseItem | null>(null);
  const [evidence, setEvidence] = useState<EvidenceItem[]>([]);
  const [messages, setMessages] = useState<MessageRead[]>([]);
  const [entities, setEntities] = useState<EntityRead[]>([]);
  const [timeline, setTimeline] = useState<TimelineEventRead[]>([]);
  const [findings, setFindings] = useState<FindingRead[]>([]);
  const [custodyChecks, setCustodyChecks] = useState<Record<string, CustodyVerifyResult>>({});
  const [apiErrors, setApiErrors] = useState<string[]>([]);
  const [draftNotes, setDraftNotes] = useState("");
  const [exportMessage, setExportMessage] = useState<string | null>(null);

  const loadReportData = useCallback(async () => {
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

    if (caseRes.status === "fulfilled") {
      setCaseData(caseRes.value);
    } else {
      setCaseData(null);
      errors.push(`Case details: ${classifyApiError(caseRes.reason).message}`);
    }

    let loadedEvidence: EvidenceItem[] = [];
    if (evRes.status === "fulfilled") {
      loadedEvidence = evRes.value;
      setEvidence(evRes.value);
    } else {
      setEvidence([]);
      errors.push(`Evidence inventory: ${classifyApiError(evRes.reason).message}`);
    }

    if (msgRes.status === "fulfilled") {
      setMessages(msgRes.value.items);
    } else {
      setMessages([]);
      errors.push(`Messages: ${classifyApiError(msgRes.reason).message}`);
    }

    if (entRes.status === "fulfilled") {
      setEntities(entRes.value.items);
    } else {
      setEntities([]);
      errors.push(`Entities: ${classifyApiError(entRes.reason).message}`);
    }

    if (tlRes.status === "fulfilled") {
      setTimeline(tlRes.value.items);
    } else {
      setTimeline([]);
      errors.push(`Timeline: ${classifyApiError(tlRes.reason).message}`);
    }

    if (findRes.status === "fulfilled") {
      setFindings(findRes.value.items);
    } else {
      setFindings([]);
      errors.push(`Indicators: ${classifyApiError(findRes.reason).message}`);
    }

    // Verify custody chains for loaded evidence items (up to 15 to keep requests reasonable)
    if (loadedEvidence.length > 0) {
      const checks = await Promise.allSettled(
        loadedEvidence.slice(0, 15).map((item) =>
          api<CustodyVerifyResult>(
            `/api/v1/evidence/${encodeURIComponent(item.id)}/custody/verify`
          )
        )
      );
      const map: Record<string, CustodyVerifyResult> = {};
      checks.forEach((res) => {
        if (res.status === "fulfilled") {
          map[res.value.evidence_id] = res.value;
        }
      });
      setCustodyChecks(map);
    } else {
      setCustodyChecks({});
    }

    setApiErrors(errors);
    setGeneratedAt(new Date().toISOString());
    setLoading(false);
  }, [caseId]);

  useEffect(() => {
    void loadReportData();
  }, [loadReportData]);

  // Extract unique entity links for Section 6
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

  // Section status summary (for table of contents)
  const sections: ReportSectionStatus[] = useMemo(
    () => [
      {
        number: 1,
        id: "sec-1",
        title: "Case Details",
        availability: caseData ? "live" : demoMode ? "demo" : "unavailable",
        summaryNote: caseData ? caseData.case_number : "Case API unavailable",
      },
      {
        number: 2,
        id: "sec-2",
        title: "Investigation Summary",
        availability: demoMode ? "demo" : caseData ? "partial" : "unavailable",
        summaryNote: "Factual counts only",
      },
      {
        number: 3,
        id: "sec-3",
        title: "Evidence Inventory",
        availability: evidence.length > 0 ? "live" : "unavailable",
        summaryNote: `${evidence.length} files`,
      },
      {
        number: 4,
        id: "sec-4",
        title: "Relevant Conversations",
        availability: messages.length > 0 ? "partial" : demoMode ? "demo" : "unavailable",
        summaryNote: messages.length > 0 ? `First ${messages.length} shown` : "None loaded",
      },
      {
        number: 5,
        id: "sec-5",
        title: "Extracted Entities",
        availability: entities.length > 0 ? "live" : "unavailable",
        summaryNote: `${entities.length} entities`,
      },
      {
        number: 6,
        id: "sec-6",
        title: "Relationship Graph",
        availability: relationshipLinks.length > 0 ? "partial" : "unavailable",
        summaryNote: "Link table only",
      },
      {
        number: 7,
        id: "sec-7",
        title: "Investigation Timeline",
        availability: timeline.length > 0 ? "live" : "unavailable",
        summaryNote: `${timeline.length} events`,
      },
      {
        number: 8,
        id: "sec-8",
        title: "Indicator Analysis",
        availability: demoMode ? "demo" : findings.length > 0 ? "live" : "unavailable",
        summaryNote: demoMode ? "Demo fixture" : `${findings.length} findings`,
      },
      {
        number: 9,
        id: "sec-9",
        title: "ML Stage Findings",
        availability: demoMode ? "demo" : "unavailable",
        summaryNote: demoMode ? "Demo preview only" : "ML API not deployed",
      },
      {
        number: 10,
        id: "sec-10",
        title: "Human Review Decisions",
        availability: findings.length > 0 ? "live" : "unavailable",
        summaryNote: "Kept separate from AI",
      },
      {
        number: 11,
        id: "sec-11",
        title: "Chain-of-Custody Summary",
        availability: Object.keys(custodyChecks).length > 0 ? "live" : "unavailable",
        summaryNote: `${Object.keys(custodyChecks).length} verified`,
      },
      {
        number: 12,
        id: "sec-12",
        title: "Limitations & Investigator Notes",
        availability: "partial",
        summaryNote: "Draft local notes",
      },
    ],
    [
      caseData,
      custodyChecks,
      demoMode,
      entities.length,
      evidence.length,
      findings.length,
      messages.length,
      relationshipLinks.length,
      timeline.length,
    ]
  );

  function handlePrint() {
    window.print();
  }

  function handleExportDraftJson() {
    const payload = {
      export_type: demoMode
        ? "DEMO_PREVIEW_NOT_OFFICIAL_REPORT"
        : "DRAFT_CLIENT_PREVIEW_NOT_OFFICIAL_FORENSIC_REPORT",
      exported_at: new Date().toISOString(),
      case_id: caseId,
      disclaimer: INDICATOR_NON_PROOF_DISCLAIMER,
      ai_notice: AI_NON_AUTHORITY_DISCLAIMER,
      case_details: caseData,
      evidence_inventory: evidence,
      messages_preview: messages,
      entities,
      relationship_links: relationshipLinks,
      timeline,
      indicator_findings: demoMode ? DEMO_INDICATORS : findings,
      ml_stages: demoMode
        ? DEMO_ML_STAGES
        : APPROVED_ML_STAGES.map((s) => ({ stage: s.key, label: "unknown", available: false })),
      custody_verification: custodyChecks,
      investigator_draft_notes_local_only: draftNotes,
    };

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
      "Downloaded draft JSON preview. This is NOT an official signed forensic PDF report."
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

      {/* Report Status & Version Box */}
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

        {/* Section Index */}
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
              status={caseData ? "live" : demoMode ? "demo" : "unavailable"}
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
              status={demoMode ? "demo" : caseData ? "partial" : "unavailable"}
            />
            <p className="mt-3 text-xs leading-relaxed text-slate-600">
              This summary reports factual record counts returned by the API only. It
              does <strong>not</strong> generate automated legal conclusions or
              determinations of wrongdoing.
            </p>
            <div className="mt-3 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
              <div className="rounded-lg border border-slate-200 bg-slate-50 p-3 text-xs">
                <p className="text-slate-500">Evidence Files</p>
                <p className="mt-1 text-lg font-bold text-slate-900">{evidence.length}</p>
              </div>
              <div className="rounded-lg border border-slate-200 bg-slate-50 p-3 text-xs">
                <p className="text-slate-500">Messages Loaded</p>
                <p className="mt-1 text-lg font-bold text-slate-900">{messages.length}</p>
              </div>
              <div className="rounded-lg border border-slate-200 bg-slate-50 p-3 text-xs">
                <p className="text-slate-500">Rule Findings</p>
                <p className="mt-1 text-lg font-bold text-slate-900">
                  {demoMode ? DEMO_INDICATORS.filter((d) => d.triggered).length : findings.length}
                </p>
              </div>
              <div className="rounded-lg border border-slate-200 bg-slate-50 p-3 text-xs">
                <p className="text-slate-500">Findings Reviewed</p>
                <p className="mt-1 text-lg font-bold text-slate-900">
                  {demoMode ? "0 (Demo)" : `${reviewedFindingsCount} / ${findings.length}`}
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
              status={evidence.length > 0 ? "live" : "unavailable"}
            />
            {evidence.length === 0 ? (
              <p className="mt-3 text-xs text-slate-600">
                No evidence records returned for this case.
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
              status={messages.length > 0 ? "partial" : demoMode ? "demo" : "unavailable"}
            />
            {messages.length > 0 ? (
              <div className="mt-3 space-y-2.5">
                {messages.slice(0, 10).map((msg) => (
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
              </div>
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
                No extracted messages returned from the API yet.
              </p>
            )}
          </section>

          {/* 5. Extracted Entities */}
          <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
            <SectionHeading
              number={5}
              id="sec-5"
              title="Extracted Entities"
              status={entities.length > 0 ? "live" : "unavailable"}
            />
            {entities.length === 0 ? (
              <p className="mt-3 text-xs text-slate-600">
                No extracted entities available for this case.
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
                    {entities.slice(0, 20).map((ent) => (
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
              </div>
            )}
          </section>

          {/* 6. Relationship Graph */}
          <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
            <SectionHeading
              number={6}
              id="sec-6"
              title="Relationship Graph"
              status={relationshipLinks.length > 0 ? "partial" : "unavailable"}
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
              status={timeline.length > 0 ? "live" : "unavailable"}
            />
            {timeline.length === 0 ? (
              <p className="mt-3 text-xs text-slate-600">
                No timeline events available for this case.
              </p>
            ) : (
              <ol className="mt-3 space-y-2 text-xs">
                {timeline.slice(0, 20).map((ev) => (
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
                      {ev.evidence?.original_filename || ev.evidence_file_id || "Unavailable"}
                    </p>
                  </li>
                ))}
              </ol>
            )}
          </section>

          {/* 8. Indicator Analysis */}
          <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
            <SectionHeading
              number={8}
              id="sec-8"
              title="Indicator Analysis"
              status={demoMode ? "demo" : findings.length > 0 ? "live" : "unavailable"}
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
            ) : findings.length === 0 ? (
              <p className="mt-3 text-xs text-slate-600">
                No deterministic rule-engine findings returned for this case.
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
              status={demoMode ? "demo" : "unavailable"}
            />
            <p className="mt-2 text-xs text-slate-600">
              {AI_NON_AUTHORITY_DISCLAIMER}
            </p>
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
              status={findings.length > 0 ? "live" : "unavailable"}
            />
            {findings.length === 0 ? (
              <p className="mt-3 text-xs text-slate-600">
                No backend human review records available for this case.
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
              status={Object.keys(custodyChecks).length > 0 ? "live" : "unavailable"}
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
                  <strong>{Object.keys(custodyChecks).length}</strong> checked.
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
              status="partial"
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