import type {
  CaseItem,
  CustodyVerifyResult,
  EntityLinkRead,
  EntityRead,
  EvidenceItem,
  FindingRead,
  MessageRead,
  ReviewTargetStatus,
  TimelineEventRead,
  UserRole,
} from "../types";
import type {
  DemoIndicatorFixture,
  HumanDecisionChoice,
  MlStagePrediction,
  ReportSectionAvailability,
  ReportSectionStatus,
} from "./localTypes";

export type FetchState = "ok" | "error";

export function canSubmitBackendReview(role: UserRole | null): boolean {
  return role === "admin" || role === "investigator";
}

export function decisionToBackendStatus(
  choice: HumanDecisionChoice
): ReviewTargetStatus {
  if (choice === "confirm") return "accepted";
  if (choice === "reject") return "rejected";
  return "needs_review";
}

export function canTransitionLiveFinding(
  currentStatus: string,
  target: ReviewTargetStatus
): boolean {
  if (currentStatus === "pending") {
    return (
      target === "accepted" ||
      target === "rejected" ||
      target === "needs_review"
    );
  }
  if (currentStatus === "needs_review") {
    return target === "accepted" || target === "rejected";
  }
  return false;
}

export interface ReviewValidationResult {
  allowed: boolean;
  reason: string | null;
  targetStatus: ReviewTargetStatus;
}

export function validateReviewAction(input: {
  isLiveFinding: boolean;
  isUnavailableMlStage?: boolean;
  role: UserRole | null;
  currentStatus?: string;
  choice: HumanDecisionChoice;
  note: string;
}): ReviewValidationResult {
  const targetStatus = decisionToBackendStatus(input.choice);
  const trimmedNote = input.note.trim();

  if (input.isUnavailableMlStage) {
    return {
      allowed: false,
      reason:
        "ML stage classification is unavailable because the inference endpoint is not deployed and no supporting evidence is available yet.",
      targetStatus,
    };
  }

  if (input.choice === "reject" && !trimmedNote) {
    return {
      allowed: false,
      reason: "Please enter a brief investigator note explaining why this item is rejected.",
      targetStatus,
    };
  }

  if (input.isLiveFinding) {
    if (!canSubmitBackendReview(input.role)) {
      return {
        allowed: false,
        reason: "Your current role is read-only and cannot submit backend reviews.",
        targetStatus,
      };
    }

    const current = input.currentStatus ?? "pending";
    if (!canTransitionLiveFinding(current, targetStatus)) {
      return {
        allowed: false,
        reason: `Status '${current}' cannot transition to '${targetStatus}' under the backend review workflow.`,
        targetStatus,
      };
    }
  }

  return {
    allowed: true,
    reason: null,
    targetStatus,
  };
}

export interface ReportAvailabilityInput {
  demoMode: boolean;
  caseStatus: FetchState;
  caseLoaded: boolean;
  evidenceStatus: FetchState;
  evidenceCount: number;
  messagesStatus: FetchState;
  messagesLoaded: number;
  messagesTotal: number;
  messagesDisplayed: number;
  entitiesStatus: FetchState;
  entitiesLoaded: number;
  entitiesTotal: number;
  entitiesDisplayed: number;
  relationshipLinksCount: number;
  timelineStatus: FetchState;
  timelineLoaded: number;
  timelineTotal: number;
  timelineDisplayed: number;
  findingsStatus: FetchState;
  findingsLoaded: number;
  findingsTotal: number;
  custodyCheckedCount: number;
  custodyFailedChecks: number;
}

function listAvailability(
  status: FetchState,
  loaded: number,
  total: number,
  displayed: number
): ReportSectionAvailability {
  if (status !== "ok") return "unavailable";
  if (total > loaded || loaded > displayed) return "partial";
  return "live";
}

