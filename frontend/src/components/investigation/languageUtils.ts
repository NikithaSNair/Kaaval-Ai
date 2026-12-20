/**
 * Language / script classification and forensic text helpers for KAAVAL-AI
 * investigation views (Conversations, Timeline, Audit Log).
 *
 * Pure read-only helpers: never mutate or normalize original evidence text.
 */

export type ScriptCategory =
  | "english"
  | "manglish"
  | "malayalam_script"
  | "mixed_en_ml"
  | "numeric_or_media"
  | "unknown";

export interface ScriptBadgeMeta {
  category: ScriptCategory;
  label: string;
  shortLabel: string;
  description: string;
  className: string;
}

const MALAYALAM_RANGE_RE = /[\u0D00-\u0D7F]/;
const LATIN_LETTER_RE = /[A-Za-z]/;

/**
 * High-precision Romanized Malayalam (Manglish) tokens used ONLY as a visual
 * script indicator hint for investigators — never used as a model prediction
 * or evidence label.
 */
const MANGLISH_HINT_TOKENS = new Set([
  "nee",
  "njan",
  "njaan",
  "ente",
  "ninte",
  "ennod",
  "ennodu",
  "ninakku",
  "ningal",
  "evide",
  "evde",
  "enth",
  "entha",
  "enthu",
  "aano",
  "alla",
  "undu",
  "und",
  "illa",
  "parayalle",
  "parayaruthu",
  "parayaruth",
  "paranju",
  "parayu",
  "vayyo",
  "chechi",
  "chetta",
  "mol",
  "mole",
  "mone",
  "da",
  "di",
  "machane",
  "kollam",
  "nallath",
  "nalla",
  "veettil",
  "veetil",
  "ammy",
  "amma",
  "achan",
  "varam",
  "varumo",
  "ayakk",
  "ayakku",
  "ayakkamo",
  "vilikkam",
  "vilikk",
  "naale",
  "innu",
  "ipo",
  "ippo",
  "mathram",
  "maathram",
  "aarkkum",
  "aarkum",
  "rahasyam",
  "santhosham",
  "venda",
  "vendum",
  "sheri",
  "seri",
  "athe",
  "onnum",
  "engane",
  "poyo",
  "pokam",
  "kazhinjo",
  "kazhinju",
  "samayam",
]);

export function classifyMessageScript(
  content: string,
  options?: { isMedia?: boolean; declaredLanguage?: string | null }
): ScriptCategory {
  if (options?.isMedia) {
    return "numeric_or_media";
  }

  const declared = options?.declaredLanguage?.trim().toLowerCase();
  if (declared) {
    if (declared === "ml_script" || declared === "malayalam" || declared === "ml") {
      return "malayalam_script";
    }
    if (declared === "mixed_en_ml" || declared === "mixed") {
      return "mixed_en_ml";
    }
    if (declared === "manglish" || declared === "romanized_malayalam") {
      return "manglish";
    }
    if (declared === "en" || declared === "english") {
      return "english";
    }
  }

  const trimmed = content.trim();
  if (!trimmed) return "unknown";

  const hasMalayalam = MALAYALAM_RANGE_RE.test(trimmed);
  const hasLatin = LATIN_LETTER_RE.test(trimmed);

  if (hasMalayalam && hasLatin) {
    return "mixed_en_ml";
  }
  if (hasMalayalam) {
    return "malayalam_script";
  }
  if (!hasLatin) {
    return options?.isMedia ? "numeric_or_media" : "unknown";
  }

  const tokens = trimmed
    .toLowerCase()
    .split(/[^a-z]+/)
    .filter(Boolean);
  let manglishHits = 0;
  for (const tok of tokens) {
    if (MANGLISH_HINT_TOKENS.has(tok)) {
      manglishHits += 1;
    }
  }
  if (manglishHits >= 2 || (tokens.length <= 5 && manglishHits >= 1)) {
    return "manglish";
  }

  return "english";
}

