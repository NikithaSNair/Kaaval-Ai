import assert from "node:assert/strict";
import test from "node:test";
import {
  buildConversationHref,
  buildEvidenceHref,
  buildTimelineHref,
  classifyMessageScript,
  extractDeclaredLanguage,
  extractNormalizedText,
  formatIsoDateForInput,
  getDateRangeError,
  isAbortError,
  isDemoId,
  matchesDateRange,
  normalizeTimelineCategory,
  safeCsvCell,
  shortenHash,
} from "./languageUtils";

test("classifyMessageScript detects English, Manglish, Malayalam Unicode, and mixed scripts", () => {
  assert.equal(
    classifyMessageScript("Hi, please share the chemistry notes for tomorrow."),
    "english"
  );
  assert.equal(
    classifyMessageScript("Athe, kazhinju. Njan ippo libraryil aanu, naale tharam."),
    "manglish"
  );
  assert.equal(
    classifyMessageScript("ഇത് വേറെ ആരോടും പറയണ്ട, നമ്മുടെ ഇടയിൽ മാത്രം ഇരിക്കട്ടെ."),
    "malayalam_script"
  );
  assert.equal(
    classifyMessageScript("Why keep it secret? എന്റെ parents-നോട് ചോദിക്കണം."),
    "mixed_en_ml"
  );
  assert.equal(
    classifyMessageScript("", { isMedia: true }),
    "numeric_or_media"
  );
  assert.equal(
    classifyMessageScript("Plain text", { declaredLanguage: "ML_SCRIPT" }),
    "malayalam_script"
  );
});

test("extractNormalizedText keeps normalized text distinct without mutating metadata", () => {
  const metadata = {
    language_label: "ML_SCRIPT",
    normalized_text: "Ithu vere aarodum parayanda.",
    english_gloss: "Do not tell anyone else.",
  };
  assert.equal(extractDeclaredLanguage(metadata), "ML_SCRIPT");
  assert.deepEqual(extractNormalizedText(metadata), {
    text: "Ithu vere aarodum parayanda.",
    kind: "Normalized Text",
  });
  assert.equal(extractNormalizedText({}), null);
  assert.equal(extractNormalizedText(null), null);
});

test("traceability href builders preserve caseId and URL-encode identifiers", () => {
  assert.equal(
    buildEvidenceHref("case/01", "ev 123"),
    "/cases/case%2F01?evidence=ev%20123"
  );
  assert.equal(buildEvidenceHref("case-01"), "/cases/case-01");
  assert.equal(
    buildConversationHref("case-01", {
      messageId: "msg-003",
      evidenceId: "ev-001",
    }),
    "/cases/case-01/investigation/conversations?evidenceId=ev-001&messageId=msg-003"
  );
});

test("safeCsvCell neutralizes spreadsheet formulas and escapes quotes", () => {
  assert.equal(safeCsvCell('=SUM(A1:A2)'), `"'=SUM(A1:A2)"`);
  assert.equal(safeCsvCell('He said "ok"'), `"He said ""ok"""`);
  assert.equal(safeCsvCell(null), `""`);
});

test("shortenHash and formatIsoDateForInput handle valid and missing values", () => {
  const digest = "a".repeat(64);
  assert.ok(shortenHash(digest, 8).includes("…"));
  assert.equal(shortenHash(null), "Unavailable");
  assert.equal(formatIsoDateForInput("2026-12-08T15:19:00Z"), "2026-12-08");
  assert.equal(formatIsoDateForInput("invalid-date"), "");
});

