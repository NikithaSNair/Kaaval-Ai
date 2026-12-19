"use client";

import Link from "next/link";
import { useParams, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useMemo, useState } from "react";
import {
  CategoryBadge,
  formatTimestamp,
  PriorityBadge,
  ReviewStatusBadge,
  StaleEvidenceBadge,
  StrengthBadge,
} from "@/components/Badges";
import { InvestigationCaseHeader } from "@/components/investigation/InvestigationCaseHeader";
import {
  buildConversationHref,
  buildEvidenceHref,
  formatIsoDateForInput,
  shortenHash,
} from "@/components/investigation/languageUtils";
import {
  buildDemoEvidenceItems,
} from "@/components/investigation/conversations/demoConversations";
import {
  buildDemoTimelineEvents,
  DEMO_TIMELINE_META,
  DEMO_TIMELINE_NOTICE,
} from "@/components/investigation/timeline/demoTimeline";
import { api, ApiError } from "@/lib/api";
import { classifyApiError, listTimelineEvents } from "@/lib/investigationApi";
import type { CaseItem, EvidenceItem, TimelineEventRead } from "@/lib/types";

type EventCategoryKey =
  | "message"
  | "conversation_event"
  | "evidence_upload"
  | "platform_change"
  | "indicator_event"
  | "entity_interaction"
  | "analysis_event"
  | "other";

interface CategoryMeta {
  key: EventCategoryKey;
  label: string;
  badgeClass: string;
  dotClass: string;
}

const CATEGORY_META: Record<EventCategoryKey, CategoryMeta> = {
  message: {
    key: "message",
    label: "Message",
    badgeClass: "border-slate-200 bg-slate-100 text-slate-800",
    dotClass: "bg-slate-600",
  },
  conversation_event: {
    key: "conversation_event",
    label: "Conversation Event",
    badgeClass: "border-cyan-200 bg-cyan-50 text-cyan-900",
    dotClass: "bg-cyan-600",
  },
  evidence_upload: {
    key: "evidence_upload",
    label: "Evidence Upload",
    badgeClass: "border-emerald-200 bg-emerald-50 text-emerald-900",
    dotClass: "bg-emerald-600",
  },
  platform_change: {
    key: "platform_change",
    label: "Platform Change",
    badgeClass: "border-amber-200 bg-amber-50 text-amber-900",
    dotClass: "bg-amber-500",
  },
  indicator_event: {
    key: "indicator_event",
    label: "Indicator Event",
    badgeClass: "border-rose-200 bg-rose-50 text-rose-900",
    dotClass: "bg-rose-600",
  },
  entity_interaction: {
    key: "entity_interaction",
    label: "Entity Interaction",
    badgeClass: "border-indigo-200 bg-indigo-50 text-indigo-900",
    dotClass: "bg-indigo-600",
  },
  analysis_event: {
    key: "analysis_event",
    label: "Analysis Event",
    badgeClass: "border-sky-200 bg-sky-50 text-sky-900",
    dotClass: "bg-sky-600",
  },
  other: {
    key: "other",
    label: "Other Event",
    badgeClass: "border-slate-200 bg-white text-slate-700",
    dotClass: "bg-slate-400",
  },
};

function normalizeCategory(rawType: string): EventCategoryKey {
  const t = rawType.toLowerCase();
  if (t.includes("message") && !t.includes("conversation")) return "message";
  if (t.includes("conversation")) return "conversation_event";
  if (t.includes("evidence") || t.includes("upload")) return "evidence_upload";
  if (t.includes("platform") || t.includes("migration")) return "platform_change";
  if (t.includes("indicator") || t.includes("finding")) return "indicator_event";
  if (t.includes("entity") || t.includes("link") || t.includes("interaction")) {
    return "entity_interaction";
  }
  if (t.includes("analysis") || t.includes("job") || t.includes("ml")) return "analysis_event";
  return "other";
}

