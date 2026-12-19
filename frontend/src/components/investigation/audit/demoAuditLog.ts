/**
 * DEMONSTRATION FIXTURES ONLY — NOT REAL AUDIT RECORDS.
 * Kept strictly separate from production API calls because no case audit-log
 * endpoint is exposed in frontend/src/lib/investigationApi.ts yet.
 */

export type AuditActionType =
  | "login"
  | "case_creation"
  | "evidence_upload"
  | "evidence_access"
  | "custody_verification"
  | "analysis"
  | "review"
  | "report_generation";

export type AuditResultStatus = "success" | "warning" | "denied" | "failed";

export interface DemoAuditLogEntry {
  id: string;
  timestamp: string;
  officerName: string;
  officerEmail: string;
  officerId: string;
  role: "admin" | "investigator" | "viewer";
  action: AuditActionType;
  actionLabel: string;
  resourceType: string;
  resourceLabel: string;
  evidenceId: string | null;
  caseReference: string;
  status: AuditResultStatus;
  summary: string;
  sourceNote: string;
  demoOnly: true;
}

export const DEMO_AUDIT_NOTICE =
  "Demonstration audit records displayed. No backend case audit-log endpoint is currently wired in frontend/src/lib/investigationApi.ts; these entries are synthetic placeholders for interface review only.";