export function computeReportSectionStatuses(
  input: ReportAvailabilityInput
): ReportSectionStatus[] {
  const caseAvailability: ReportSectionAvailability =
    input.caseStatus === "ok" && input.caseLoaded ? "live" : "unavailable";

  const summaryAvailability: ReportSectionAvailability = input.demoMode
    ? "demo"
    : caseAvailability === "live"
    ? "partial"
    : "unavailable";

  const evidenceAvailability: ReportSectionAvailability =
    input.evidenceStatus === "ok" ? "live" : "unavailable";

  const messagesAvailability: ReportSectionAvailability =
    input.messagesStatus === "ok"
      ? listAvailability(
          input.messagesStatus,
          input.messagesLoaded,
          input.messagesTotal,
          input.messagesDisplayed
        )
      : input.demoMode
      ? "demo"
      : "unavailable";

  const entitiesAvailability = listAvailability(
    input.entitiesStatus,
    input.entitiesLoaded,
    input.entitiesTotal,
    input.entitiesDisplayed
  );

  const relationshipAvailability: ReportSectionAvailability =
    input.entitiesStatus === "ok" && input.relationshipLinksCount > 0
      ? "partial"
      : "unavailable";

  const timelineAvailability = listAvailability(
    input.timelineStatus,
    input.timelineLoaded,
    input.timelineTotal,
    input.timelineDisplayed
  );

  const indicatorsAvailability: ReportSectionAvailability = input.demoMode
    ? "demo"
    : listAvailability(
        input.findingsStatus,
        input.findingsLoaded,
        input.findingsTotal,
        input.findingsLoaded
      );

  const mlAvailability: ReportSectionAvailability = input.demoMode
    ? "demo"
    : "unavailable";

  // Local demo decisions are NOT official backend review records.
  const reviewAvailability: ReportSectionAvailability = input.demoMode
    ? "unavailable"
    : listAvailability(
        input.findingsStatus,
        input.findingsLoaded,
        input.findingsTotal,
        input.findingsLoaded
      );

  let custodyAvailability: ReportSectionAvailability = "unavailable";
  if (input.evidenceStatus === "ok") {
    if (input.evidenceCount === 0) {
      custodyAvailability = "unavailable";
    } else if (
      input.custodyCheckedCount === input.evidenceCount &&
      input.custodyFailedChecks === 0
    ) {
      custodyAvailability = "live";
    } else if (input.custodyCheckedCount > 0) {
      custodyAvailability = "partial";
    }
  }

  return [
    {
      number: 1,
      id: "sec-1",
      title: "Case Details",
      availability: caseAvailability,
      summaryNote: caseAvailability === "live" ? "Live case record" : "Case API unavailable",
    },
    {
      number: 2,
      id: "sec-2",
      title: "Investigation Summary",
      availability: summaryAvailability,
      summaryNote: input.demoMode ? "Includes demo counts" : "Factual counts only",
    },
    {
      number: 3,
      id: "sec-3",
      title: "Evidence Inventory",
      availability: evidenceAvailability,
      summaryNote:
        evidenceAvailability === "live" ? `${input.evidenceCount} files` : "API unavailable",
    },
    {
      number: 4,
      id: "sec-4",
      title: "Relevant Conversations",
      availability: messagesAvailability,
      summaryNote:
        messagesAvailability === "partial"
          ? `Showing ${input.messagesDisplayed} of ${input.messagesTotal}`
          : messagesAvailability === "live"
          ? `${input.messagesLoaded} messages`
          : messagesAvailability === "demo"
          ? "Demo preview text"
          : "Unavailable",
    },
    {
      number: 5,
      id: "sec-5",
      title: "Extracted Entities",
      availability: entitiesAvailability,
      summaryNote:
        entitiesAvailability === "partial"
          ? `Showing ${input.entitiesDisplayed} of ${input.entitiesTotal}`
          : entitiesAvailability === "live"
          ? `${input.entitiesLoaded} entities`
          : "Unavailable",
    },
    {
      number: 6,
      id: "sec-6",
      title: "Relationship Graph",
      availability: relationshipAvailability,
      summaryNote:
        relationshipAvailability === "partial" ? "Link table only" : "Unavailable",
    },
    {
      number: 7,
      id: "sec-7",
      title: "Investigation Timeline",
      availability: timelineAvailability,
      summaryNote:
        timelineAvailability === "partial"
          ? `Showing ${input.timelineDisplayed} of ${input.timelineTotal}`
          : timelineAvailability === "live"
          ? `${input.timelineLoaded} events`
          : "Unavailable",
    },
    {
      number: 8,
      id: "sec-8",
      title: "Indicator Analysis",
      availability: indicatorsAvailability,
      summaryNote:
        indicatorsAvailability === "demo"
          ? "Demo fixture"
          : indicatorsAvailability === "partial"
          ? `Showing ${input.findingsLoaded} of ${input.findingsTotal}`
          : indicatorsAvailability === "live"
          ? `${input.findingsLoaded} findings`
          : "Unavailable",
    },
    {
      number: 9,
      id: "sec-9",
      title: "ML Stage Findings",
      availability: mlAvailability,
      summaryNote: input.demoMode ? "Demo preview only" : "ML API not deployed",
    },
    {
      number: 10,
      id: "sec-10",
      title: "Human Review Decisions",
      availability: reviewAvailability,
      summaryNote: input.demoMode
        ? "Not available in demo mode"
        : reviewAvailability === "live"
        ? "Backend review state"
        : reviewAvailability === "partial"
        ? `Showing ${input.findingsLoaded} of ${input.findingsTotal}`
        : "Unavailable",
    },
    {
      number: 11,
      id: "sec-11",
      title: "Chain-of-Custody Summary",
      availability: custodyAvailability,
      summaryNote:
        custodyAvailability === "live"
          ? `${input.custodyCheckedCount}/${input.evidenceCount} verified`
          : custodyAvailability === "partial"
          ? `${input.custodyCheckedCount}/${input.evidenceCount} checked`
          : "Unavailable",
    },
    {
      number: 12,
      id: "sec-12",
      title: "Limitations & Investigator Notes",
      availability: "partial",
      summaryNote: "Draft local notes",
    },
  ];
}

