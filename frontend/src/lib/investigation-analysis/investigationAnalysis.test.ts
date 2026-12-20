import assert from "node:assert/strict";
import test from "node:test";
import { DEMO_INDICATORS, DEMO_ML_STAGES } from "./demoFixtures";
import {
  buildDraftReportExportPayload,
  canSubmitBackendReview,
  canTransitionLiveFinding,
  computeReportSectionStatuses,
  createLatestRequestGuard,
  decisionToBackendStatus,
  validateReviewAction,
} from "./logic";

test("demo fixtures stay clearly labeled and never fabricate ML confidence scores", () => {
  assert.ok(DEMO_INDICATORS.length === 7);
  for (const ind of DEMO_INDICATORS) {
    assert.equal(ind.isDemoData, true);
    assert.ok(ind.id.startsWith("DEMO-FIXTURE-"), `Expected DEMO-FIXTURE- prefix on ${ind.id}`);
  }

  assert.ok(DEMO_ML_STAGES.length === 5);
  for (const stage of DEMO_ML_STAGES) {
    assert.equal(stage.isDemoData, true);
    assert.equal(stage.confidence, null);
  }
});

test("review decisions map accurately and enforce backend transition rules", () => {
  assert.equal(decisionToBackendStatus("confirm"), "accepted");
  assert.equal(decisionToBackendStatus("reject"), "rejected");
  assert.equal(decisionToBackendStatus("uncertain"), "needs_review");

  assert.equal(canTransitionLiveFinding("pending", "accepted"), true);
  assert.equal(canTransitionLiveFinding("pending", "rejected"), true);
  assert.equal(canTransitionLiveFinding("pending", "needs_review"), true);

  assert.equal(canTransitionLiveFinding("needs_review", "accepted"), true);
  assert.equal(canTransitionLiveFinding("needs_review", "rejected"), true);
  assert.equal(canTransitionLiveFinding("needs_review", "needs_review"), false);

  assert.equal(canTransitionLiveFinding("accepted", "rejected"), false);
  assert.equal(canTransitionLiveFinding("rejected", "accepted"), false);
});

test("role-based restrictions and mandatory reject notes are enforced", () => {
  assert.equal(canSubmitBackendReview("admin"), true);
  assert.equal(canSubmitBackendReview("investigator"), true);
  assert.equal(canSubmitBackendReview("viewer"), false);
  assert.equal(canSubmitBackendReview(null), false);

  const viewerBlocked = validateReviewAction({
    isLiveFinding: true,
    role: "viewer",
    currentStatus: "pending",
    choice: "confirm",
    note: "Looks relevant",
  });
  assert.equal(viewerBlocked.allowed, false);

  const rejectWithoutNote = validateReviewAction({
    isLiveFinding: true,
    role: "investigator",
    currentStatus: "pending",
    choice: "reject",
    note: "   ",
  });
  assert.equal(rejectWithoutNote.allowed, false);

  const validInvestigatorConfirm = validateReviewAction({
    isLiveFinding: true,
    role: "investigator",
    currentStatus: "pending",
    choice: "confirm",
    note: "Verified in full chat context",
  });
  assert.equal(validInvestigatorConfirm.allowed, true);
  assert.equal(validInvestigatorConfirm.targetStatus, "accepted");

  const alreadyAcceptedBlocked = validateReviewAction({
    isLiveFinding: true,
    role: "admin",
    currentStatus: "accepted",
    choice: "reject",
    note: "Attempting invalid transition",
  });
  assert.equal(alreadyAcceptedBlocked.allowed, false);

  for (const choice of ["confirm", "reject", "uncertain"] as const) {
    const unavailableMlBlocked = validateReviewAction({
      isLiveFinding: false,
      isUnavailableMlStage: true,
      role: "investigator",
      choice,
      note: "Test note",
    });
    assert.equal(unavailableMlBlocked.allowed, false);
    assert.ok(
      unavailableMlBlocked.reason?.toLowerCase().includes("unavailable"),
      `Expected unavailable reason for ${choice}`
    );
  }
});

