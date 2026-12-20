"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useCurrentRole } from "@/components/AppShell";
import {
  CategoryBadge,
  formatTimestamp,
  INDICATOR_CATEGORY_LABELS,
  PriorityBadge,
  ReviewStatusBadge,
  StaleEvidenceBadge,
  StrengthBadge,
} from "@/components/Badges";
import { api } from "@/lib/api";
import {
  classifyApiError,
  listFindings,
  submitFindingReview,
} from "@/lib/investigationApi";
import {
  APPROVED_ML_STAGES,
  ML_STAGE_LABEL_META,
} from "@/lib/investigation-analysis/constants";
import {
  DEMO_INDICATORS,
  DEMO_ML_STAGES,
} from "@/lib/investigation-analysis/demoFixtures";
import type {
  DemoIndicatorFixture,
  HumanDecisionChoice,
  LocalAdjudicationState,
  LocalReviewHistoryEntry,
  MlStagePrediction,
} from "@/lib/investigation-analysis/localTypes";
import {
  canSubmitBackendReview,
  canTransitionLiveFinding,
  createLatestRequestGuard,
  validateReviewAction,
} from "@/lib/investigation-analysis/logic";
import type {
  ApprovedIndicatorCategory,
  CaseItem,
  FindingRead,
  FindingReviewStatus,
} from "@/lib/types";
import { EmptyUnavailableState, LoadingState } from "./EmptyUnavailableState";
import { EvidenceSourceDrawer } from "./EvidenceSourceDrawer";
import { InvestigationCaseHeader } from "./InvestigationCaseHeader";

interface HumanReviewViewProps {
  caseId: string;
}

type ReviewQueueItem =
  | { kind: "live_indicator"; id: string; finding: FindingRead }
  | { kind: "demo_indicator"; id: string; fixture: DemoIndicatorFixture }
  | { kind: "ml_stage"; id: string; prediction: MlStagePrediction };

function decisionLabel(choice: HumanDecisionChoice): string {
  if (choice === "confirm") return "Confirm";
  if (choice === "reject") return "Reject";
  return "Mark Uncertain";
}