test("normalizeTimelineCategory maps backend indicator:* event types accurately", () => {
  assert.equal(normalizeTimelineCategory("indicator:secrecy_request"), "indicator_event");
  assert.equal(normalizeTimelineCategory("indicator:platform_migration"), "indicator_event");
  assert.equal(normalizeTimelineCategory("INDICATOR:message_deletion"), "indicator_event");
  assert.equal(normalizeTimelineCategory("indicator_event"), "indicator_event");
  assert.equal(normalizeTimelineCategory("platform_change"), "platform_change");
  assert.equal(normalizeTimelineCategory("conversation_event"), "conversation_event");
  assert.equal(normalizeTimelineCategory("message"), "message");
  assert.equal(normalizeTimelineCategory("evidence_upload"), "evidence_upload");
  assert.equal(normalizeTimelineCategory("entity_interaction"), "entity_interaction");
  assert.equal(normalizeTimelineCategory("analysis_event"), "analysis_event");
  assert.equal(normalizeTimelineCategory("custom_unknown"), "other");
});

test("getDateRangeError flags inverted date ranges and allows equal or open bounds", () => {
  assert.equal(getDateRangeError("2026-12-10", "2026-12-08"), "Date From cannot be later than Date To.");
  assert.equal(getDateRangeError("2026-12-08", "2026-12-08"), null);
  assert.equal(getDateRangeError("2026-12-08", "2026-12-10"), null);
  assert.equal(getDateRangeError("2026-12-08", ""), null);
  assert.equal(getDateRangeError("", "2026-12-10"), null);
});

test("isAbortError recognizes AbortError objects safely", () => {
  const abort = new Error("Aborted");
  abort.name = "AbortError";
  assert.equal(isAbortError(abort), true);
  assert.equal(isAbortError(new Error("Network failure")), false);
  assert.equal(isAbortError(null), false);
});

test("isDemoId and demo-aware href builders preserve demo mode, evidenceId, and messageId", () => {
  assert.equal(isDemoId("demo-ev-wa-001"), true);
  assert.equal(isDemoId("DEMO-MSG-003"), true);
  assert.equal(isDemoId("123e4567-e89b-12d3-a456-426614174000"), false);
  assert.equal(isDemoId(null), false);

  assert.equal(
    buildEvidenceHref("case-01", "demo-ev-wa-001"),
    "/cases/case-01?evidence=demo-ev-wa-001&demo=1"
  );
  assert.equal(
    buildEvidenceHref("case-01", "real-uuid-123"),
    "/cases/case-01?evidence=real-uuid-123"
  );
  assert.equal(
    buildConversationHref("case-01", {
      evidenceId: "demo-ev-wa-001",
      messageId: "demo-msg-003",
    }),
    "/cases/case-01/investigation/conversations?demo=1&evidenceId=demo-ev-wa-001&messageId=demo-msg-003"
  );
  assert.equal(
    buildTimelineHref("case-01", {
      evidenceId: "demo-ev-wa-001",
      messageId: "demo-msg-003",
    }),
    "/cases/case-01/investigation/timeline?demo=1&evidenceId=demo-ev-wa-001&messageId=demo-msg-003"
  );
});

test("classifyMessageScript classifies isMedia messages with placeholder or caption text as media", () => {
  assert.equal(
    classifyMessageScript("[Image attachment omitted in demonstration fixture]", {
      isMedia: true,
    }),
    "numeric_or_media"
  );
  assert.equal(
    classifyMessageScript("Photo caption in English", {
      isMedia: true,
      declaredLanguage: "ENGLISH",
    }),
    "numeric_or_media"
  );
});

test("matchesDateRange excludes missing or invalid timestamps when date bounds are active", () => {
  assert.equal(matchesDateRange(null, "", ""), true);
  assert.equal(matchesDateRange("invalid-date", "", ""), true);
  assert.equal(matchesDateRange(null, "2026-12-08", ""), false);
  assert.equal(matchesDateRange(undefined, "", "2026-12-10"), false);
  assert.equal(matchesDateRange("not-a-date", "2026-12-08", "2026-12-10"), false);
  assert.equal(matchesDateRange("2026-12-09T10:00:00Z", "2026-12-08", "2026-12-10"), true);
  assert.equal(matchesDateRange("2026-12-07T23:59:59Z", "2026-12-08", "2026-12-10"), false);
  assert.equal(matchesDateRange("2026-12-11T00:00:00Z", "2026-12-08", "2026-12-10"), false);
});