test("report section availability never labels demo, truncated, or failed sections as live", () => {
  const demoStatuses = computeReportSectionStatuses({
    demoMode: true,
    caseStatus: "error",
    caseLoaded: false,
    evidenceStatus: "error",
    evidenceCount: 0,
    messagesStatus: "error",
    messagesLoaded: 0,
    messagesTotal: 0,
    messagesDisplayed: 0,
    entitiesStatus: "error",
    entitiesLoaded: 0,
    entitiesTotal: 0,
    entitiesDisplayed: 0,
    relationshipLinksCount: 0,
    timelineStatus: "error",
    timelineLoaded: 0,
    timelineTotal: 0,
    timelineDisplayed: 0,
    findingsStatus: "error",
    findingsLoaded: 0,
    findingsTotal: 0,
    custodyCheckedCount: 0,
    custodyFailedChecks: 0,
  });

  const byNum = (list: typeof demoStatuses, n: number) =>
    list.find((s) => s.number === n)?.availability;

  assert.equal(byNum(demoStatuses, 1), "unavailable");
  assert.equal(byNum(demoStatuses, 2), "demo");
  assert.equal(byNum(demoStatuses, 3), "unavailable");
  assert.equal(byNum(demoStatuses, 8), "demo");
  assert.equal(byNum(demoStatuses, 9), "demo");
  assert.equal(byNum(demoStatuses, 10), "unavailable");

  const partialLiveStatuses = computeReportSectionStatuses({
    demoMode: false,
    caseStatus: "ok",
    caseLoaded: true,
    evidenceStatus: "ok",
    evidenceCount: 20,
    messagesStatus: "ok",
    messagesLoaded: 25,
    messagesTotal: 100,
    messagesDisplayed: 10,
    entitiesStatus: "ok",
    entitiesLoaded: 5,
    entitiesTotal: 5,
    entitiesDisplayed: 5,
    relationshipLinksCount: 2,
    timelineStatus: "ok",
    timelineLoaded: 30,
    timelineTotal: 30,
    timelineDisplayed: 20,
    findingsStatus: "ok",
    findingsLoaded: 200,
    findingsTotal: 245,
    custodyCheckedCount: 15,
    custodyFailedChecks: 1,
  });

  assert.equal(byNum(partialLiveStatuses, 1), "live");
  assert.equal(byNum(partialLiveStatuses, 3), "live");
  assert.equal(byNum(partialLiveStatuses, 4), "partial");
  assert.equal(byNum(partialLiveStatuses, 5), "live");
  assert.equal(byNum(partialLiveStatuses, 6), "partial");
  assert.equal(byNum(partialLiveStatuses, 7), "partial");
  assert.equal(byNum(partialLiveStatuses, 8), "partial");
  assert.equal(byNum(partialLiveStatuses, 9), "unavailable");
  assert.equal(byNum(partialLiveStatuses, 10), "partial");
  assert.equal(byNum(partialLiveStatuses, 11), "partial");
});

test("draft report export keeps live and demo datasets strictly separated", () => {
  const liveExport = buildDraftReportExportPayload({
    demoMode: false,
    caseId: "case-123",
    exportedAt: "2026-12-19T00:00:00Z",
    disclaimer: "Non-proof",
    aiNotice: "Advisory",
    sectionStatuses: [],
    caseData: null,
    evidence: [],
    messagesPreview: [],
    entities: [],
    relationshipLinks: [],
    timeline: [],
    liveFindings: [],
    demoIndicators: DEMO_INDICATORS,
    demoMlStages: DEMO_ML_STAGES,
    custodyChecks: {},
    draftNotes: "Draft note",
  });

  assert.equal(liveExport.is_official_forensic_report, false);
  assert.equal(liveExport.contains_demo_data, false);
  assert.equal(liveExport.demo_fixture_is_real_case_evidence, null);
assert.equal(liveExport.demo_data_notice, null);
  assert.equal(liveExport.export_type, "DRAFT_CLIENT_PREVIEW_NOT_OFFICIAL_FORENSIC_REPORT");
  assert.equal(liveExport.indicator_findings_demo.length, 0);
  assert.equal(liveExport.ml_stages_live, null);
  assert.equal(liveExport.ml_stages_demo.length, 0);

  const demoExport = buildDraftReportExportPayload({
    ...liveExport,
    demoMode: true,
    caseId: "case-123",
    exportedAt: "2026-12-19T00:00:00Z",
    aiNotice: "Advisory",
    sectionStatuses: [],
    caseData: null,
    evidence: [],
    messagesPreview: [],
    entities: [],
    relationshipLinks: [],
    timeline: [],
    liveFindings: [],
    demoIndicators: DEMO_INDICATORS,
    demoMlStages: DEMO_ML_STAGES,
    custodyChecks: {},
    draftNotes: "Demo note",
  });

  assert.equal(demoExport.is_official_forensic_report, false);
  assert.equal(demoExport.contains_demo_data, true);
  assert.equal(demoExport.demo_fixture_is_real_case_evidence, false);
assert.ok(demoExport.demo_data_notice?.includes("NOT real case evidence"));
  assert.equal(demoExport.export_type, "DEMO_PREVIEW_NOT_OFFICIAL_REPORT");
  assert.equal(demoExport.indicator_findings_demo.length, 7);
  assert.equal(demoExport.ml_stages_live, null);
  assert.equal(demoExport.ml_stages_demo.length, 5);
});

test("latest request guard rejects stale responses after newer request or invalidate", () => {
  const guard = createLatestRequestGuard();
  const req1 = guard.next();
  assert.equal(guard.isLatest(req1), true);

  const req2 = guard.next();
  assert.equal(guard.isLatest(req1), false);
  assert.equal(guard.isLatest(req2), true);

  guard.invalidate();
  assert.equal(guard.isLatest(req2), false);
});