import { api, ApiError } from "./api";
import type {
  ApprovedIndicatorCategory,
  EntityListResponse,
  EntityRead,
  FindingListResponse,
  FindingRead,
  FindingReviewRequest,
  FindingReviewStatus,
  MessageListResponse,
  MessageRead,
  PriorityLevel,
  TimelineListResponse,
} from "./types";

export const DEFAULT_PAGE_LIMIT = 50;
export const MAX_PAGE_LIMIT = 200;

export interface PaginationParams {
  limit?: number;
  offset?: number;
}

export interface FindingsFilterParams extends PaginationParams {
  indicator_type?: ApprovedIndicatorCategory;
  priority?: PriorityLevel;
  review_status?: FindingReviewStatus;
  evidence_id?: string;
  evidence_stale?: boolean;
}

export interface TimelineFilterParams extends PaginationParams {
  evidence_id?: string;
  event_type?: string;
  date_from?: string;
  date_to?: string;
}

export interface MessagesFilterParams extends PaginationParams {
  evidence_id?: string;
  q?: string;
  sender?: string;
  source?: string;
  date_from?: string;
  date_to?: string;
}

export interface EntitiesFilterParams extends PaginationParams {
  entity_type?: string;
  q?: string;
  evidence_id?: string;
}

export type InvestigationErrorKind =
  | "unauthorized"
  | "forbidden"
  | "not_found"
  | "conflict"
  | "validation"
  | "unknown";

export interface ClassifiedApiError {
  kind: InvestigationErrorKind;
  status: number;
  message: string;
}

function appendPagination(
  search: URLSearchParams,
  params?: PaginationParams
): void {
  if (params?.limit !== undefined) {
    const clampedLimit = Math.min(
      MAX_PAGE_LIMIT,
      Math.max(1, Math.trunc(params.limit))
    );
    search.set("limit", String(clampedLimit));
  }
  if (params?.offset !== undefined) {
    const clampedOffset = Math.max(0, Math.trunc(params.offset));
    search.set("offset", String(clampedOffset));
  }
}

function appendTrimmed(
  search: URLSearchParams,
  key: string,
  value?: string
): void {
  if (value === undefined) return;
  const trimmed = value.trim();
  if (trimmed) {
    search.set(key, trimmed);
  }
}

export function buildFindingsQuery(filters: FindingsFilterParams = {}): string {
  const search = new URLSearchParams();
  appendTrimmed(search, "indicator_type", filters.indicator_type);
  appendTrimmed(search, "priority", filters.priority);
  appendTrimmed(search, "review_status", filters.review_status);
  appendTrimmed(search, "evidence_id", filters.evidence_id);
  if (filters.evidence_stale !== undefined) {
    search.set("evidence_stale", String(filters.evidence_stale));
  }
  appendPagination(search, filters);
  const qs = search.toString();
  return qs ? `?${qs}` : "";
}

export function buildTimelineQuery(filters: TimelineFilterParams = {}): string {
  const search = new URLSearchParams();
  appendTrimmed(search, "evidence_id", filters.evidence_id);
  appendTrimmed(search, "event_type", filters.event_type);
  appendTrimmed(search, "date_from", filters.date_from);
  appendTrimmed(search, "date_to", filters.date_to);
  appendPagination(search, filters);
  const qs = search.toString();
  return qs ? `?${qs}` : "";
}

export function buildMessagesQuery(filters: MessagesFilterParams = {}): string {
  const search = new URLSearchParams();
  appendTrimmed(search, "evidence_id", filters.evidence_id);
  appendTrimmed(search, "q", filters.q);
  appendTrimmed(search, "sender", filters.sender);
  appendTrimmed(search, "source", filters.source);
  appendTrimmed(search, "date_from", filters.date_from);
  appendTrimmed(search, "date_to", filters.date_to);
  appendPagination(search, filters);
  const qs = search.toString();
  return qs ? `?${qs}` : "";
}

