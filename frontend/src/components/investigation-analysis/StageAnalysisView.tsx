"use client";

import Link from "next/link";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api } from "@/lib/api";
import { classifyApiError } from "@/lib/investigationApi";
import {
  AI_NON_AUTHORITY_DISCLAIMER,
  APPROVED_ML_STAGES,
  ML_STAGE_LABEL_META,
} from "@/lib/investigation-analysis/constants";
import { DEMO_ML_STAGES } from "@/lib/investigation-analysis/demoFixtures";
import type {
  MlStageLabel,
  MlStagePrediction,
} from "@/lib/investigation-analysis/localTypes";
import { createLatestRequestGuard } from "@/lib/investigation-analysis/logic";
import type { CaseItem } from "@/lib/types";
import { EmptyUnavailableState, LoadingState } from "./EmptyUnavailableState";
import { EvidenceSourceDrawer } from "./EvidenceSourceDrawer";
import { InvestigationCaseHeader } from "./InvestigationCaseHeader";

interface StageAnalysisViewProps {
  caseId: string;
}

const ALL_LABELS: readonly MlStageLabel[] = [
  "present",
  "absent",
  "unknown",
  "not_applicable",
] as const;

export function StageAnalysisView({ caseId }: StageAnalysisViewProps) {
  const [caseData, setCaseData] = useState<CaseItem | null>(null);
  const [loadingCase, setLoadingCase] = useState(true);
  const [caseError, setCaseError] = useState<string | null>(null);
  const [demoMode, setDemoMode] = useState(false);
  const [labelFilter, setLabelFilter] = useState<"all" | MlStageLabel>("all");
  const [drawerStage, setDrawerStage] = useState<MlStagePrediction | null>(null);

  const requestGuardRef = useRef(createLatestRequestGuard());

  const loadCase = useCallback(async () => {
    const requestId = requestGuardRef.current.next();
    setLoadingCase(true);
    setCaseError(null);
    try {
      const c = await api<CaseItem>(`/api/v1/cases/${encodeURIComponent(caseId)}`);
      if (!requestGuardRef.current.isLatest(requestId)) return;
      setCaseData(c);
    } catch (err) {
      if (!requestGuardRef.current.isLatest(requestId)) return;
      const classified = classifyApiError(
        err,
        "Unable to load case details from the backend API."
      );
      setCaseData(null);
      setCaseError(classified.message);
    } finally {
      if (requestGuardRef.current.isLatest(requestId)) {
        setLoadingCase(false);
      }
    }
  }, [caseId]);

  useEffect(() => {
    const guard = requestGuardRef.current;
    setCaseData(null);
    setCaseError(null);
    setDrawerStage(null);
    void loadCase();
    return () => {
      guard.invalidate();
    };
  }, [loadCase]);

  const unavailableStages: readonly MlStagePrediction[] = useMemo(
    () =>
      APPROVED_ML_STAGES.map((def) => ({
        stage: def.key,
        label: "unknown",
        confidence: null,
        uncertaintyNote:
          "No live ML stage-classification API endpoint exists in the backend yet (DeBERTa/MuRIL model fine-tuning is deferred). Unknown is NOT absent.",
        modelName: null,
        modelVersion: null,
        supportingMessages: [],
        evidenceRefs: [],
        humanReviewStatus: "unreviewed",
        isDemoData: false,
      })),
    []
  );

  const activePredictions = demoMode ? DEMO_ML_STAGES : unavailableStages;

  const visibleStages = useMemo(() => {
    return APPROVED_ML_STAGES.map((def) => ({
      def,
      prediction: activePredictions.find((p) => p.stage === def.key) ?? null,
    })).filter(({ prediction }) => {
      if (labelFilter === "all") return true;
      return prediction?.label === labelFilter;
    });
  }, [activePredictions, labelFilter]);

  const encodedCaseId = encodeURIComponent(caseId);

  return (
    <div className="space-y-6">
      <InvestigationCaseHeader
        caseId={caseId}
        caseData={caseData}
        activeModule="stage-analysis"
        title="ML Stage Analysis"
        subtitle="Model-level assessment across the five approved grooming stages (Trust, Isolation, Secrecy, Sexualization, Coercion). Strictly separate from the seven deterministic rule indicators and from investigator decisions."
        demoMode={demoMode}
        actions={
          <>
            <button
              type="button"
              onClick={() => {
                setDrawerStage(null);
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
              onClick={() => void loadCase()}
              disabled={loadingCase}
              className="rounded-lg bg-slate-900 px-3 py-2 text-xs font-semibold text-white hover:bg-slate-800 disabled:opacity-60"
            >
              Refresh Case
            </button>
          </>
        }
      />

      <div
        role="note"
        className="rounded-xl border border-slate-300 bg-white px-4 py-3 text-xs leading-relaxed text-slate-700 shadow-xs"
      >
        <span className="font-semibold text-slate-900">AI Prediction vs. Human Finding:</span>{" "}
        {AI_NON_AUTHORITY_DISCLAIMER} Need deterministic rule triggers instead? Open{" "}
        <Link
          href={`/cases/${encodedCaseId}/investigation/indicators`}
          className="font-semibold text-slate-900 underline"
        >
          Indicator Analysis
        </Link>
        .
      </div>

      {!demoMode && (
        <EmptyUnavailableState
          tone="unavailable"
          title="Live ML Stage Inference API Is Not Yet Available"
          description="The current Kaaval-AI backend does not expose an ML stage-classification endpoint (DeBERTa/MuRIL model training is deferred in the repository README). All five stages below are shown honestly as 'Unknown' without fabricated predictions or confidence scores. Click 'Preview Demo Fixture' to inspect how all four label states render using synthetic sample data."
          action={
            <button
              type="button"
              onClick={() => {
                setDrawerStage(null);
                setDemoMode(true);
              }}
              className="rounded-lg border border-amber-400 bg-amber-100 px-3 py-2 text-xs font-semibold text-amber-950 hover:bg-amber-200"
            >
              Preview Demo Fixture
            </button>
          }
        />
      )}

      {loadingCase && <LoadingState label="Checking case context from backend API..." />}
      {!loadingCase && caseError && (
        <div
          role="status"
          className="rounded-xl border border-slate-200 bg-slate-50 px-4 py-2.5 text-xs text-slate-600"
        >
          Live case metadata could not be loaded ({caseError}). Showing case ID{" "}
          <span className="font-mono font-semibold text-slate-800">{caseId}</span>.
        </div>
      )}

      <section className="rounded-xl border border-slate-200 bg-white p-5 shadow-xs">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-sm font-semibold text-slate-900">
            Supported Stage Labels (Do Not Confuse States)
          </h2>
          <div className="flex flex-wrap items-center gap-2">
            <label htmlFor="stage-label-filter" className="text-xs font-medium text-slate-600">
              Filter by label:
            </label>
            <select
              id="stage-label-filter"
              value={labelFilter}
              onChange={(e) => setLabelFilter(e.target.value as "all" | MlStageLabel)}
              className="rounded-lg border border-slate-300 bg-white px-2.5 py-1 text-xs focus:border-slate-900 focus:outline-none"
            >
              <option value="all">All labels</option>
              {ALL_LABELS.map((lbl) => (
                <option key={lbl} value={lbl}>
                  {ML_STAGE_LABEL_META[lbl].label}
                </option>
              ))}
            </select>
          </div>
        </div>

        <div className="mt-3 grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          {ALL_LABELS.map((lbl) => {
            const meta = ML_STAGE_LABEL_META[lbl];
            return (
              <div
                key={lbl}
                className="rounded-lg border border-slate-200 bg-slate-50 p-3 text-xs"
              >
                <span
                  className={`inline-flex items-center rounded-full border px-2.5 py-0.5 text-[11px] font-semibold ${meta.badgeClass}`}
                >
                  {meta.label}
                </span>
                <p className="mt-2 leading-relaxed text-slate-600">{meta.explanation}</p>
              </div>
            );
          })}
        </div>
      </section>

      <section className="space-y-4">
        {visibleStages.length === 0 ? (
          <EmptyUnavailableState
            title="No ML stages match the selected label filter"
            description="Change the label filter back to 'All labels' to inspect all five approved stages."
          />
        ) : (
          visibleStages.map(({ def, prediction }) => {
            const label: MlStageLabel = prediction?.label ?? "unknown";
            const meta = ML_STAGE_LABEL_META[label];
            const confidenceDisplay =
              prediction && typeof prediction.confidence === "number"
                ? `${Math.round(prediction.confidence * 100)}% (unverified model score)`
                : "Unavailable (no calibrated score)";

            return (
              <article
                key={def.key}
                className={`rounded-xl border bg-white p-5 shadow-xs ${
                  demoMode ? "border-amber-200" : "border-slate-200"
                }`}
              >
                <div className="flex flex-wrap items-start justify-between gap-4">
                  <div className="space-y-1.5">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="inline-flex h-6 w-6 items-center justify-center rounded-full bg-slate-900 text-xs font-bold text-white">
                        {def.order}
                      </span>
                      <h3 className="text-base font-semibold text-slate-900">
                        {def.title}
                      </h3>
                      <span className="font-mono text-xs text-slate-500">{def.key}</span>
                      {demoMode && (
                        <span className="rounded-full border border-amber-300 bg-amber-100 px-2 py-0.5 text-[11px] font-semibold text-amber-950">
                          Demo Prediction
                        </span>
                      )}
                    </div>
                    <p className="max-w-3xl text-sm text-slate-600">{def.description}</p>
                  </div>

                  {prediction && (
                    <button
                      type="button"
                      onClick={() => setDrawerStage(prediction)}
                      className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-100"
                    >
                      Inspect Evidence ({prediction.supportingMessages.length})
                    </button>
                  )}
                </div>

                <div className="mt-4 grid gap-3 md:grid-cols-2">
                  <div className="rounded-lg border border-slate-200 bg-slate-50 p-3.5 text-xs">
                    <p className="font-semibold uppercase tracking-wide text-slate-500">
                      AI / Model Prediction (Advisory)
                    </p>
                    <div className="mt-2 flex flex-wrap items-center gap-2">
                      <span
                        className={`inline-flex items-center rounded-full border px-2.5 py-0.5 text-xs font-semibold ${meta.badgeClass}`}
                      >
                        {meta.label}
                      </span>
                      <span className="text-slate-600">
                        Confidence:{" "}
                        <span className="font-medium text-slate-800">{confidenceDisplay}</span>
                      </span>
                    </div>
                    {prediction?.uncertaintyNote && (
                      <p className="mt-2 leading-relaxed text-slate-600">
                        <span className="font-semibold text-slate-800">Uncertainty:</span>{" "}
                        {prediction.uncertaintyNote}
                      </p>
                    )}
                    <p className="mt-2 font-mono text-[11px] text-slate-500">
                      Model: {prediction?.modelName || "Not deployed"}
                      {prediction?.modelVersion ? ` (${prediction.modelVersion})` : ""}
                    </p>
                  </div>

                  <div className="rounded-lg border border-slate-200 bg-white p-3.5 text-xs">
                    <p className="font-semibold uppercase tracking-wide text-slate-500">
                      Human Investigator Review (Separate)
                    </p>
                    <div className="mt-2 flex flex-wrap items-center gap-2">
                      <span className="inline-flex items-center rounded-full border border-slate-200 bg-slate-100 px-2.5 py-0.5 text-xs font-semibold capitalize text-slate-700">
                        {prediction?.humanReviewStatus ?? "unreviewed"}
                      </span>
                      <span className="text-slate-500">
                        {prediction?.evidenceRefs.length
                          ? `Evidence refs: ${prediction.evidenceRefs.join(", ")}`
                          : "No evidence references attached"}
                      </span>
                    </div>
                    <p className="mt-2 leading-relaxed text-slate-600">
                      Model predictions are never automatically promoted to confirmed
                      findings. Open the review workspace to record a human decision or
                      note.
                    </p>
                    <div className="mt-3">
                      <Link
                        href={`/cases/${encodedCaseId}/investigation/review`}
                        className="inline-flex rounded-md border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-800 hover:bg-slate-100"
                      >
                        Open Human Review &rarr;
                      </Link>
                    </div>
                  </div>
                </div>
              </article>
            );
          })
        )}
      </section>

      <EvidenceSourceDrawer
        open={drawerStage !== null}
        onClose={() => setDrawerStage(null)}
        title={
          drawerStage
            ? `ML Stage: ${drawerStage.stage.toUpperCase()} (${drawerStage.label})`
            : ""
        }
        caseId={caseId}
        timeZone={caseData?.tz}
        isDemo={Boolean(drawerStage?.isDemoData)}
        demoMessages={drawerStage?.isDemoData ? drawerStage.supportingMessages : []}
        demoEvidenceFiles={
          drawerStage?.isDemoData && drawerStage.evidenceRefs.length > 0
            ? drawerStage.evidenceRefs.map((ref) => ({
                evidenceId: ref,
                filename: "DEMO_synthetic_chat_export.txt",
                sourceLabel: "Demo WhatsApp Export (Synthetic)",
                fileType: "txt",
              }))
            : []
        }
      />
    </div>
  );
}