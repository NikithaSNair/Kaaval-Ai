import type { ApprovedIndicatorCategory } from "@/lib/types";
import type { MlStageKey, MlStageLabel } from "./localTypes";

export interface IndicatorDefinition {
  key: ApprovedIndicatorCategory;
  title: string;
  description: string;
  caveat: string;
}

export const APPROVED_INDICATORS: readonly IndicatorDefinition[] = [
  {
    key: "secrecy_request",
    title: "Secrecy Request",
    description:
      "Language asking someone to hide conversations, delete messages, or keep interactions secret from parents, guardians, or peers.",
    caveat:
      "Requests for privacy or secrecy can occur in benign contexts; verify surrounding messages.",
  },
  {
    key: "intimate_photo_request",
    title: "Intimate Photo Solicitation",
    description:
      "Patterns associated with requesting private, personal, or intimate photos or videos.",
    caveat:
      "Automated keyword/rule matches may miss euphemisms or flag innocent photo requests.",
  },
  {
    key: "platform_migration",
    title: "Platform Migration",
    description:
      "Suggestions to move the conversation to another messaging app, private channel, or encrypted platform.",
    caveat:
      "Switching apps is common in everyday communication and is not evidence of harm on its own.",
  },
  {
    key: "emotional_manipulation",
    title: "Emotional Manipulation",
    description:
      "Language suggesting excessive flattery, guilt-tripping, boundary testing, or disproportionate emotional attachment.",
    caveat:
      "Emotional tone depends heavily on relationship context, age, and language nuance.",
  },
  {
    key: "isolation_attempt",
    title: "Isolation Attempt",
    description:
      "Statements encouraging distance or distrust toward family members, friends, teachers, or support networks.",
    caveat:
      "Venting about family or friends can trigger rules without indicating intentional isolation.",
  },
  {
    key: "threats_coercion",
    title: "Threats & Coercion",
    description:
      "Language indicating pressure, intimidation, blackmail, fear, or conditional demands.",
    caveat:
      "Sarcasm, quotes, or third-party reports can trigger coercion rules; read the full thread.",
  },
  {
    key: "personal_info_location",
    title: "Personal Info & Location",
    description:
      "Requests for identifying or location details such as school name, home address, daily schedule, or live location.",
    caveat:
      "Sharing locations happens routinely among acquaintances; assess who is asking and why.",
  },
] as const;

export const INDICATOR_MAP: Record<ApprovedIndicatorCategory, IndicatorDefinition> =
  APPROVED_INDICATORS.reduce(
    (acc, item) => {
      acc[item.key] = item;
      return acc;
    },
    {} as Record<ApprovedIndicatorCategory, IndicatorDefinition>
  );

export interface MlStageDefinition {
  key: MlStageKey;
  title: string;
  order: number;
  description: string;
}

export const APPROVED_ML_STAGES: readonly MlStageDefinition[] = [
  {
    key: "trust",
    title: "Trust",
    order: 1,
    description:
      "Model-level assessment of rapport building, reassurance, or trust-development patterns across a conversation segment.",
  },
  {
    key: "isolation",
    title: "Isolation",
    order: 2,
    description:
      "Model-level assessment of attempts to separate a participant from family, peers, or trusted adults.",
  },
  {
    key: "secrecy",
    title: "Secrecy",
    order: 3,
    description:
      "Model-level assessment of concealment, deleting history, or keeping contact hidden.",
  },
  {
    key: "sexualization",
    title: "Sexualization",
    order: 4,
    description:
      "Model-level assessment of inappropriate boundary crossing or sexualized conversational progression.",
  },
  {
    key: "coercion",
    title: "Coercion",
    order: 5,
    description:
      "Model-level assessment of pressure, leverage, threats, or forced compliance.",
  },
] as const;

export const ML_STAGE_LABEL_META: Record<
  MlStageLabel,
  { label: string; explanation: string; badgeClass: string }
> = {
  present: {
    label: "Present",
    explanation: "The model detected signals associated with this stage in the analysed span.",
    badgeClass: "border-amber-300 bg-amber-50 text-amber-900",
  },
  absent: {
    label: "Absent",
    explanation:
      "The model evaluated sufficient input and did not detect this stage. This is not the same as unknown or not applicable.",
    badgeClass: "border-emerald-200 bg-emerald-50 text-emerald-900",
  },
  unknown: {
    label: "Unknown",
    explanation:
      "Insufficient context, ambiguous language, or unavailable model inference. Do not treat unknown as absent.",
    badgeClass: "border-slate-300 bg-slate-100 text-slate-800",
  },
  not_applicable: {
    label: "Not Applicable",
    explanation:
      "This stage cannot be evaluated for the given record type or scope. Do not treat not applicable as absent.",
    badgeClass: "border-indigo-200 bg-indigo-50 text-indigo-900",
  },
};

export const INDICATOR_NON_PROOF_DISCLAIMER =
  "A triggered deterministic rule indicator is NOT proof of wrongdoing, intent, or guilt. It is an investigative triage signal requiring full contextual reading and qualified human review.";

export const AI_NON_AUTHORITY_DISCLAIMER =
  "Automated rule outputs and ML stage predictions are advisory only and are never automatically converted into confirmed investigative findings.";