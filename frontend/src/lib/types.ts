export type UserRole = "admin" | "investigator" | "viewer";

export type DataClass = "synthetic" | "real" | "unknown";

export interface TokenResponse {
  access_token: string;
  token_type: string;
  expires_in: number;
}

export interface UserProfile {
  id: string;
  email: string;
  officer_id: string | null;
  organisation: string | null;
  role: UserRole;
  active: boolean;
  mfa_enabled: boolean;
  is_demo: boolean;
}

export interface CaseSettings {
  dateOrder: string;
  ocrLangs: string;
  audioMaxSec: number;
  windowN: number;
  windowStep: number;
}

export interface CaseCreatePayload {
  title?: string;
  description?: string;
  data_class: DataClass;
  tz: string;
  settings: Partial<CaseSettings>;
}

export interface CaseItem {
  id: string;
  case_number: string;
  title: string | null;
  description: string | null;
  status: string;
  data_class: DataClass;
  tz: string;
  settings: CaseSettings;
  created_at: string;
  updated_at: string;
  created_by: string | null;
}

export interface JobStatusDetail {
  code: string;
  job_status: string;
  evidence_status: string;
  label: string;
  severity: string;
}

export interface JobItem {
  id: string;
  type: string;
  case_id: string;
  payload: Record<string, unknown>;
  status: "queued" | "running" | "done" | "retry" | "failed";
  attempts: number;
  created_at: string;
  claimed_at: string | null;
  error: string | null;
  result_status: string | null;
  status_detail: JobStatusDetail | null;
}

export interface EvidenceItem {
  id: string;
  case_id: string;
  original_filename: string;
  file_type: string;
  mime_type: string | null;
  file_size: number | null;
  sha256_hash: string;
  source_label: string | null;
  uploader_id: string | null;
  parent_evidence_id: string | null;
  kind: string | null;
  uploaded_at: string;
  processing_status: string;
}

export interface EvidenceUploadResult {
  evidence_id: string;
  case_id: string;
  original_filename: string;
  stored_path: string;
  sha256_hash: string;
  file_size: number;
  deduplicated: boolean;
  file_type: string | null;
  source_label: string | null;
  uploader_id: string | null;
  parent_evidence_id: string | null;
  kind: string | null;
  processing_status: string;
  children: EvidenceUploadResult[];
}

export interface CustodyEventItem {
  id: string;
  evidence_id: string;
  seq: number;
  action: string;
  actor_id: string | null;
  details: Record<string, unknown>;
  prev_hash: string;
  event_hash: string;
  timestamp: string;
}

export interface CustodyVerifyResult {
  valid: boolean;
  evidence_id: string;
  event_count: number;
  head_hash: string | null;
  failed_event_id: string | null;
  failed_seq: number | null;
}

export type ApprovedIndicatorCategory =
  | "secrecy_request"
  | "intimate_photo_request"
  | "platform_migration"
  | "emotional_manipulation"
  | "isolation_attempt"
  | "threats_coercion"
  | "personal_info_location";

export type PriorityLevel = "LOW" | "MEDIUM" | "HIGH" | "CRITICAL";

export type StrengthBand = "low" | "moderate" | "strong";

export type FindingReviewStatus =
  | "pending"
  | "accepted"
  | "rejected"
  | "needs_review";

export type ReviewTargetStatus = "accepted" | "rejected" | "needs_review";

export interface ProvenanceEvidence {
  evidence_id: string;
  original_filename: string;
  file_type: string;
  source_label: string | null;
  sha256_hash: string;
  uploaded_at: string;
}

export interface FindingSourceMessageRef {
  message_id: string;
  role: "primary" | "context";
  evidence_file_id: string | null;
  evidence_filename: string | null;
  source: string;
  sender: string | null;
  timestamp: string | null;
  content: string;
  content_sha256: string;
  raw_metadata: Record<string, unknown> | null;
  from_snapshot: boolean;
}

export interface SnapshotEvidenceInfo {
  evidence_id: string;
  original_filename: string | null;
  sha256_hash: string | null;
  file_type: string | null;
  source_label: string | null;
  uploaded_at: string | null;
  missing: boolean;
}

export interface EvidenceSnapshotEntry {
  evidence_file_id: string;
  captured_at: string | null;
  reason: string | null;
  evidence_file: SnapshotEvidenceInfo | null;
  message_ids: string[];
  messages: FindingSourceMessageRef[];
}