export function buildDemoAuditEntries(
  caseId: string,
  caseNumber?: string | null
): DemoAuditLogEntry[] {
  const ref = caseNumber || `DEMO-${caseId.slice(0, 8).toUpperCase()}`;

  return [
    {
      id: "demo-aud-001",
      timestamp: "2026-12-10T09:02:11Z",
      officerName: "Officer A. Nair (Demo)",
      officerEmail: "demo.investigator@example.local",
      officerId: "DEMO-INV-01",
      role: "investigator",
      action: "login",
      actionLabel: "Login & MFA Verification",
      resourceType: "auth_session",
      resourceLabel: "Session #DEMO-S842",
      evidenceId: null,
      caseReference: ref,
      status: "success",
      summary: "Authenticated via password + TOTP MFA inside restricted portal.",
      sourceNote: "Synthetic demonstration record",
      demoOnly: true,
    },
    {
      id: "demo-aud-002",
      timestamp: "2026-12-10T09:06:44Z",
      officerName: "Officer A. Nair (Demo)",
      officerEmail: "demo.investigator@example.local",
      officerId: "DEMO-INV-01",
      role: "investigator",
      action: "case_creation",
      actionLabel: "Case Creation",
      resourceType: "case",
      resourceLabel: ref,
      evidenceId: null,
      caseReference: ref,
      status: "success",
      summary: "Created case record with Asia/Kolkata timezone and synthetic data classification.",
      sourceNote: "Synthetic demonstration record",
      demoOnly: true,
    },
    {
      id: "demo-aud-003",
      timestamp: "2026-12-10T09:15:02Z",
      officerName: "Officer A. Nair (Demo)",
      officerEmail: "demo.investigator@example.local",
      officerId: "DEMO-INV-01",
      role: "investigator",
      action: "evidence_upload",
      actionLabel: "Evidence Upload",
      resourceType: "evidence_file",
      resourceLabel: "DEMO_whatsapp_export_thread_01.txt",
      evidenceId: "demo-ev-wa-001",
      caseReference: ref,
      status: "success",
      summary: "Stored original chat export and initialised chain-of-custody sequence #1.",
      sourceNote: "Synthetic demonstration record",
      demoOnly: true,
    },
    {
      id: "demo-aud-004",
      timestamp: "2026-12-10T09:20:35Z",
      officerName: "Officer A. Nair (Demo)",
      officerEmail: "demo.investigator@example.local",
      officerId: "DEMO-INV-01",
      role: "investigator",
      action: "custody_verification",
      actionLabel: "Custody Hash Verification",
      resourceType: "evidence_file",
      resourceLabel: "DEMO_whatsapp_export_thread_01.txt",
      evidenceId: "demo-ev-wa-001",
      caseReference: ref,
      status: "success",
      summary: "Verified chain-of-custody hash chain integrity (demo event count: 2).",
      sourceNote: "Synthetic demonstration record",
      demoOnly: true,
    },
    {
      id: "demo-aud-005",
      timestamp: "2026-12-11T11:30:19Z",
      officerName: "Officer R. Menon (Demo)",
      officerEmail: "demo.analyst@example.local",
      officerId: "DEMO-INV-02",
      role: "investigator",
      action: "evidence_upload",
      actionLabel: "Evidence Upload",
      resourceType: "evidence_file",
      resourceLabel: "DEMO_instagram_dm_bundle.json",
      evidenceId: "demo-ev-ig-002",
      caseReference: ref,
      status: "success",
      summary: "Ingested Instagram DM demonstration bundle for timeline and conversation extraction.",
      sourceNote: "Synthetic demonstration record",
      demoOnly: true,
    },
    {
      id: "demo-aud-006",
      timestamp: "2026-12-11T11:42:08Z",
      officerName: "Observer V. Pillai (Demo)",
      officerEmail: "demo.viewer@example.local",
      officerId: "DEMO-VW-01",
      role: "viewer",
      action: "evidence_access",
      actionLabel: "Evidence Read Access",
      resourceType: "evidence_file",
      resourceLabel: "DEMO_instagram_dm_bundle.json",
      evidenceId: "demo-ev-ig-002",
      caseReference: ref,
      status: "success",
      summary: "Viewed extracted messages in read-only mode (no mutation permissions).",
      sourceNote: "Synthetic demonstration record",
      demoOnly: true,
    },
    {
      id: "demo-aud-007",
      timestamp: "2026-12-11T12:04:51Z",
      officerName: "Observer V. Pillai (Demo)",
      officerEmail: "demo.viewer@example.local",
      officerId: "DEMO-VW-01",
      role: "viewer",
      action: "analysis",
      actionLabel: "Run Analysis Job",
      resourceType: "analysis_job",
      resourceLabel: "Job #DEMO-J109",
      evidenceId: null,
      caseReference: ref,
      status: "denied",
      summary: "Blocked analysis execution because viewer role does not hold write privileges.",
      sourceNote: "Synthetic demonstration record",
      demoOnly: true,
    },
    {
      id: "demo-aud-008",
      timestamp: "2026-12-12T14:10:00Z",
      officerName: "Officer R. Menon (Demo)",
      officerEmail: "demo.analyst@example.local",
      officerId: "DEMO-INV-02",
      role: "investigator",
      action: "analysis",
      actionLabel: "Run Analysis Job",
      resourceType: "analysis_job",
      resourceLabel: "Job #DEMO-J112 (DEMO_telegram_voice_transcript.txt)",
      evidenceId: "demo-ev-tg-003",
      caseReference: ref,
      status: "warning",
      summary: "Queued deterministic indicator extraction; automated output requires human review.",
      sourceNote: "Synthetic demonstration record",
      demoOnly: true,
    },
    {
      id: "demo-aud-009",
      timestamp: "2026-12-12T16:18:27Z",
      officerName: "Supervisor S. Kurian (Demo)",
      officerEmail: "demo.admin@example.local",
      officerId: "DEMO-ADM-01",
      role: "admin",
      action: "review",
      actionLabel: "Human Finding Review",
      resourceType: "indicator",
      resourceLabel: "DEMO-IND-001 (secrecy_request)",
      evidenceId: "demo-ev-wa-001",
      caseReference: ref,
      status: "success",
      summary: "Marked automated secrecy-request indicator as 'needs_review' pending context check.",
      sourceNote: "Synthetic demonstration record",
      demoOnly: true,
    },
    {
      id: "demo-aud-010",
      timestamp: "2026-12-12T17:05:14Z",
      officerName: "Supervisor S. Kurian (Demo)",
      officerEmail: "demo.admin@example.local",
      officerId: "DEMO-ADM-01",
      role: "admin",
      action: "report_generation",
      actionLabel: "Report Draft Generated",
      resourceType: "report",
      resourceLabel: `DRAFT_${ref}_v0.1.pdf`,
      evidenceId: null,
      caseReference: ref,
      status: "success",
      summary: "Exported draft investigation summary clearly separating automated indicators from human review.",
      sourceNote: "Synthetic demonstration record",
      demoOnly: true,
    },
  ];
}
