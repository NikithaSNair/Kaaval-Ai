import type {
  DemoIndicatorFixture,
  MlStagePrediction,
} from "./localTypes";

/**
 * DEMONSTRATION FIXTURES ONLY.
 * - Never mix these records with real API responses.
 * - Every ID uses the explicit `DEMO-FIXTURE-` prefix so it can never be mistaken
 *   for a real case evidence ID or message reference.
 * - Used only when an investigator explicitly enables Demo Preview Mode.
 */

export const DEMO_INDICATORS: readonly DemoIndicatorFixture[] = [
  {
    id: "DEMO-FIXTURE-IND-01",
    indicatorType: "secrecy_request",
    triggered: true,
    strength: 0.72,
    strengthBand: "moderate",
    reviewStatus: "pending",
    explanation:
      "Illustrative rule match showing a request to avoid telling family and delete chat history.",
    supportingMessages: [
      {
        id: "DEMO-FIXTURE-MSG-101",
        sender: "Account A (Demo)",
        timestamp: "2026-06-14T16:12:00Z",
        languageLabel: "Mixed Malayalam-English",
        content:
          "Veetil aarodum parayanda, just delete the chat after reading. ഇത് നമ്മുടെ ഇടയിൽ മാത്രം ഇരിക്കട്ടെ.",
        evidenceRef: "DEMO-FIXTURE-EV-01",
        sourceLabel: "Demo WhatsApp Export (Synthetic)",
      },
    ],
    evidenceFiles: [
      {
        evidenceId: "DEMO-FIXTURE-EV-01",
        filename: "DEMO_synthetic_chat_export.txt",
        sourceLabel: "Demo WhatsApp Export (Synthetic)",
        fileType: "txt",
      },
    ],
    isDemoData: true,
  },
  {
    id: "DEMO-FIXTURE-IND-02",
    indicatorType: "platform_migration",
    triggered: true,
    strength: 0.58,
    strengthBand: "moderate",
    reviewStatus: "needs_review",
    explanation:
      "Illustrative rule match showing a suggestion to move the conversation to another messaging app.",
    supportingMessages: [
      {
        id: "DEMO-FIXTURE-MSG-104",
        sender: "Account A (Demo)",
        timestamp: "2026-06-14T16:19:00Z",
        languageLabel: "Manglish",
        content:
          "Ivide message cheyyan safe alla, njan vera app username tharam, avide samsarikkaam.",
        evidenceRef: "DEMO-FIXTURE-EV-01",
        sourceLabel: "Demo WhatsApp Export (Synthetic)",
      },
    ],
    evidenceFiles: [
      {
        evidenceId: "DEMO-FIXTURE-EV-01",
        filename: "DEMO_synthetic_chat_export.txt",
        sourceLabel: "Demo WhatsApp Export (Synthetic)",
        fileType: "txt",
      },
    ],
    isDemoData: true,
  },
  {
    id: "DEMO-FIXTURE-IND-03",
    indicatorType: "personal_info_location",
    triggered: true,
    strength: 0.65,
    strengthBand: "moderate",
    reviewStatus: "pending",
    explanation:
      "Illustrative rule match asking for school timing and routine location details.",
    supportingMessages: [
      {
        id: "DEMO-FIXTURE-MSG-109",
        sender: "Account A (Demo)",
        timestamp: "2026-06-14T16:28:00Z",
        languageLabel: "Malayalam",
        content:
          "സ്കൂൾ വിട്ടാൽ നീ സാധാരണ ഏത് ബസ് സ്റ്റോപ്പിലാണ് നിൽക്കുന്നത്? സമയം പറയൂ.",
        evidenceRef: "DEMO-FIXTURE-EV-01",
        sourceLabel: "Demo WhatsApp Export (Synthetic)",
      },
    ],
    evidenceFiles: [
      {
        evidenceId: "DEMO-FIXTURE-EV-01",
        filename: "DEMO_synthetic_chat_export.txt",
        sourceLabel: "Demo WhatsApp Export (Synthetic)",
        fileType: "txt",
      },
    ],
    isDemoData: true,
  },
  {
    id: "DEMO-FIXTURE-IND-04",
    indicatorType: "isolation_attempt",
    triggered: false,
    strength: null,
    strengthBand: null,
    reviewStatus: "pending",
    explanation: "No rule pattern matched in this illustrative demonstration set.",
    supportingMessages: [],
    evidenceFiles: [],
    isDemoData: true,
  },
  {
    id: "DEMO-FIXTURE-IND-05",
    indicatorType: "emotional_manipulation",
    triggered: true,
    strength: 0.44,
    strengthBand: "low",
    reviewStatus: "pending",
    explanation:
      "Illustrative low-strength rule match showing guilt-framing phrases requiring full context review.",
    supportingMessages: [
      {
        id: "DEMO-FIXTURE-MSG-112",
        sender: "Account A (Demo)",
        timestamp: "2026-06-14T16:34:00Z",
        languageLabel: "English",
        content:
          "I thought I was the only person who really understands you, don't make me feel ignored.",
        evidenceRef: "DEMO-FIXTURE-EV-01",
        sourceLabel: "Demo WhatsApp Export (Synthetic)",
      },
    ],
    evidenceFiles: [
      {
        evidenceId: "DEMO-FIXTURE-EV-01",
        filename: "DEMO_synthetic_chat_export.txt",
        sourceLabel: "Demo WhatsApp Export (Synthetic)",
        fileType: "txt",
      },
    ],
    isDemoData: true,
  },
  {
    id: "DEMO-FIXTURE-IND-06",
    indicatorType: "intimate_photo_request",
    triggered: false,
    strength: null,
    strengthBand: null,
    reviewStatus: "pending",
    explanation: "No rule pattern matched in this illustrative demonstration set.",
    supportingMessages: [],
    evidenceFiles: [],
    isDemoData: true,
  },
  {
    id: "DEMO-FIXTURE-IND-07",
    indicatorType: "threats_coercion",
    triggered: false,
    strength: null,
    strengthBand: null,
    reviewStatus: "pending",
    explanation: "No rule pattern matched in this illustrative demonstration set.",
    supportingMessages: [],
    evidenceFiles: [],
    isDemoData: true,
  },
] as const;