export interface FindingReviewRead {
  id: string;
  case_id: string;
  indicator_id: string;
  reviewer_id: string;
  previous_status: FindingReviewStatus | string;
  new_status: FindingReviewStatus | string;
  previous_priority: PriorityLevel;
  new_priority: PriorityLevel;
  notes: string | null;
  created_at: string;
}

export interface FindingTimelineRef {
  id: string;
  event_time: string;
  event_type: string;
  description: string;
  importance: number;
  evidence_file_id: string | null;
}

export interface FindingProvenance {
  case_id: string;
  source_messages: FindingSourceMessageRef[];
  source_messages_total: number;
  source_messages_truncated: boolean;
  evidence_files: ProvenanceEvidence[];
  timeline_events: FindingTimelineRef[];
  evidence_snapshots: EvidenceSnapshotEntry[];
}

export interface FindingRead {
  id: string;
  case_id: string;
  evidence_file_id: string | null;
  indicator_type: ApprovedIndicatorCategory | string;
  description: string | null;
  detection_strength: number;
  strength_band: StrengthBand | string;
  evidence_completeness: number;
  priority: PriorityLevel;
  priority_overridden: boolean;
  detector_type: string;
  model_version: string | null;
  detector_meta: Record<string, unknown>;
  review_status: FindingReviewStatus | string;
  reviewed_by: string | null;
  reviewed_at: string | null;
  evidence_stale: boolean;
  evidence_stale_at: string | null;
  supersedes_indicator_id: string | null;
  detected_at: string;
  updated_at: string;
  provenance: FindingProvenance;
  review_history: FindingReviewRead[];
}

export interface FindingListResponse {
  case_id: string;
  total: number;
  limit: number;
  offset: number;
  items: FindingRead[];
}

export interface FindingReviewRequest {
  status: ReviewTargetStatus;
  priority?: PriorityLevel;
  notes?: string;
  expected_status?: FindingReviewStatus;
  expected_updated_at?: string;
}

export interface TimelineFindingRef {
  id: string;
  indicator_type: string;
  priority: PriorityLevel;
  review_status: FindingReviewStatus | string;
  evidence_stale: boolean;
  strength_band: StrengthBand | string;
  detection_strength: number;
}

export interface TimelineEventRead {
  id: string;
  case_id: string;
  evidence_file_id: string | null;
  source_indicator_id: string | null;
  event_time: string;
  event_type: string;
  description: string;
  importance: number;
  related_message_ids: string[];
  evidence: ProvenanceEvidence | null;
  finding: TimelineFindingRef | null;
  updated_at: string;
}

export interface TimelineListResponse {
  case_id: string;
  total: number;
  limit: number;
  offset: number;
  items: TimelineEventRead[];
}

export interface MessageProvenance {
  case_id: string;
  evidence_id: string | null;
  evidence: ProvenanceEvidence | null;
  line_start: number | null;
  line_end: number | null;
  ts_raw: string | null;
  tz: string | null;
  timestamp: string | null;
}

export interface MessageRead {
  id: string;
  case_id: string;
  evidence_file_id: string | null;
  source: string;
  message_id_original: string | null;
  sender: string | null;
  receiver: string | null;
  timestamp: string | null;
  content: string;
  is_media: boolean;
  raw_metadata: Record<string, unknown> | null;
  provenance: MessageProvenance;
}

export interface MessageListResponse {
  case_id: string;
  total: number;
  limit: number;
  offset: number;
  items: MessageRead[];
}

export interface EntitySourceMessageRef {
  message_id: string;
  evidence_file_id: string | null;
  evidence_filename: string | null;
  source: string;
  sender: string | null;
  timestamp: string | null;
}

export interface EntityLinkRead {
  id: string;
  source_entity_id: string;
  target_entity_id: string;
  relation_type: string;
  confidence: number | null;
  evidence: string | null;
}

export interface EntityProvenance {
  case_id: string;
  first_seen_at: string | null;
  source_messages: EntitySourceMessageRef[];
  source_messages_total: number;
  source_messages_truncated: boolean;
  evidence_files: ProvenanceEvidence[];
  links: EntityLinkRead[];
}

export interface EntityRead {
  id: string;
  case_id: string;
  entity_type: string;
  value: string;
  normalized_value: string | null;
  confidence: number | null;
  first_seen_at: string | null;
  source_message_ids: string[];
  provenance: EntityProvenance;
}

export interface EntityListResponse {
  case_id: string;
  total: number;
  limit: number;
  offset: number;
  items: EntityRead[];
}