export const SCRIPT_META: Record<ScriptCategory, ScriptBadgeMeta> = {
  english: {
    category: "english",
    label: "English (Latin)",
    shortLabel: "EN",
    description: "Latin-script English text.",
    className: "border-slate-200 bg-slate-100 text-slate-800",
  },
  manglish: {
    category: "manglish",
    label: "Manglish (Romanized ML)",
    shortLabel: "MANGLISH",
    description: "Heuristic indicator: Romanized Malayalam in Latin script.",
    className: "border-teal-200 bg-teal-50 text-teal-900",
  },
  malayalam_script: {
    category: "malayalam_script",
    label: "Malayalam Script (Unicode)",
    shortLabel: "ML",
    description: "Native Malayalam Unicode script (U+0D00–U+0D7F).",
    className: "border-indigo-200 bg-indigo-50 text-indigo-900",
  },
  mixed_en_ml: {
    category: "mixed_en_ml",
    label: "Mixed EN / Malayalam",
    shortLabel: "MIXED",
    description: "Contains both Malayalam Unicode script and Latin text.",
    className: "border-violet-200 bg-violet-50 text-violet-900",
  },
  numeric_or_media: {
    category: "numeric_or_media",
    label: "Media / Attachment",
    shortLabel: "MEDIA",
    description: "Media item or non-textual message entry.",
    className: "border-amber-200 bg-amber-50 text-amber-900",
  },
  unknown: {
    category: "unknown",
    label: "Unclassified Script",
    shortLabel: "UNK",
    description: "Script could not be reliably determined.",
    className: "border-slate-200 bg-white text-slate-600",
  },
};

export function extractDeclaredLanguage(
  rawMetadata: Record<string, unknown> | null | undefined
): string | null {
  if (!rawMetadata) return null;
  for (const key of ["language_label", "language_style", "language_script", "language", "lang"]) {
    const val = rawMetadata[key];
    if (typeof val === "string" && val.trim()) {
      return val.trim();
    }
  }
  return null;
}

export function extractNormalizedText(
  rawMetadata: Record<string, unknown> | null | undefined
): { text: string; kind: string } | null {
  if (!rawMetadata) return null;
  const candidates: Array<{ key: string; kind: string }> = [
    { key: "normalized_text", kind: "Normalized Text" },
    { key: "normalized_manglish", kind: "Normalized Manglish" },
    { key: "english_gloss", kind: "English Gloss (Reference Only)" },
    { key: "transliteration", kind: "Transliteration" },
  ];
  for (const candidate of candidates) {
    const val = rawMetadata[candidate.key];
    if (typeof val === "string" && val.trim()) {
      return { text: val, kind: candidate.kind };
    }
  }
  return null;
}

export function shortenHash(hash: string | null | undefined, visible = 12): string {
  if (!hash) return "Unavailable";
  if (hash.length <= visible * 2 + 1) return hash;
  return `${hash.slice(0, visible)}…${hash.slice(-8)}`;
}

export function isDemoId(id: string | null | undefined): boolean {
  return typeof id === "string" && id.trim().toLowerCase().startsWith("demo-");
}

export function buildEvidenceHref(
  caseId: string,
  evidenceId?: string | null,
  options?: { demo?: boolean }
): string {
  const base = `/cases/${encodeURIComponent(caseId)}`;
  const pairs: string[] = [];
  if (evidenceId) pairs.push(`evidence=${encodeURIComponent(evidenceId)}`);
  if (options?.demo || isDemoId(evidenceId)) pairs.push("demo=1");
  return `${base}${pairs.length > 0 ? `?${pairs.join("&")}` : ""}`;
}

