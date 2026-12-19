import assert from "node:assert/strict";
import test from "node:test";
import {
  buildConversationHref,
  buildEvidenceHref,
  classifyMessageScript,
  extractDeclaredLanguage,
  extractNormalizedText,
  formatIsoDateForInput,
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