export function HumanReviewView({ caseId }: HumanReviewViewProps) {
  const role = useCurrentRole();
  const canWriteLive = canSubmitBackendReview(role);

  const [caseData, setCaseData] = useState<CaseItem | null>(null);
  const [liveFindings, setLiveFindings] = useState<FindingRead[]>([]);
  const [loading, setLoading] = useState(true);
  const [errorMessage, setErrorMessage] = useState<string | null>(null);
  const [demoMode, setDemoMode] = useState(false);

  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [noteInput, setNoteInput] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [feedback, setFeedback] = useState<{
    tone: "success" | "error" | "local";
    text: string;
  } | null>(null);

  const [localDecisions, setLocalDecisions] = useState<
    Record<string, LocalAdjudicationState>
  >({});
  const [localHistory, setLocalHistory] = useState<LocalReviewHistoryEntry[]>([]);
  const [drawerOpen, setDrawerOpen] = useState(false);

  const loadGuardRef = useRef(createLatestRequestGuard());
  const mutationGuardRef = useRef(createLatestRequestGuard());

  const loadData = useCallback(async () => {
    const requestId = loadGuardRef.current.next();
    setLoading(true);
    setErrorMessage(null);
    try {
      const [c, f] = await Promise.all([
        api<CaseItem>(`/api/v1/cases/${encodeURIComponent(caseId)}`),
        listFindings(caseId, { limit: 200, offset: 0 }),
      ]);
      if (!loadGuardRef.current.isLatest(requestId)) return;
      setCaseData(c);
      setLiveFindings(f.items);
    } catch (err) {
      if (!loadGuardRef.current.isLatest(requestId)) return;
      const classified = classifyApiError(
        err,
        "Unable to load findings for review from the backend API."
      );
      setCaseData(null);
      setErrorMessage(classified.message);
      setLiveFindings([]);
    } finally {
      if (loadGuardRef.current.isLatest(requestId)) {
        setLoading(false);
      }
    }
  }, [caseId]);

  useEffect(() => {
    const loadGuard = loadGuardRef.current;
    const mutationGuard = mutationGuardRef.current;
    setCaseData(null);
    setLiveFindings([]);
    setSelectedId(null);
    setNoteInput("");
    setFeedback(null);
    setLocalDecisions({});
    setLocalHistory([]);
    setDrawerOpen(false);
    setSubmitting(false);
    void loadData();
    return () => {
      loadGuard.invalidate();
      mutationGuard.invalidate();
    };
  }, [loadData]);

  const queueItems: ReviewQueueItem[] = useMemo(() => {
    if (demoMode) {
      const indicators: ReviewQueueItem[] = DEMO_INDICATORS.filter((d) => d.triggered).map(
        (fixture) => ({
          kind: "demo_indicator",
          id: fixture.id,
          fixture,
        })
      );
      const stages: ReviewQueueItem[] = DEMO_ML_STAGES.map((prediction) => ({
        kind: "ml_stage",
        id: `DEMO-STAGE-${prediction.stage}`,
        prediction,
      }));
      return [...indicators, ...stages];
    }

    const liveItems: ReviewQueueItem[] = liveFindings.map((finding) => ({
      kind: "live_indicator",
      id: finding.id,
      finding,
    }));

    const unavailableStages: ReviewQueueItem[] = APPROVED_ML_STAGES.map((def) => ({
      kind: "ml_stage",
      id: `UNAVAILABLE-STAGE-${def.key}`,
      prediction: {
        stage: def.key,
        label: "unknown",
        confidence: null,
        uncertaintyNote:
          "Live ML stage inference endpoint is not deployed yet. Unknown is not absent.",
        modelName: null,
        modelVersion: null,
        supportingMessages: [],
        evidenceRefs: [],
        humanReviewStatus: "unreviewed",
        isDemoData: false,
      },
    }));

    return [...liveItems, ...unavailableStages];
  }, [demoMode, liveFindings]);

  const selectedItem = useMemo(() => {
    if (selectedId) {
      const match = queueItems.find((item) => item.id === selectedId);
      if (match) return match;
    }
    return queueItems[0] ?? null;
  }, [queueItems, selectedId]);

  const isUnavailableMlStage =
    selectedItem?.kind === "ml_stage" && !selectedItem.prediction.isDemoData;

  const unavailableMlTooltip =
    "Disabled: ML inference endpoint is not deployed and no supporting evidence is available yet.";

  async function handleDecision(choice: HumanDecisionChoice) {
    if (!selectedItem) return;
    setFeedback(null);
    const trimmedNote = noteInput.trim();

    const validation = validateReviewAction({
      isLiveFinding: selectedItem.kind === "live_indicator",
      isUnavailableMlStage,
      role,
      currentStatus:
        selectedItem.kind === "live_indicator"
          ? selectedItem.finding.review_status
          : undefined,
      choice,
      note: trimmedNote,
    });

    if (!validation.allowed) {
      setFeedback({
        tone: "error",
        text: validation.reason || "This review action is not allowed.",
      });
      return;
    }

    if (selectedItem.kind === "live_indicator") {
      const mutationId = mutationGuardRef.current.next();
      const targetFindingId = selectedItem.finding.id;
      setSubmitting(true);
      try {
        const updated = await submitFindingReview(caseId, targetFindingId, {
          status: validation.targetStatus,
          notes: trimmedNote || undefined,
          expected_status: selectedItem.finding.review_status as FindingReviewStatus,
          expected_updated_at: selectedItem.finding.updated_at,
        });
        if (!mutationGuardRef.current.isLatest(mutationId)) return;
        setLiveFindings((prev) =>
          prev.map((item) => (item.id === updated.id ? updated : item))
        );
        setNoteInput("");
        setFeedback({
          tone: "success",
          text: `Saved to backend: finding marked '${updated.review_status}'.`,
        });
      } catch (err) {
        if (!mutationGuardRef.current.isLatest(mutationId)) return;
        const classified = classifyApiError(err, "Failed to submit finding review.");
        setFeedback({ tone: "error", text: classified.message });
      } finally {
        if (mutationGuardRef.current.isLatest(mutationId)) {
          setSubmitting(false);
        }
      }
      return;
    }

    const nowIso = new Date().toISOString();
    const labelText =
      selectedItem.kind === "demo_indicator"
        ? INDICATOR_CATEGORY_LABELS[selectedItem.fixture.indicatorType]
        : `ML Stage: ${selectedItem.prediction.stage}`;

    setLocalDecisions((prev) => ({
      ...prev,
      [selectedItem.id]: {
        decision: choice,
        note: trimmedNote,
        updatedAt: nowIso,
        adjudicatedLabel:
          choice === "confirm"
            ? "Local Confirm (not saved to backend)"
            : choice === "reject"
            ? "Local Reject (not saved to backend)"
            : "Local Uncertain (not saved to backend)",
      },
    }));

    setLocalHistory((prev) => [
      {
        id: `LOCAL-${Date.now()}-${prev.length + 1}`,
        itemId: selectedItem.id,
        itemKind: selectedItem.kind === "ml_stage" ? "ml_stage" : "indicator",
        itemLabel: labelText,
        decision: choice,
        note: trimmedNote || "(no note entered)",
        reviewerLabel: role ? `${role} (local session)` : "Local preview user",
        timestamp: nowIso,
        persistedToBackend: false,
      },
      ...prev,
    ]);

    setNoteInput("");
    setFeedback({
      tone: "local",
      text: `Recorded '${decisionLabel(choice)}' in local browser memory only. This has NOT been saved to the backend.`,
    });
  }

  const selectedLocalDecision = selectedItem ? localDecisions[selectedItem.id] : undefined;
  const selectedItemLocalHistory = selectedItem
    ? localHistory.filter((entry) => entry.itemId === selectedItem.id)
    : [];

  function getDrawerProps() {
    if (!selectedItem) {
      return {
        title: "",
        isDemo: false,
        evidenceStale: false,
        evidenceStaleAt: null,
        liveMessages: [],
        liveEvidenceFiles: [],
        snapshots: [],
        demoMessages: [],
        demoEvidenceFiles: [],
      };
    }

    if (selectedItem.kind === "live_indicator") {
      return {
        title: `${INDICATOR_CATEGORY_LABELS[selectedItem.finding.indicator_type as ApprovedIndicatorCategory] ?? selectedItem.finding.indicator_type} (${selectedItem.finding.id})`,
        isDemo: false,
        evidenceStale: selectedItem.finding.evidence_stale,
        evidenceStaleAt: selectedItem.finding.evidence_stale_at,
        liveMessages: selectedItem.finding.provenance.source_messages,
        liveEvidenceFiles: selectedItem.finding.provenance.evidence_files,
        snapshots: selectedItem.finding.provenance.evidence_snapshots,
        demoMessages: [],
        demoEvidenceFiles: [],
      };
    }

    if (selectedItem.kind === "demo_indicator") {
      return {
        title: `${INDICATOR_CATEGORY_LABELS[selectedItem.fixture.indicatorType]} (${selectedItem.fixture.id})`,
        isDemo: true,
        evidenceStale: false,
        evidenceStaleAt: null,
        liveMessages: [],
        liveEvidenceFiles: [],
        snapshots: [],
        demoMessages: selectedItem.fixture.supportingMessages,
        demoEvidenceFiles: selectedItem.fixture.evidenceFiles,
      };
    }

    return {
      title: `ML Stage: ${selectedItem.prediction.stage.toUpperCase()}`,
      isDemo: selectedItem.prediction.isDemoData,
      evidenceStale: false,
      evidenceStaleAt: null,
      liveMessages: [],
      liveEvidenceFiles: [],
      snapshots: [],
      demoMessages: selectedItem.prediction.isDemoData
        ? selectedItem.prediction.supportingMessages
        : [],
      demoEvidenceFiles:
        selectedItem.prediction.isDemoData && selectedItem.prediction.evidenceRefs.length > 0
          ? selectedItem.prediction.evidenceRefs.map((ref) => ({
              evidenceId: ref,
              filename: "DEMO_synthetic_chat_export.txt",
              sourceLabel: "Demo WhatsApp Export (Synthetic)",
              fileType: "txt",
            }))
          : [],
    };
  }

  const drawerProps = getDrawerProps();

  return (
    <div className="space-y-6">
      <InvestigationCaseHeader
        caseId={caseId}
        caseData={caseData}
        activeModule="review"
        title="Human Review"
        subtitle="Investigator review workspace for inspecting rule-engine indicators and ML stage predictions, opening supporting evidence, recording decisions and notes, and inspecting review history."
        demoMode={demoMode}
        actions={
          <>
            <button
              type="button"
              onClick={() => {
                mutationGuardRef.current.invalidate();
                setSubmitting(false);
                setDrawerOpen(false);
                setDemoMode((cur) => !cur);
                setSelectedId(null);
                setFeedback(null);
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
              Refresh Live Queue
            </button>
          </>
        }
      />

      <div
        role="note"
        className="rounded-xl border border-amber-200 bg-amber-50 px-4 py-3 text-xs leading-relaxed text-amber-950"
      >
        <span className="font-semibold">Storage Transparency:</span> Real
        rule-engine indicator reviews save to the backend API when connected (
        <span className="font-mono">POST /api/v1/cases/&#123;id&#125;/findings/&#123;findingId&#125;/review</span>
        , mapped to <span className="font-mono">accepted</span> /{" "}
        <span className="font-mono">rejected</span> /{" "}
        <span className="font-mono">needs_review</span>). Demo preview decisions and
        ML stage decisions are stored <strong>only in local browser memory</strong> and
        are <strong>NOT permanently saved</strong>.
      </div>

      {!demoMode && loading ? (
        <LoadingState label="Loading review queue for this case..." />
      ) : (
        <>
          {!demoMode && errorMessage && (
            <EmptyUnavailableState
              tone="error"
              title="Live findings queue unavailable"
              description={`${errorMessage} You can still inspect the unavailable ML stage items below, or click 'Preview Demo Fixture' to test the complete human review workflow locally.`}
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
                      setDemoMode(true);
                      setSelectedId(null);
                    }}
                    className="rounded-lg border border-amber-400 bg-amber-100 px-3 py-2 text-xs font-semibold text-amber-950 hover:bg-amber-200"
                  >
                    Preview Demo Fixture
                  </button>
                </>
              }
            />
          )}

          <div className="grid gap-5 lg:grid-cols-12">
            <aside className="space-y-2 lg:col-span-4">
              <div className="rounded-xl border border-slate-200 bg-white p-3 shadow-xs">
                <div className="flex items-center justify-between px-1 pb-2">
                  <h2 className="text-xs font-semibold uppercase tracking-wide text-slate-500">
                    Review Queue ({queueItems.length})
                  </h2>
                  <span className="text-[11px] text-slate-500">
                    {demoMode ? "Demo" : "Live + ML"}
                  </span>
                </div>

                {queueItems.length === 0 ? (
                  <p className="px-2 py-4 text-xs text-slate-500">
                    No items available for review.
                  </p>
                ) : (
                  <ul className="max-h-[34rem] space-y-1.5 overflow-y-auto">
                    {queueItems.map((item) => {
                      const active = selectedItem?.id === item.id;
                      const localDec = localDecisions[item.id];
                      const title =
                        item.kind === "live_indicator"
                          ? INDICATOR_CATEGORY_LABELS[
                              item.finding.indicator_type as ApprovedIndicatorCategory
                            ] ?? item.finding.indicator_type
                          : item.kind === "demo_indicator"
                          ? INDICATOR_CATEGORY_LABELS[item.fixture.indicatorType]
                          : `Stage: ${item.prediction.stage.charAt(0).toUpperCase()}${item.prediction.stage.slice(1)}`;
                      const sourceTag =
                        item.kind === "live_indicator"
                          ? "Rule (Live)"
                          : item.kind === "demo_indicator"
                          ? "Rule (Demo)"
                          : item.prediction.isDemoData
                          ? "ML (Demo)"
                          : "ML (Unavailable)";

                      return (
                        <li key={item.id}>
                          <button
                            type="button"
                            onClick={() => {
                              setSelectedId(item.id);
                              setFeedback(null);
                            }}
                            className={`w-full rounded-lg border px-3 py-2.5 text-left transition ${
                              active
                                ? "border-slate-900 bg-slate-900 text-white"
                                : "border-slate-200 bg-slate-50 text-slate-800 hover:bg-slate-100"
                            }`}
                          >
                            <div className="flex items-center justify-between gap-2">
                              <span className="truncate text-xs font-semibold">
                                {title}
                              </span>
                              <span
                                className={`shrink-0 rounded px-1.5 py-0.5 text-[10px] font-medium ${
                                  active
                                    ? "bg-white/15 text-slate-100"
                                    : "bg-white text-slate-600"
                                }`}
                              >
                                {sourceTag}
                              </span>
                            </div>
                            <div className="mt-1 flex items-center justify-between gap-2 text-[11px] opacity-85">
                              <span className="truncate font-mono">{item.id}</span>
                              <span className="shrink-0 capitalize">
                                {item.kind === "live_indicator"
                                  ? item.finding.review_status
                                  : localDec
                                  ? `Local: ${localDec.decision}`
                                  : "Unreviewed"}
                              </span>
                            </div>
                          </button>
                        </li>
                      );
                    })}
                  </ul>
                )}
              </div>
            </aside>

            <section className="space-y-4 lg:col-span-8">
              {!selectedItem ? (
                <EmptyUnavailableState
                  title="Select an item to review"
                  description="Choose an indicator finding or ML stage prediction from the queue on the left."
                />
              ) : (
                <>
                  <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
                    <div className="flex flex-wrap items-start justify-between gap-3">
                      <div className="space-y-1.5">
                        <div className="flex flex-wrap items-center gap-2">
                          {selectedItem.kind === "live_indicator" && (
                            <>
                              <CategoryBadge value={selectedItem.finding.indicator_type} />
                              <PriorityBadge value={selectedItem.finding.priority} />
                              <ReviewStatusBadge
                                value={selectedItem.finding.review_status}
                              />
                              <StrengthBadge
                                band={selectedItem.finding.strength_band}
                                strength={selectedItem.finding.detection_strength}
                              />
                              {selectedItem.finding.evidence_stale && (
                                <StaleEvidenceBadge
                                  staleAt={selectedItem.finding.evidence_stale_at}
                                />
                              )}
                            </>
                          )}
                          {selectedItem.kind === "demo_indicator" && (
                            <>
                              <CategoryBadge value={selectedItem.fixture.indicatorType} />
                              <span className="rounded-full border border-amber-300 bg-amber-100 px-2.5 py-0.5 text-xs font-semibold text-amber-950">
                                Demo Indicator (Local Only)
                              </span>
                              {selectedItem.fixture.strengthBand && (
                                <StrengthBadge
                                  band={selectedItem.fixture.strengthBand}
                                  strength={selectedItem.fixture.strength ?? undefined}
                                />
                              )}
                            </>
                          )}
                          {selectedItem.kind === "ml_stage" && (
                            <>
                              <span className="rounded-full border border-slate-300 bg-slate-100 px-2.5 py-0.5 text-xs font-semibold capitalize text-slate-800">
                                ML Stage: {selectedItem.prediction.stage}
                              </span>
                              <span
                                className={`rounded-full border px-2.5 py-0.5 text-xs font-semibold ${
                                  ML_STAGE_LABEL_META[selectedItem.prediction.label].badgeClass
                                }`}
                              >
                                {ML_STAGE_LABEL_META[selectedItem.prediction.label].label}
                              </span>
                              <span className="rounded-full border border-amber-300 bg-amber-50 px-2.5 py-0.5 text-xs font-semibold text-amber-950">
                                {selectedItem.prediction.isDemoData
                                  ? "Demo ML (Local Only)"
                                  : "API Unavailable (Local Only)"}
                              </span>
                            </>
                          )}
                        </div>
                        <p className="font-mono text-xs text-slate-500">
                          Record ID: {selectedItem.id}
                        </p>
                      </div>

                      <button
                        type="button"
                        onClick={() => setDrawerOpen(true)}
                        className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-semibold text-slate-800 hover:bg-slate-100"
                      >
                        Open Supporting Evidence
                      </button>
                    </div>

                    <div className="mt-4 grid gap-3 md:grid-cols-3">
                      <div className="rounded-lg border border-slate-200 bg-slate-50 p-3 text-xs">
                        <p className="font-semibold uppercase tracking-wide text-slate-500">
                          1. Automated Output
                        </p>
                        {selectedItem.kind === "live_indicator" && (
                          <p className="mt-1.5 text-slate-700">
                            Rule detector{" "}
                            <span className="font-mono">
                              {selectedItem.finding.detector_type}
                            </span>{" "}
                            flagged this category (strength:{" "}
                            {selectedItem.finding.detection_strength.toFixed(2)},{" "}
                            {selectedItem.finding.strength_band}). Not proof of
                            wrongdoing.
                          </p>
                        )}
                        {selectedItem.kind === "demo_indicator" && (
                          <p className="mt-1.5 text-slate-700">
                            {selectedItem.fixture.explanation}
                          </p>
                        )}
                        {selectedItem.kind === "ml_stage" && (
                          <div className="mt-1.5 space-y-1 text-slate-700">
                            <p>
                              Label:{" "}
                              <strong>
                                {ML_STAGE_LABEL_META[selectedItem.prediction.label].label}
                              </strong>
                            </p>
                            <p>
                              Confidence:{" "}
                              {selectedItem.prediction.confidence !== null
                                ? `${Math.round(selectedItem.prediction.confidence * 100)}%`
                                : "Unavailable"}
                            </p>
                            {selectedItem.prediction.uncertaintyNote && (
                              <p className="text-[11px] text-slate-600">
                                {selectedItem.prediction.uncertaintyNote}
                              </p>
                            )}
                          </div>
                        )}
                      </div>

                      <div className="rounded-lg border border-slate-200 bg-white p-3 text-xs">
                        <p className="font-semibold uppercase tracking-wide text-slate-500">
                          2. Investigator Decision
                        </p>
                        {selectedItem.kind === "live_indicator" ? (
                          <div className="mt-1.5 space-y-1 text-slate-700">
                            <p className="font-semibold capitalize">
                              {selectedItem.finding.review_status}
                            </p>
                            <p className="text-[11px] text-slate-500">
                              {selectedItem.finding.reviewed_at
                                ? `Updated ${formatTimestamp(selectedItem.finding.reviewed_at, caseData?.tz)}`
                                : "Not yet reviewed by an investigator."}
                            </p>
                          </div>
                        ) : selectedLocalDecision ? (
                          <div className="mt-1.5 space-y-1 text-slate-700">
                            <p className="font-semibold">
                              {decisionLabel(selectedLocalDecision.decision)} (Local Only)
                            </p>
                            {selectedLocalDecision.note && (
                              <p className="text-[11px] text-slate-600">
                                Note: {selectedLocalDecision.note}
                              </p>
                            )}
                            <p className="text-[11px] text-amber-800">
                              Not saved to backend
                            </p>
                          </div>
                        ) : (
                          <p className="mt-1.5 text-slate-500">
                            No local decision recorded yet.
                          </p>
                        )}
                      </div>

                      <div className="rounded-lg border border-slate-200 bg-slate-50 p-3 text-xs">
                        <p className="font-semibold uppercase tracking-wide text-slate-500">
                          3. Adjudicated Result
                        </p>
                        {selectedItem.kind === "live_indicator" ? (
                          selectedItem.finding.review_status === "accepted" ||
                          selectedItem.finding.review_status === "rejected" ? (
                            <p className="mt-1.5 font-semibold capitalize text-slate-900">
                              {selectedItem.finding.review_status === "accepted"
                                ? "Confirmed (accepted by investigator)"
                                : "Rejected (dismissed by investigator)"}
                            </p>
                          ) : (
                            <p className="mt-1.5 text-slate-600">
                              Pending final adjudication (automated output is advisory).
                            </p>
                          )
                        ) : (
                          <p className="mt-1.5 text-slate-600">
                            Unavailable — local preview decisions do not create an
                            official adjudicated backend result.
                          </p>
                        )}
                      </div>
                    </div>
                  </div>

                  <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
                    <h3 className="text-sm font-semibold text-slate-900">
                      Record Investigator Decision
                    </h3>
                    <p className="mt-1 text-xs text-slate-500">
                      {selectedItem.kind === "live_indicator"
                        ? canWriteLive
                          ? "Actions on this live finding save directly to the backend audit trail. A note is required to Reject."
                          : "Read-only role: you can inspect findings and evidence, but cannot submit backend reviews."
                        : isUnavailableMlStage
                        ? "Unavailable: ML inference endpoint is not deployed and no supporting evidence is available yet. Review actions are disabled until live ML stage analysis is available."
                        : "Local demonstration mode: actions update browser state only and are NOT permanently saved."}
                    </p>

                    <div className="mt-3">
                      <label
                        htmlFor="review-notes"
                        className="block text-xs font-medium text-slate-700"
                      >
                        Investigator Notes (required when rejecting)
                      </label>
                      <textarea
                        id="review-notes"
                        rows={3}
                        value={noteInput}
                        disabled={submitting || isUnavailableMlStage}
                        title={isUnavailableMlStage ? unavailableMlTooltip : undefined}
                        onChange={(e) => setNoteInput(e.target.value)}
                        placeholder="Summarize context, multilingual meaning, evidence reference, or reason for decision..."
                        className="mt-1 block w-full rounded-lg border border-slate-300 px-3 py-2 text-sm focus:border-slate-900 focus:outline-none disabled:cursor-not-allowed disabled:bg-slate-50 disabled:text-slate-500"
                      />
                    </div>

                    <div className="mt-4 flex flex-wrap gap-2">
                      <button
                        type="button"
                        disabled={
                          submitting ||
                          isUnavailableMlStage ||
                          (selectedItem.kind === "live_indicator" &&
                            (!canWriteLive ||
                              !canTransitionLiveFinding(
                                selectedItem.finding.review_status,
                                "accepted"
                              )))
                        }
                        title={isUnavailableMlStage ? unavailableMlTooltip : undefined}
                        onClick={() => void handleDecision("confirm")}
                        className="rounded-lg bg-emerald-700 px-3.5 py-2 text-xs font-semibold text-white hover:bg-emerald-800 disabled:cursor-not-allowed disabled:opacity-50"
                      >
                        Confirm
                      </button>

                      <button
                        type="button"
                        disabled={
                          submitting ||
                          isUnavailableMlStage ||
                          (selectedItem.kind === "live_indicator" &&
                            (!canWriteLive ||
                              !canTransitionLiveFinding(
                                selectedItem.finding.review_status,
                                "rejected"
                              )))
                        }
                        title={isUnavailableMlStage ? unavailableMlTooltip : undefined}
                        onClick={() => void handleDecision("reject")}
                        className="rounded-lg bg-rose-700 px-3.5 py-2 text-xs font-semibold text-white hover:bg-rose-800 disabled:cursor-not-allowed disabled:opacity-50"
                      >
                        Reject
                      </button>

                      <button
                        type="button"
                        disabled={
                          submitting ||
                          isUnavailableMlStage ||
                          (selectedItem.kind === "live_indicator" &&
                            (!canWriteLive ||
                              !canTransitionLiveFinding(
                                selectedItem.finding.review_status,
                                "needs_review"
                              )))
                        }
                        title={isUnavailableMlStage ? unavailableMlTooltip : undefined}
                        onClick={() => void handleDecision("uncertain")}
                        className="rounded-lg border border-amber-400 bg-amber-100 px-3.5 py-2 text-xs font-semibold text-amber-950 hover:bg-amber-200 disabled:cursor-not-allowed disabled:opacity-50"
                      >
                        Mark Uncertain
                      </button>
                    </div>

                    {feedback && (
                      <div
                        role={feedback.tone === "error" ? "alert" : "status"}
                        className={`mt-3 rounded-lg border px-3 py-2 text-xs ${
                          feedback.tone === "success"
                            ? "border-emerald-200 bg-emerald-50 text-emerald-900"
                            : feedback.tone === "local"
                            ? "border-amber-300 bg-amber-50 text-amber-950"
                            : "border-rose-200 bg-rose-50 text-rose-900"
                        }`}
                      >
                        {feedback.text}
                      </div>
                    )}
                  </div>

                  <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
                    <h3 className="text-sm font-semibold text-slate-900">
                      Review History
                    </h3>

                    {selectedItem.kind === "live_indicator" ? (
                      selectedItem.finding.review_history.length === 0 ? (
                        <p className="mt-2 text-xs text-slate-500">
                          No prior backend review entries recorded for this finding.
                        </p>
                      ) : (
                        <ul className="mt-3 space-y-2">
                          {selectedItem.finding.review_history.map((entry) => (
                            <li
                              key={entry.id}
                              className="rounded-lg border border-slate-200 bg-slate-50 p-3 text-xs"
                            >
                              <div className="flex flex-wrap items-center justify-between gap-2">
                                <span className="font-semibold text-slate-900">
                                  {entry.previous_status} &rarr; {entry.new_status}
                                </span>
                                <span className="text-slate-500">
                                  {formatTimestamp(entry.created_at, caseData?.tz)}
                                </span>
                              </div>
                              {entry.notes && (
                                <p className="mt-1 text-slate-700">{entry.notes}</p>
                              )}
                              <p className="mt-1 font-mono text-[11px] text-slate-500">
                                Reviewer ID: {entry.reviewer_id}
                              </p>
                            </li>
                          ))}
                        </ul>
                      )
                    ) : selectedItemLocalHistory.length === 0 ? (
                      <p className="mt-2 text-xs text-slate-500">
                        No local preview review entries recorded yet for this item.
                      </p>
                    ) : (
                      <ul className="mt-3 space-y-2">
                        {selectedItemLocalHistory.map((entry) => (
                          <li
                            key={entry.id}
                            className="rounded-lg border border-amber-200 bg-amber-50/50 p-3 text-xs"
                          >
                            <div className="flex flex-wrap items-center justify-between gap-2">
                              <span className="font-semibold text-slate-900">
                                {decisionLabel(entry.decision)} (Local Only — Not Saved)
                              </span>
                              <span className="text-slate-500">
                                {formatTimestamp(entry.timestamp, caseData?.tz)}
                              </span>
                            </div>
                            <p className="mt-1 text-slate-700">{entry.note}</p>
                            <p className="mt-1 text-[11px] text-slate-500">
                              By: {entry.reviewerLabel}
                            </p>
                          </li>
                        ))}
                      </ul>
                    )}
                  </div>
                </>
              )}
            </section>
          </div>
        </>
      )}

      <EvidenceSourceDrawer
        open={drawerOpen}
        onClose={() => setDrawerOpen(false)}
        caseId={caseId}
        timeZone={caseData?.tz}
        {...drawerProps}
      />
    </div>
  );
}