import type { TimelineEventRead } from "@/lib/types";

/**
 * DEMONSTRATION FIXTURES ONLY — NOT REAL CASE TIMELINE EVENTS.
 * Kept strictly separate from production API calls in investigationApi.ts.
 */
export const DEMO_TIMELINE_NOTICE =
  "Demonstration timeline events loaded for UI verification only. These synthetic sequences are not verified case facts.";

export interface TimelineDemoMeta {
  relatedEntities?: string[];
  processingStatus?: string;
}

export const DEMO_TIMELINE_META: Record<string, TimelineDemoMeta> = {
  "demo-tl-001": {
    relatedEntities: ["Actor_A (Demo)", "Actor_B (Demo)"],
  },
  "demo-tl-002": {
    relatedEntities: ["Actor_A (Demo)", "Actor_B (Demo)"],
  },
  "demo-tl-003": {
    relatedEntities: ["Actor_A (Demo)", "Actor_B (Demo)"],
  },
  "demo-tl-004": {
    relatedEntities: ["Handle_X (Demo)", "Platform: Instagram → Telegram"],
  },
  "demo-tl-005": {
    relatedEntities: ["DEMO_whatsapp_export_thread_01.txt"],
    processingStatus: "processed",
  },
  "demo-tl-006": {
    relatedEntities: ["Handle_X (Demo)", "Actor_B (Demo)"],
  },
  "demo-tl-007": {
    relatedEntities: ["DEMO_instagram_dm_bundle.json"],
    processingStatus: "processed",
  },
  "demo-tl-008": {
    relatedEntities: ["Rule Engine v1 (Demo)"],
  },
};