export function InvestigationTimeline() {
  const params = useParams<{ id: string }>();
  const searchParams = useSearchParams();
  const caseId = params.id;
  const initialEvidenceId = searchParams.get("evidenceId") ?? "";

  const [caseData, setCaseData] = useState<CaseItem | null>(null);
  const [evidenceItems, setEvidenceItems] = useState<EvidenceItem[]>([]);
  const [events, setEvents] = useState<TimelineEventRead[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [demoMode, setDemoMode] = useState(false);

  // Filters
  const [searchQuery, setSearchQuery] = useState("");
  const [categoryFilter, setCategoryFilter] = useState<EventCategoryKey | "all">("all");
  const [evidenceFilter, setEvidenceFilter] = useState(initialEvidenceId);
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  const [sortOrder, setSortOrder] = useState<"asc" | "desc">("asc");

  // Selection
  const [selectedEventId, setSelectedEventId] = useState<string | null>(null);

  const loadLiveData = useCallback(async () => {
    setLoading(true);
    setError(null);
    setDemoMode(false);
    try {
      const [caseRes, evidenceRes, timelineRes] = await Promise.all([
        api<CaseItem>(`/api/v1/cases/${encodeURIComponent(caseId)}`),
        api<EvidenceItem[]>(`/api/v1/cases/${encodeURIComponent(caseId)}/evidence`),
        listTimelineEvents(caseId, {
          evidence_id: evidenceFilter || undefined,
          event_type: categoryFilter !== "all" ? categoryFilter : undefined,
          date_from: dateFrom ? `${dateFrom}T00:00:00Z` : undefined,
          date_to: dateTo ? `${dateTo}T23:59:59Z` : undefined,
          limit: 200,
          offset: 0,
        }),
      ]);
      setCaseData(caseRes);
      setEvidenceItems(evidenceRes);
      setEvents(timelineRes.items);
    } catch (err) {
      const classified = classifyApiError(err, "Failed to load investigation timeline.");
      setError(
        err instanceof ApiError
          ? classified.message
          : "Unable to load timeline events from the backend API. You can retry or switch to Demonstration Data."
      );
      setEvents([]);
    } finally {
      setLoading(false);
    }
  }, [caseId, evidenceFilter, categoryFilter, dateFrom, dateTo]);

  useEffect(() => {
    if (demoMode) return;
    void loadLiveData();
  }, [demoMode, loadLiveData]);

  function activateDemoMode() {
    setError(null);
    setDemoMode(true);
    setEvidenceItems(buildDemoEvidenceItems(caseId));
    setEvents(buildDemoTimelineEvents(caseId));
    setLoading(false);
  }

  function exitDemoMode() {
    setSelectedEventId(null);
    void loadLiveData();
  }

  const evidenceById = useMemo(() => {
    const map = new Map<string, EvidenceItem>();
    for (const ev of evidenceItems) {
      map.set(ev.id, ev);
    }
    return map;
  }, [evidenceItems]);

  const filteredEvents = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    const list = events.filter((evt) => {
      const cat = normalizeCategory(evt.event_type);
      if (categoryFilter !== "all" && cat !== categoryFilter) return false;
      if (evidenceFilter && evt.evidence_file_id !== evidenceFilter) return false;
      const evtDate = formatIsoDateForInput(evt.event_time);
      if (dateFrom && evtDate && evtDate < dateFrom) return false;
      if (dateTo && evtDate && evtDate > dateTo) return false;
      if (q) {
        const meta = demoMode ? DEMO_TIMELINE_META[evt.id] : undefined;
        const haystack = [
          evt.description,
          evt.event_type,
          evt.evidence?.original_filename ?? "",
          evt.finding?.indicator_type ?? "",
          ...evt.related_message_ids,
          ...(meta?.relatedEntities ?? []),
        ]
          .join(" ")
          .toLowerCase();
        if (!haystack.includes(q)) return false;
      }
      return true;
    });

    return [...list].sort((a, b) =>
      sortOrder === "asc"
        ? a.event_time.localeCompare(b.event_time)
        : b.event_time.localeCompare(a.event_time)
    );
  }, [events, categoryFilter, evidenceFilter, dateFrom, dateTo, searchQuery, sortOrder, demoMode]);

  useEffect(() => {
    if (filteredEvents.length === 0) {
      setSelectedEventId(null);
      return;
    }
    if (!selectedEventId || !filteredEvents.some((e) => e.id === selectedEventId)) {
      setSelectedEventId(filteredEvents[0].id);
    }
  }, [filteredEvents, selectedEventId]);

  const selectedEvent = useMemo(
    () => filteredEvents.find((e) => e.id === selectedEventId) ?? null,
    [filteredEvents, selectedEventId]
  );

  function resetFilters() {
    setSearchQuery("");
    setCategoryFilter("all");
    setEvidenceFilter("");
    setDateFrom("");
    setDateTo("");
  }

  const caseTz = caseData?.tz || "Asia/Kolkata";
  const categoryCounts = useMemo(() => {
    const counts: Record<string, number> = { all: events.length };
    for (const evt of events) {
      const cat = normalizeCategory(evt.event_type);
      counts[cat] = (counts[cat] ?? 0) + 1;
    }
    return counts;
  }, [events]);

  return (
    <div className="space-y-6">
      <InvestigationCaseHeader
        caseId={caseId}
        caseData={caseData}
        activeTab="timeline"
        title="Investigation Timeline"
        subtitle="Chronological reconstruction of messages, conversation events, evidence uploads, platform changes, indicator flags, entity interactions, and analysis jobs."
        isDemoMode={demoMode}
        onRefresh={demoMode ? exitDemoMode : () => void loadLiveData()}
        refreshing={loading}
      />

      {demoMode && (
        <div
          role="status"
          className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-amber-300 bg-amber-50 px-4 py-3 text-sm text-amber-950"
        >
          <p>
            <strong className="font-semibold">Demonstration Data:</strong> {DEMO_TIMELINE_NOTICE}
          </p>
          <button
            type="button"
            onClick={exitDemoMode}
            className="rounded-lg border border-amber-400 bg-white px-3 py-1.5 text-xs font-semibold text-amber-950 hover:bg-amber-100"
          >
            Return to Live API
          </button>
        </div>
      )}

      {error && !demoMode && (
        <div
          role="alert"
          className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-rose-200 bg-rose-50 px-4 py-3 text-sm text-rose-900"
        >
          <p>{error}</p>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => void loadLiveData()}
              className="rounded-lg border border-rose-300 bg-white px-3 py-1.5 text-xs font-medium text-rose-900 hover:bg-rose-100"
            >
              Retry
            </button>
            <button
              type="button"
              onClick={activateDemoMode}
              className="rounded-lg bg-slate-900 px-3 py-1.5 text-xs font-semibold text-white hover:bg-slate-800"
            >
              Load Demonstration Data
            </button>
          </div>
        </div>
      )}

      {/* Filters */}
      <section
        aria-label="Timeline filters"
        className="space-y-3 rounded-xl border border-slate-200 bg-white p-4 shadow-xs"
      >
        <div className="grid gap-3 md:grid-cols-2 lg:grid-cols-5">
          <div className="lg:col-span-2">
            <label htmlFor="tl-search" className="block text-[11px] font-semibold uppercase tracking-wide text-slate-500">
              Search Timeline
            </label>
            <input
              id="tl-search"
              type="search"
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              placeholder="Search description, entity, message ID, മലയാളം..."
              className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 placeholder:text-slate-400 focus:border-slate-900 focus:outline-none"
            />
          </div>

          <div>
            <label htmlFor="tl-evidence" className="block text-[11px] font-semibold uppercase tracking-wide text-slate-500">
              Source Evidence
            </label>
            <select
              id="tl-evidence"
              value={evidenceFilter}
              onChange={(e) => setEvidenceFilter(e.target.value)}
              className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-2.5 py-2 text-sm text-slate-900 focus:border-slate-900 focus:outline-none"
            >
              <option value="">All evidence files</option>
              {evidenceItems.map((ev) => (
                <option key={ev.id} value={ev.id}>
                  {ev.original_filename}
                </option>
              ))}
            </select>
          </div>

          <div>
            <label htmlFor="tl-date-from" className="block text-[11px] font-semibold uppercase tracking-wide text-slate-500">
              Date From
            </label>
            <input
              id="tl-date-from"
              type="date"
              value={dateFrom}
              onChange={(e) => setDateFrom(e.target.value)}
              className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-2.5 py-2 text-sm text-slate-900 focus:border-slate-900 focus:outline-none"
            />
          </div>

          <div>
            <label htmlFor="tl-date-to" className="block text-[11px] font-semibold uppercase tracking-wide text-slate-500">
              Date To
            </label>
            <input
              id="tl-date-to"
              type="date"
              value={dateTo}
              onChange={(e) => setDateTo(e.target.value)}
              className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-2.5 py-2 text-sm text-slate-900 focus:border-slate-900 focus:outline-none"
            />
          </div>
        </div>

        {/* Category Filter Strip */}
        <div className="flex flex-wrap items-center justify-between gap-2 border-t border-slate-100 pt-3">
          <div className="flex flex-wrap items-center gap-1.5">
            {(
              [
                ["all", "All Events"],
                ["message", "Messages"],
                ["conversation_event", "Conversation Events"],
                ["evidence_upload", "Evidence Uploads"],
                ["platform_change", "Platform Changes"],
                ["indicator_event", "Indicators"],
                ["entity_interaction", "Entity Interactions"],
                ["analysis_event", "Analysis Events"],
              ] as Array<[EventCategoryKey | "all", string]>
            ).map(([key, label]) => {
              const active = categoryFilter === key;
              return (
                <button
                  key={key}
                  type="button"
                  onClick={() => setCategoryFilter(key)}
                  className={`rounded-md border px-2.5 py-1 text-xs font-medium transition-colors ${
                    active
                      ? "border-slate-900 bg-slate-900 text-white"
                      : "border-slate-200 bg-white text-slate-700 hover:bg-slate-100"
                  }`}
                >
                  {label}
                  {typeof categoryCounts[key] === "number" ? ` (${categoryCounts[key]})` : ""}
                </button>
              );
            })}
          </div>

          <div className="flex items-center gap-2 text-xs">
            <button
              type="button"
              onClick={() => setSortOrder((s) => (s === "asc" ? "desc" : "asc"))}
              className="rounded border border-slate-300 bg-white px-2.5 py-1 font-medium text-slate-700 hover:bg-slate-100"
            >
              Sort: {sortOrder === "asc" ? "Oldest First" : "Newest First"}
            </button>
            <button
              type="button"
              onClick={resetFilters}
              className="rounded border border-slate-300 bg-white px-2.5 py-1 font-medium text-slate-700 hover:bg-slate-100"
            >
              Clear
            </button>
            {!demoMode && (
              <button
                type="button"
                onClick={activateDemoMode}
                className="rounded border border-amber-300 bg-amber-50 px-2.5 py-1 font-medium text-amber-900 hover:bg-amber-100"
              >
                Load Demo Preview
              </button>
            )}
          </div>
        </div>
      </section>

      {loading ? (
        <div className="rounded-xl border border-slate-200 bg-white p-10 text-center text-sm text-slate-600">
          Loading chronological timeline events...
        </div>
      ) : filteredEvents.length === 0 ? (
        <div className="rounded-xl border border-dashed border-slate-300 bg-white p-10 text-center">
          <h2 className="text-base font-semibold text-slate-900">No timeline events found</h2>
          <p className="mx-auto mt-1 max-w-lg text-sm text-slate-600">
            No recorded events match your current filters for this case. Run evidence analysis
            from the Case Workspace to populate real timeline events, or load demonstration data
            to preview the interface.
          </p>
          <div className="mt-5 flex flex-wrap justify-center gap-3">
            <Link
              href={buildEvidenceHref(caseId)}
              className="rounded-lg border border-slate-300 bg-white px-4 py-2 text-xs font-medium text-slate-700 hover:bg-slate-100"
            >
              Go to Case Workspace
            </Link>
            {!demoMode && (
              <button
                type="button"
                onClick={activateDemoMode}
                className="rounded-lg bg-slate-900 px-4 py-2 text-xs font-semibold text-white hover:bg-slate-800"
              >
                Load Demonstration Data
              </button>
            )}
          </div>
        </div>
      ) : (
        <div className="grid gap-4 lg:grid-cols-12">
          {/* Chronological Timeline List */}
          <section
            aria-label="Chronological events"
            className="rounded-xl border border-slate-200 bg-white p-5 lg:col-span-7"
          >
            <ol className="relative space-y-4 border-l-2 border-slate-200 pl-6">
              {filteredEvents.map((evt) => {
                const catKey = normalizeCategory(evt.event_type);
                const cat = CATEGORY_META[catKey];
                const isSelected = evt.id === selectedEventId;
                const demoMeta = demoMode ? DEMO_TIMELINE_META[evt.id] : undefined;

                return (
                  <li key={evt.id} className="relative">
                    <span
                      aria-hidden="true"
                      className={`absolute -left-[31px] top-4 h-3 w-3 rounded-full ring-4 ring-white ${cat.dotClass}`}
                    />
                    <div
                      onClick={() => setSelectedEventId(evt.id)}
                      onKeyDown={(e) => {
                        if (e.key === "Enter" || e.key === " ") {
                          e.preventDefault();
                          setSelectedEventId(evt.id);
                        }
                      }}
                      tabIndex={0}
                      role="button"
                      aria-pressed={isSelected}
                      className={`cursor-pointer rounded-xl border p-4 transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-slate-900 ${
                        isSelected
                          ? "border-slate-900 bg-sky-50/50"
                          : "border-slate-200 bg-white hover:border-slate-300 hover:bg-slate-50"
                      }`}
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <div className="flex flex-wrap items-center gap-2">
                          <span
                            className={`inline-flex items-center rounded border px-2 py-0.5 text-[11px] font-semibold ${cat.badgeClass}`}
                          >
                            {cat.label}
                          </span>
                          <span className="text-[11px] font-medium text-slate-500">
                            Importance {evt.importance}/5
                          </span>
                        </div>
                        <time className="font-mono text-xs text-slate-600">
                          {formatTimestamp(evt.event_time, caseTz)}
                        </time>
                      </div>

                      <p
                        dir="auto"
                        className="mt-2 text-sm leading-relaxed text-slate-900"
                      >
                        {evt.description}
                      </p>

                      <div className="mt-3 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-slate-500">
                        {evt.evidence && (
                          <span className="truncate font-mono text-[11px]">
                            Source: {evt.evidence.original_filename}
                          </span>
                        )}
                        {evt.related_message_ids.length > 0 && (
                          <span>{evt.related_message_ids.length} linked message(s)</span>
                        )}
                        {demoMeta?.relatedEntities && demoMeta.relatedEntities.length > 0 && (
                          <span>Entities: {demoMeta.relatedEntities.join(", ")}</span>
                        )}
                      </div>

                      {evt.finding && (
                        <div className="mt-2.5 flex flex-wrap items-center gap-1.5 border-t border-slate-100 pt-2.5">
                          <span className="text-[10px] font-semibold uppercase tracking-wide text-slate-400">
                            Automated Indicator:
                          </span>
                          <CategoryBadge value={evt.finding.indicator_type} />
                          <PriorityBadge value={evt.finding.priority} />
                          <span className="text-[10px] font-semibold uppercase tracking-wide text-slate-400 ml-1">
                            Human Review:
                          </span>
                          <ReviewStatusBadge value={evt.finding.review_status} />
                          {evt.finding.evidence_stale && <StaleEvidenceBadge />}
                        </div>
                      )}
                    </div>
                  </li>
                );
              })}
            </ol>
          </section>

          {/* Event Detail Panel */}
          <aside
            aria-label="Timeline event details"
            className="rounded-xl border border-slate-200 bg-white p-5 lg:col-span-5"
          >
            <div className="border-b border-slate-200 pb-3">
              <h2 className="text-xs font-semibold uppercase tracking-wide text-slate-600">
                Event Detail &amp; Traceability
              </h2>
            </div>

            {!selectedEvent ? (
              <p className="py-8 text-center text-sm text-slate-500">
                Select any timeline event to inspect provenance, linked messages, and source
                evidence.
              </p>
            ) : (() => {
              const cat = CATEGORY_META[normalizeCategory(selectedEvent.event_type)];
              const demoMeta = demoMode ? DEMO_TIMELINE_META[selectedEvent.id] : undefined;
              const evRecord = selectedEvent.evidence_file_id
                ? evidenceById.get(selectedEvent.evidence_file_id)
                : undefined;

              return (
                <div className="mt-4 space-y-4">
                  <div className="flex flex-wrap items-center gap-2">
                    <span
                      className={`inline-flex items-center rounded border px-2 py-0.5 text-xs font-semibold ${cat.badgeClass}`}
                    >
                      {cat.label}
                    </span>
                    <span className="font-mono text-xs text-slate-500">
                      {selectedEvent.event_type}
                    </span>
                  </div>

                  <div>
                    <p className="text-[11px] font-semibold uppercase tracking-wide text-slate-500">
                      Event Description
                    </p>
                    <p dir="auto" className="mt-1 text-sm leading-relaxed text-slate-900">
                      {selectedEvent.description}
                    </p>
                  </div>

                  <dl className="grid grid-cols-2 gap-3 text-xs">
                    <div>
                      <dt className="text-slate-500">Timestamp ({caseTz})</dt>
                      <dd className="mt-0.5 font-medium text-slate-900">
                        {formatTimestamp(selectedEvent.event_time, caseTz)}
                      </dd>
                    </div>
                    <div>
                      <dt className="text-slate-500">Importance</dt>
                      <dd className="mt-0.5 font-medium text-slate-900">
                        {selectedEvent.importance} / 5
                      </dd>
                    </div>
                    <div className="col-span-2">
                      <dt className="text-slate-500">Related Entity / Reference</dt>
                      <dd className="mt-0.5 text-slate-900">
                        {demoMeta?.relatedEntities?.length
                          ? demoMeta.relatedEntities.join(", ")
                          : "No entity reference attached to this event."}
                      </dd>
                    </div>
                  </dl>

                  {/* Distinct AI / Automated indicator vs Investigator Review box */}
                  {selectedEvent.finding && (
                    <div className="space-y-3 rounded-lg border border-slate-200 bg-slate-50 p-3">
                      <div>
                        <p className="text-[10px] font-semibold uppercase tracking-wide text-slate-500">
                          Automated Rule / AI Indicator (Uncalibrated — Not Verified Fact)
                        </p>
                        <div className="mt-1.5 flex flex-wrap items-center gap-2">
                          <CategoryBadge value={selectedEvent.finding.indicator_type} />
                          <PriorityBadge value={selectedEvent.finding.priority} />
                          <StrengthBadge
                            band={selectedEvent.finding.strength_band}
                            strength={selectedEvent.finding.detection_strength}
                          />
                        </div>
                      </div>
                      <div className="border-t border-slate-200 pt-2.5">
                        <p className="text-[10px] font-semibold uppercase tracking-wide text-slate-500">
                          Investigator Review Decision
                        </p>
                        <div className="mt-1.5 flex flex-wrap items-center gap-2">
                          <ReviewStatusBadge value={selectedEvent.finding.review_status} />
                          {selectedEvent.finding.evidence_stale && <StaleEvidenceBadge />}
                        </div>
                      </div>
                    </div>
                  )}

                  {/* Linked Messages */}
                  <div className="rounded-lg border border-slate-200 bg-white p-3">
                    <p className="text-[11px] font-semibold uppercase tracking-wide text-slate-500">
                      Related Messages ({selectedEvent.related_message_ids.length})
                    </p>
                    {selectedEvent.related_message_ids.length === 0 ? (
                      <p className="mt-1.5 text-xs text-slate-500">
                        No messages directly linked to this event.
                      </p>
                    ) : (
                      <ul className="mt-2 space-y-1.5">
                        {selectedEvent.related_message_ids.map((mid) => (
                          <li
                            key={mid}
                            className="flex items-center justify-between gap-2 rounded bg-slate-50 px-2.5 py-1.5 text-xs"
                          >
                            <span className="truncate font-mono text-slate-800">{mid}</span>
                            <Link
                              href={buildConversationHref(caseId, {
                                messageId: mid,
                                evidenceId: selectedEvent.evidence_file_id,
                              })}
                              className="shrink-0 font-medium text-sky-700 hover:underline"
                            >
                              Open Message &rarr;
                            </Link>
                          </li>
                        ))}
                      </ul>
                    )}
                  </div>

                  {/* Source Evidence */}
                  <div className="rounded-lg border border-slate-200 bg-white p-3">
                    <div className="flex items-center justify-between gap-2">
                      <p className="text-[11px] font-semibold uppercase tracking-wide text-slate-500">
                        Source Evidence Reference
                      </p>
                      {(evRecord?.processing_status || demoMeta?.processingStatus) && (
                        <span className="rounded border border-slate-200 bg-slate-50 px-1.5 py-0.5 text-[11px] capitalize text-slate-700">
                          {evRecord?.processing_status ?? demoMeta?.processingStatus}
                        </span>
                      )}
                    </div>
                    {selectedEvent.evidence ? (
                      <div className="mt-2 space-y-2 text-xs">
                        <p className="break-all font-medium text-slate-900">
                          {selectedEvent.evidence.original_filename}
                        </p>
                        <p className="font-mono text-[11px] text-slate-600">
                          SHA-256: {shortenHash(selectedEvent.evidence.sha256_hash, 10)}
                        </p>
                        <Link
                          href={buildEvidenceHref(caseId, selectedEvent.evidence.evidence_id)}
                          className="inline-flex items-center rounded-lg bg-slate-900 px-3 py-1.5 text-xs font-semibold text-white hover:bg-slate-800"
                        >
                          Open Source Evidence &rarr;
                        </Link>
                      </div>
                    ) : (
                      <p className="mt-1.5 text-xs text-slate-500">
                        No source evidence record attached.
                      </p>
                    )}
                  </div>
                </div>
              );
            })()}
          </aside>
        </div>
      )}
    </div>
  );
}