export function buildEntitiesQuery(filters: EntitiesFilterParams = {}): string {
  const search = new URLSearchParams();
  appendTrimmed(search, "entity_type", filters.entity_type);
  appendTrimmed(search, "q", filters.q);
  appendTrimmed(search, "evidence_id", filters.evidence_id);
  appendPagination(search, filters);
  const qs = search.toString();
  return qs ? `?${qs}` : "";
}

export function classifyApiError(
  err: unknown,
  fallbackMessage = "Request failed"
): ClassifiedApiError {
  if (!(err instanceof ApiError)) {
    return {
      kind: "unknown",
      status: 0,
      message: err instanceof Error && err.message ? err.message : fallbackMessage,
    };
  }

  switch (err.status) {
    case 401:
      return {
        kind: "unauthorized",
        status: 401,
        message: err.message || "Authentication required. Please sign in again.",
      };
    case 403:
      return {
        kind: "forbidden",
        status: 403,
        message: err.message || "You do not have permission for this action.",
      };
    case 404:
      return {
        kind: "not_found",
        status: 404,
        message: err.message || "Requested case record was not found.",
      };
    case 409:
      return {
        kind: "conflict",
        status: 409,
        message:
          err.message ||
          "Record changed concurrently or transition is not permitted. Refresh and retry.",
      };
    case 422:
      return {
        kind: "validation",
        status: 422,
        message: err.message || "Submitted filter or payload validation failed.",
      };
    default:
      return {
        kind: "unknown",
        status: err.status,
        message: err.message || fallbackMessage,
      };
  }
}

export async function listFindings(
  caseId: string,
  filters: FindingsFilterParams = {}
): Promise<FindingListResponse> {
  const qs = buildFindingsQuery(filters);
  return api<FindingListResponse>(
    `/api/v1/cases/${encodeURIComponent(caseId)}/findings${qs}`
  );
}

export async function getFindingDetail(
  caseId: string,
  findingId: string
): Promise<FindingRead> {
  return api<FindingRead>(
    `/api/v1/cases/${encodeURIComponent(caseId)}/findings/${encodeURIComponent(findingId)}`
  );
}

export async function submitFindingReview(
  caseId: string,
  findingId: string,
  payload: FindingReviewRequest
): Promise<FindingRead> {
  return api<FindingRead>(
    `/api/v1/cases/${encodeURIComponent(caseId)}/findings/${encodeURIComponent(findingId)}/review`,
    {
      method: "POST",
      body: JSON.stringify(payload),
    }
  );
}

export async function listTimelineEvents(
  caseId: string,
  filters: TimelineFilterParams = {}
): Promise<TimelineListResponse> {
  const qs = buildTimelineQuery(filters);
  return api<TimelineListResponse>(
    `/api/v1/cases/${encodeURIComponent(caseId)}/timeline${qs}`
  );
}

export async function listMessages(
  caseId: string,
  filters: MessagesFilterParams = {}
): Promise<MessageListResponse> {
  const qs = buildMessagesQuery(filters);
  return api<MessageListResponse>(
    `/api/v1/cases/${encodeURIComponent(caseId)}/messages${qs}`
  );
}

export async function getMessageDetail(
  caseId: string,
  messageId: string
): Promise<MessageRead> {
  return api<MessageRead>(
    `/api/v1/cases/${encodeURIComponent(caseId)}/messages/${encodeURIComponent(messageId)}`
  );
}

export async function listEntities(
  caseId: string,
  filters: EntitiesFilterParams = {}
): Promise<EntityListResponse> {
  const qs = buildEntitiesQuery(filters);
  return api<EntityListResponse>(
    `/api/v1/cases/${encodeURIComponent(caseId)}/entities${qs}`
  );
}

export async function getEntityDetail(
  caseId: string,
  entityId: string
): Promise<EntityRead> {
  return api<EntityRead>(
    `/api/v1/cases/${encodeURIComponent(caseId)}/entities/${encodeURIComponent(entityId)}`
  );
}
