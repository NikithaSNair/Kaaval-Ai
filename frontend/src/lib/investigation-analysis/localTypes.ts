import type { ApprovedIndicatorCategory, FindingReviewStatus } from "@/lib/types";

export type MlStageKey =
  | "trust"
  | "isolation"
  | "secrecy"
  | "sexualization"
  | "coercion";

export type MlStageLabel = "present" | "absent" | "unknown" | "not_applicable";

export type HumanDecisionChoice = "confirm" | "reject" | "uncertain";

export interface ScriptTaggedText {
  id: string;
  sender: string;
  timestamp: string | null;
  languageLabel: "English" | "Manglish" | "Malayalam" | "Mixed Malayalam-English";
  content: string;
  evidenceRef: string;
  sourceLabel: string;
}

export interface MlStagePrediction {
  stage: MlStageKey;
  label: MlStageLabel;
  confidence: number | null;
  uncertaintyNote: string | null;
  modelName: string | null;
  modelVersion: string | null;
  supportingMessages: ScriptTaggedText[];
  evidenceRefs: string[];
  humanReviewStatus: FindingReviewStatus | "unreviewed";
  isDemoData: boolean;
}

export interface DemoIndicatorFixture {
  id: string;
  indicatorType: ApprovedIndicatorCategory;
  triggered: boolean;
  strength: number | null;
  strengthBand: "low" | "moderate" | "strong" | null;
  reviewStatus: FindingReviewStatus;
  explanation: string;
  supportingMessages: ScriptTaggedText[];
  evidenceFiles: {
    evidenceId: string;
    filename: string;
    sourceLabel: string;
    fileType: string;
  }[];
  isDemoData: true;
}

export interface LocalReviewHistoryEntry {
  id: string;
  itemId: string;
  itemKind: "indicator" | "ml_stage";
  itemLabel: string;
  decision: HumanDecisionChoice;
  note: string;
  reviewerLabel: string;
  timestamp: string;
  persistedToBackend: boolean;
}

export interface LocalAdjudicationState {
  decision: HumanDecisionChoice;
  note: string;
  updatedAt: string;
  adjudicatedLabel: string | null;
}

export type ReportSectionAvailability = "live" | "partial" | "unavailable" | "demo";

export interface ReportSectionStatus {
  number: number;
  id: string;
  title: string;
  availability: ReportSectionAvailability;
  summaryNote: string;
}