export interface DraftReportExportInput {
  demoMode: boolean;
  caseId: string;
  exportedAt: string;
  disclaimer: string;
  aiNotice: string;
  sectionStatuses: ReportSectionStatus[];
  caseData: CaseItem | null;
  evidence: EvidenceItem[];
  messagesPreview: MessageRead[];
  entities: EntityRead[];
  relationshipLinks: EntityLinkRead[];
  timeline: TimelineEventRead[];
  liveFindings: FindingRead[];
  demoIndicators: readonly DemoIndicatorFixture[];
  demoMlStages: readonly MlStagePrediction[];
  custodyChecks: Record<string, CustodyVerifyResult>;
  draftNotes: string;
}

export function buildDraftReportExportPayload(input: DraftReportExportInput) {
  return {
    export_type: input.demoMode
      ? "DEMO_PREVIEW_NOT_OFFICIAL_REPORT"
      : "DRAFT_CLIENT_PREVIEW_NOT_OFFICIAL_FORENSIC_REPORT",
    is_official_forensic_report: false,
    contains_demo_data: input.demoMode,
    demo_fixture_is_real_case_evidence: input.demoMode ? false : null,
    demo_data_notice: input.demoMode
      ? "Demo fixture records (DEMO-FIXTURE-* IDs) in this export are synthetic preview data and are NOT real case evidence, even when case_details reflects a real case record."
      : null,
    exported_at: input.exportedAt,
    case_id: input.caseId,
    disclaimer: input.disclaimer,
    ai_notice: input.aiNotice,
    section_statuses: input.sectionStatuses,
    case_details: input.caseData,
    evidence_inventory: input.evidence,
    messages_preview: input.messagesPreview,
    entities: input.entities,
    relationship_links: input.relationshipLinks,
    timeline: input.timeline,
    indicator_findings_live: input.liveFindings,
    indicator_findings_demo: input.demoMode ? input.demoIndicators : [],
    ml_stages_live: null,
    ml_stages_demo: input.demoMode ? input.demoMlStages : [],
    custody_verification: input.custodyChecks,
    investigator_draft_notes_local_only: input.draftNotes,
  };
}

/**
 * Prevents older in-flight async responses from overwriting newer UI state
 * when switching cases, refreshing rapidly, or changing modes.
 */
export function createLatestRequestGuard() {
  let latestId = 0;
  return {
    next(): number {
      latestId += 1;
      return latestId;
    },
    isLatest(requestId: number): boolean {
      return requestId === latestId;
    },
    invalidate(): void {
      latestId += 1;
    },
  };
}