export function buildConversationHref(
  caseId: string,
  options?: { messageId?: string | null; evidenceId?: string | null; demo?: boolean }
): string {
  const pairs: string[] = [];
  if (options?.demo || isDemoId(options?.evidenceId) || isDemoId(options?.messageId)) {
    pairs.push("demo=1");
  }
  if (options?.evidenceId) pairs.push(`evidenceId=${encodeURIComponent(options.evidenceId)}`);
  if (options?.messageId) pairs.push(`messageId=${encodeURIComponent(options.messageId)}`);
  return `/cases/${encodeURIComponent(caseId)}/investigation/conversations${
    pairs.length > 0 ? `?${pairs.join("&")}` : ""
  }`;
}

export function buildTimelineHref(
  caseId: string,
  options?: { evidenceId?: string | null; messageId?: string | null; demo?: boolean }
): string {
  const pairs: string[] = [];
  if (options?.demo || isDemoId(options?.evidenceId) || isDemoId(options?.messageId)) {
    pairs.push("demo=1");
  }
  if (options?.evidenceId) pairs.push(`evidenceId=${encodeURIComponent(options.evidenceId)}`);
  if (options?.messageId) pairs.push(`messageId=${encodeURIComponent(options.messageId)}`);
  return `/cases/${encodeURIComponent(caseId)}/investigation/timeline${
    pairs.length > 0 ? `?${pairs.join("&")}` : ""
  }`;
}

export function safeCsvCell(value: string | number | null | undefined): string {
  const raw = value === null || value === undefined ? "" : String(value);
  const neutralized = /^[=+\-@\t\r]/.test(raw) ? `'${raw}` : raw;
  return `"${neutralized.replace(/"/g, '""')}"`;
}

export function formatIsoDateForInput(iso: string | null | undefined): string {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  return d.toISOString().slice(0, 10);
}

export type TimelineEventCategory =
  | "message"
  | "conversation_event"
  | "evidence_upload"
  | "platform_change"
  | "indicator_event"
  | "entity_interaction"
  | "analysis_event"
  | "other";

/**
 * Map raw backend TimelineEvent.event_type values (e.g. "indicator:secrecy_request",
 * "indicator:platform_migration") to normalized UI filter categories.
 *
 * Indicator prefixes MUST be checked before keyword fallbacks so values such as
 * "indicator:platform_migration" remain under "indicator_event".
 */
export function normalizeTimelineCategory(rawType: string): TimelineEventCategory {
  const t = rawType.trim().toLowerCase();
  if (t.startsWith("indicator:") || t.includes("indicator") || t.includes("finding")) {
    return "indicator_event";
  }
  if (t.includes("conversation")) return "conversation_event";
  if (t.includes("message")) return "message";
  if (t.includes("evidence") || t.includes("upload")) return "evidence_upload";
  if (t.includes("platform") || t.includes("migration")) return "platform_change";
  if (t.includes("entity") || t.includes("link") || t.includes("interaction")) {
    return "entity_interaction";
  }
  if (t.includes("analysis") || t.includes("job") || t.includes("ml")) return "analysis_event";
  return "other";
}

export function getDateRangeError(dateFrom: string, dateTo: string): string | null {
  const from = dateFrom.trim();
  const to = dateTo.trim();
  if (from && to && from > to) {
    return "Date From cannot be later than Date To.";
  }
  return null;
}

export function matchesDateRange(
  iso: string | null | undefined,
  dateFrom: string,
  dateTo: string
): boolean {
  const from = dateFrom.trim();
  const to = dateTo.trim();
  if (!from && !to) return true;
  const datePart = formatIsoDateForInput(iso);
  if (!datePart) return false;
  if (from && datePart < from) return false;
  if (to && datePart > to) return false;
  return true;
}

export function isAbortError(err: unknown): boolean {
  if (
    typeof DOMException !== "undefined" &&
    err instanceof DOMException &&
    err.name === "AbortError"
  ) {
    return true;
  }
  return (
    typeof err === "object" &&
    err !== null &&
    "name" in err &&
    (err as { name?: unknown }).name === "AbortError"
  );
}