export const DEMO_ML_STAGES: readonly MlStagePrediction[] = [
  {
    stage: "trust",
    label: "present",
    confidence: null,
    uncertaintyNote:
      "Confidence score intentionally omitted: demonstration fixture does not represent calibrated model output.",
    modelName: "DeBERTa / MuRIL (Not Deployed — Demo Preview)",
    modelVersion: null,
    supportingMessages: [
      {
        id: "DEMO-FIXTURE-MSG-112",
        sender: "Account A (Demo)",
        timestamp: "2026-06-14T16:34:00Z",
        languageLabel: "English",
        content:
          "I thought I was the only person who really understands you, don't make me feel ignored.",
        evidenceRef: "DEMO-FIXTURE-EV-01",
        sourceLabel: "Demo WhatsApp Export (Synthetic)",
      },
    ],
    evidenceRefs: ["DEMO-FIXTURE-EV-01"],
    humanReviewStatus: "unreviewed",
    isDemoData: true,
  },
  {
    stage: "isolation",
    label: "unknown",
    confidence: null,
    uncertaintyNote:
      "Insufficient multi-turn context in the demo snippet. Unknown is NOT the same as absent.",
    modelName: "DeBERTa / MuRIL (Not Deployed — Demo Preview)",
    modelVersion: null,
    supportingMessages: [],
    evidenceRefs: ["DEMO-FIXTURE-EV-01"],
    humanReviewStatus: "unreviewed",
    isDemoData: true,
  },
  {
    stage: "secrecy",
    label: "present",
    confidence: null,
    uncertaintyNote:
      "Code-switched Malayalam-English text increases uncertainty; human inspection required.",
    modelName: "DeBERTa / MuRIL (Not Deployed — Demo Preview)",
    modelVersion: null,
    supportingMessages: [
      {
        id: "DEMO-FIXTURE-MSG-101",
        sender: "Account A (Demo)",
        timestamp: "2026-06-14T16:12:00Z",
        languageLabel: "Mixed Malayalam-English",
        content:
          "Veetil aarodum parayanda, just delete the chat after reading. ഇത് നമ്മുടെ ഇടയിൽ മാത്രം ഇരിക്കട്ടെ.",
        evidenceRef: "DEMO-FIXTURE-EV-01",
        sourceLabel: "Demo WhatsApp Export (Synthetic)",
      },
    ],
    evidenceRefs: ["DEMO-FIXTURE-EV-01"],
    humanReviewStatus: "unreviewed",
    isDemoData: true,
  },
  {
    stage: "sexualization",
    label: "absent",
    confidence: null,
    uncertaintyNote:
      "Illustrative absent label for demo preview only—no live classifier evaluated this case.",
    modelName: "DeBERTa / MuRIL (Not Deployed — Demo Preview)",
    modelVersion: null,
    supportingMessages: [],
    evidenceRefs: ["DEMO-FIXTURE-EV-01"],
    humanReviewStatus: "unreviewed",
    isDemoData: true,
  },
  {
    stage: "coercion",
    label: "not_applicable",
    confidence: null,
    uncertaintyNote:
      "Shown here only to illustrate the not_applicable state. Do not confuse not_applicable with absent.",
    modelName: "DeBERTa / MuRIL (Not Deployed — Demo Preview)",
    modelVersion: null,
    supportingMessages: [],
    evidenceRefs: [],
    humanReviewStatus: "unreviewed",
    isDemoData: true,
  },
] as const;