export function buildDemoTimelineEvents(caseId: string): TimelineEventRead[] {
  const evWa = {
    evidence_id: "demo-ev-wa-001",
    original_filename: "DEMO_whatsapp_export_thread_01.txt",
    file_type: "text/plain",
    source_label: "WhatsApp Export (DEMO)",
    sha256_hash: "d3a0000000000000000000000000000000000000000000000000000000demo01",
    uploaded_at: "2026-12-10T09:15:00Z",
  };
  const evIg = {
    evidence_id: "demo-ev-ig-002",
    original_filename: "DEMO_instagram_dm_bundle.json",
    file_type: "application/json",
    source_label: "Instagram DM Export (DEMO)",
    sha256_hash: "d3a0000000000000000000000000000000000000000000000000000000demo02",
    uploaded_at: "2026-12-11T11:30:00Z",
  };
  const evTg = {
    evidence_id: "demo-ev-tg-003",
    original_filename: "DEMO_telegram_voice_transcript.txt",
    file_type: "text/plain",
    source_label: "Telegram Transcript (DEMO)",
    sha256_hash: "d3a0000000000000000000000000000000000000000000000000000000demo03",
    uploaded_at: "2026-12-12T14:05:00Z",
  };

  return [
    {
      id: "demo-tl-001",
      case_id: caseId,
      evidence_file_id: evWa.evidence_id,
      source_indicator_id: null,
      event_time: "2026-12-08T15:10:00Z",
      event_type: "conversation_event",
      description: "Demo WhatsApp thread begins with study-notes check-in between Actor_A (Demo) and Actor_B (Demo).",
      importance: 1,
      related_message_ids: ["demo-msg-001", "demo-msg-002"],
      evidence: evWa,
      finding: null,
      updated_at: "2026-12-10T09:16:00Z",
    },
    {
      id: "demo-tl-002",
      case_id: caseId,
      evidence_file_id: evWa.evidence_id,
      source_indicator_id: "demo-ind-001",
      event_time: "2026-12-08T15:19:00Z",
      event_type: "message",
      description: "Malayalam Unicode message recorded: ഇത് വേറെ ആരോടും പറയണ്ട, നമ്മുടെ ഇടയിൽ മാത്രം ഇരിക്കട്ടെ.",
      importance: 3,
      related_message_ids: ["demo-msg-003"],
      evidence: evWa,
      finding: {
        id: "demo-ind-001",
        indicator_type: "secrecy_request",
        priority: "HIGH",
        review_status: "needs_review",
        evidence_stale: false,
        strength_band: "moderate",
        detection_strength: 0.68,
      },
      updated_at: "2026-12-10T09:17:00Z",
    },
    {
      id: "demo-tl-003",
      case_id: caseId,
      evidence_file_id: evWa.evidence_id,
      source_indicator_id: "demo-ind-001",
      event_time: "2026-12-08T15:20:00Z",
      event_type: "indicator:secrecy_request",
      description: "Automated deterministic rule flagged a secrecy-request pattern (uncalibrated heuristic — awaiting human review).",
      importance: 4,
      related_message_ids: ["demo-msg-003", "demo-msg-004"],
      evidence: evWa,
      finding: {
        id: "demo-ind-001",
        indicator_type: "secrecy_request",
        priority: "HIGH",
        review_status: "pending",
        evidence_stale: false,
        strength_band: "moderate",
        detection_strength: 0.68,
      },
      updated_at: "2026-12-10T09:18:00Z",
    },
    {
      id: "demo-tl-004",
      case_id: caseId,
      evidence_file_id: evIg.evidence_id,
      source_indicator_id: "demo-ind-002",
      event_time: "2026-12-09T16:40:00Z",
      event_type: "platform_change",
      description: "Reference to moving conversation from Instagram Direct to Telegram detected in demonstration bundle.",
      importance: 4,
      related_message_ids: ["demo-msg-005"],
      evidence: evIg,
      finding: {
        id: "demo-ind-002",
        indicator_type: "platform_migration",
        priority: "MEDIUM",
        review_status: "needs_review",
        evidence_stale: false,
        strength_band: "moderate",
        detection_strength: 0.61,
      },
      updated_at: "2026-12-11T11:35:00Z",
    },
    {
      id: "demo-tl-005",
      case_id: caseId,
      evidence_file_id: evWa.evidence_id,
      source_indicator_id: null,
      event_time: "2026-12-10T09:15:00Z",
      event_type: "evidence_upload",
      description: "Uploaded DEMO_whatsapp_export_thread_01.txt into evidence repository (demo hash recorded).",
      importance: 2,
      related_message_ids: [],
      evidence: evWa,
      finding: null,
      updated_at: "2026-12-10T09:15:00Z",
    },
    {
      id: "demo-tl-006",
      case_id: caseId,
      evidence_file_id: evTg.evidence_id,
      source_indicator_id: null,
      event_time: "2026-12-10T18:05:00Z",
      event_type: "entity_interaction",
      description: "Co-occurrence observed between Handle_X (Demo) and Actor_B (Demo) in Telegram demo transcript following earlier Instagram contact.",
      importance: 3,
      related_message_ids: ["demo-msg-007"],
      evidence: evTg,
      finding: null,
      updated_at: "2026-12-12T14:06:00Z",
    },
    {
      id: "demo-tl-007",
      case_id: caseId,
      evidence_file_id: evIg.evidence_id,
      source_indicator_id: null,
      event_time: "2026-12-11T11:30:00Z",
      event_type: "evidence_upload",
      description: "Uploaded DEMO_instagram_dm_bundle.json for parsing and custody tracking.",
      importance: 2,
      related_message_ids: [],
      evidence: evIg,
      finding: null,
      updated_at: "2026-12-11T11:30:00Z",
    },
    {
      id: "demo-tl-008",
      case_id: caseId,
      evidence_file_id: evTg.evidence_id,
      source_indicator_id: null,
      event_time: "2026-12-12T14:10:00Z",
      event_type: "analysis_event",
      description: "Demo pipeline analysis job started for DEMO_telegram_voice_transcript.txt (status: running).",
      importance: 2,
      related_message_ids: ["demo-msg-007"],
      evidence: evTg,
      finding: null,
      updated_at: "2026-12-12T14:10:00Z",
    },
  ];
}
