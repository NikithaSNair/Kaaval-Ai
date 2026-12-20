"use client";

import Link from "next/link";
import { useParams, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { formatTimestamp } from "@/components/Badges";
import { InvestigationCaseHeader } from "@/components/investigation/InvestigationCaseHeader";
import {
  buildEvidenceHref,
  buildTimelineHref,
  classifyMessageScript,
  extractDeclaredLanguage,
  extractNormalizedText,
  getDateRangeError,
  isAbortError,
  isDemoId,
  matchesDateRange,
  SCRIPT_META,
  type ScriptCategory,
  shortenHash,
} from "@/components/investigation/languageUtils";
import {
  buildDemoEvidenceItems,
  buildDemoMessages,
  DEMO_CONVERSATIONS_NOTICE,
} from "@/components/investigation/conversations/demoConversations";
import { api, ApiError } from "@/lib/api";
import {
  classifyApiError,
  getMessageDetail,
  listMessages,
} from "@/lib/investigationApi";
import type { CaseItem, EvidenceItem, MessageRead } from "@/lib/types";

const MESSAGE_PAGE_SIZE = 200;

interface ConversationGroup {
  key: string;
  title: string;
  source: string;
  evidenceId: string | null;
  filename: string | null;
  participants: string[];
  messages: MessageRead[];
  latestTimestamp: string | null;
  processingStatus: string | null;
}

const EVIDENCE_STATUS_STYLE: Record<string, string> = {
  processed: "border-emerald-200 bg-emerald-50 text-emerald-800",
  done: "border-emerald-200 bg-emerald-50 text-emerald-800",
  completed: "border-emerald-200 bg-emerald-50 text-emerald-800",
  running: "border-sky-200 bg-sky-50 text-sky-800",
  processing: "border-sky-200 bg-sky-50 text-sky-800",
  queued: "border-slate-200 bg-slate-100 text-slate-700",
  pending: "border-amber-200 bg-amber-50 text-amber-800",
  failed: "border-rose-200 bg-rose-50 text-rose-800",
};

function EvidenceProcessingBadge({ status }: { status: string | null | undefined }) {
  if (!status) {
    return (
      <span className="inline-flex items-center rounded border border-slate-200 bg-slate-50 px-1.5 py-0.5 text-[11px] font-medium text-slate-500">
        Status unavailable
      </span>
    );
  }
  const key = status.toLowerCase();
  const style = EVIDENCE_STATUS_STYLE[key] ?? "border-slate-200 bg-slate-100 text-slate-700";
  return (
    <span
      className={`inline-flex items-center rounded border px-1.5 py-0.5 text-[11px] font-medium capitalize ${style}`}
    >
      {status}
    </span>
  );
}

export function ConversationViewer() {
  const params = useParams<{ id: string }>();
  const searchParams = useSearchParams();
  const caseId = params.id;
  const initialEvidenceId = searchParams.get("evidenceId") ?? "";
  const initialMessageId = searchParams.get("messageId") ?? "";
  const initialDemoRequested =
    searchParams.get("demo") === "1" ||
    isDemoId(initialEvidenceId) ||
    isDemoId(initialMessageId);

  const [caseData, setCaseData] = useState<CaseItem | null>(null);
  const [evidenceItems, setEvidenceItems] = useState<EvidenceItem[]>(() =>
    initialDemoRequested ? buildDemoEvidenceItems(caseId) : []
  );
  const [messages, setMessages] = useState<MessageRead[]>(() =>
    initialDemoRequested ? buildDemoMessages(caseId) : []
  );
  const [totalMessages, setTotalMessages] = useState(() =>
    initialDemoRequested ? buildDemoMessages(caseId).length : 0
  );
  const [loadingMore, setLoadingMore] = useState(false);
  const [loading, setLoading] = useState(!initialDemoRequested);
  const [error, setError] = useState<string | null>(null);
  const [demoMode, setDemoMode] = useState(initialDemoRequested);

  const requestSeqRef = useRef(0);
  const detailRequestSeqRef = useRef(0);
  const abortControllerRef = useRef<AbortController | null>(null);
  const demoModeRef = useRef(initialDemoRequested);
  const appliedInitialMessageRef = useRef(false);

  // Filters
  const [searchQuery, setSearchQuery] = useState("");
  const [senderFilter, setSenderFilter] = useState("all");
  const [sourceFilter, setSourceFilter] = useState("all");
  const [evidenceFilter, setEvidenceFilter] = useState(initialEvidenceId);
  const [scriptFilter, setScriptFilter] = useState<ScriptCategory | "all">("all");
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");

  // Selection
  const [selectedGroupKey, setSelectedGroupKey] = useState<string | null>(null);
  const [selectedMessageId, setSelectedMessageId] = useState<string>(initialMessageId);
  const [messageDetail, setMessageDetail] = useState<MessageRead | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [copiedHash, setCopiedHash] = useState<string | null>(null);

  const dateRangeError = getDateRangeError(dateFrom, dateTo);

  useEffect(() => {
    demoModeRef.current = demoMode;
  }, [demoMode]);

  useEffect(() => {
    return () => {
      requestSeqRef.current += 1;
      detailRequestSeqRef.current += 1;
      abortControllerRef.current?.abort();
    };
  }, []);

  const loadLiveData = useCallback(async () => {
    if (demoModeRef.current) return;

    if (isDemoId(evidenceFilter)) {
      demoModeRef.current = true;
      requestSeqRef.current += 1;
      detailRequestSeqRef.current += 1;
      abortControllerRef.current?.abort();
      const demoMsgs = buildDemoMessages(caseId);
      setError(null);
      setDetailLoading(false);
      setLoadingMore(false);
      setMessageDetail(null);
      setDemoMode(true);
      setEvidenceItems(buildDemoEvidenceItems(caseId));
      setMessages(demoMsgs);
      setTotalMessages(demoMsgs.length);
      setLoading(false);
      return;
    }

    if (dateRangeError) {
      requestSeqRef.current += 1;
      abortControllerRef.current?.abort();
      setError(null);
      setLoading(false);
      return;
    }

    const requestId = ++requestSeqRef.current;
    abortControllerRef.current?.abort();
    const controller = new AbortController();
    abortControllerRef.current = controller;

    setLoading(true);
    setError(null);

    try {
      const [caseRes, evidenceRes, messageRes] = await Promise.all([
        api<CaseItem>(`/api/v1/cases/${encodeURIComponent(caseId)}`, {
          signal: controller.signal,
        }),
        api<EvidenceItem[]>(`/api/v1/cases/${encodeURIComponent(caseId)}/evidence`, {
          signal: controller.signal,
        }),
        listMessages(caseId, {
          evidence_id: evidenceFilter || undefined,
          q: searchQuery.trim() || undefined,
          sender: senderFilter !== "all" ? senderFilter : undefined,
          source: sourceFilter !== "all" ? sourceFilter : undefined,
          date_from: dateFrom ? `${dateFrom}T00:00:00Z` : undefined,
          date_to: dateTo ? `${dateTo}T23:59:59Z` : undefined,
          limit: MESSAGE_PAGE_SIZE,
          offset: 0,
        }),
      ]);
      if (requestId !== requestSeqRef.current || demoModeRef.current) return;
      setCaseData(caseRes);
      setEvidenceItems(evidenceRes);
      setMessages(messageRes.items);
      setTotalMessages(messageRes.total);
    } catch (err) {
      if (requestId !== requestSeqRef.current || demoModeRef.current || isAbortError(err)) {
        return;
      }
      const classified = classifyApiError(err, "Failed to load conversation messages.");
      setError(
        err instanceof ApiError
          ? classified.message
          : "Unable to load messages from the backend API. You can retry or switch to Demonstration Data."
      );
      setMessages([]);
      setTotalMessages(0);
    } finally {
      if (requestId === requestSeqRef.current && !demoModeRef.current) {
        setLoading(false);
        setLoadingMore(false);
      }
    }
  }, [
    caseId,
    evidenceFilter,
    searchQuery,
    senderFilter,
    sourceFilter,
    dateFrom,
    dateTo,
    dateRangeError,
  ]);

  useEffect(() => {
    if (demoMode) return;
    void loadLiveData();
  }, [demoMode, loadLiveData]);

  async function loadMoreMessages() {
    if (demoModeRef.current || loading || loadingMore || messages.length >= totalMessages) {
      return;
    }
    const requestId = requestSeqRef.current;
    setLoadingMore(true);
    setError(null);
    try {
      const nextPage = await listMessages(caseId, {
        evidence_id: evidenceFilter || undefined,
        q: searchQuery.trim() || undefined,
        sender: senderFilter !== "all" ? senderFilter : undefined,
        source: sourceFilter !== "all" ? sourceFilter : undefined,
        date_from: dateFrom ? `${dateFrom}T00:00:00Z` : undefined,
        date_to: dateTo ? `${dateTo}T23:59:59Z` : undefined,
        limit: MESSAGE_PAGE_SIZE,
        offset: messages.length,
      });
      if (requestId !== requestSeqRef.current || demoModeRef.current) return;
      setMessages((prev) => {
        const seen = new Set(prev.map((m) => m.id));
        const merged = [...prev];
        for (const item of nextPage.items) {
          if (!seen.has(item.id)) {
            seen.add(item.id);
            merged.push(item);
          }
        }
        return merged;
      });
      setTotalMessages(nextPage.total);
    } catch (err) {
      if (requestId !== requestSeqRef.current || demoModeRef.current || isAbortError(err)) {
        return;
      }
      const classified = classifyApiError(err, "Failed to load additional messages.");
      setError(classified.message);
    } finally {
      if (requestId === requestSeqRef.current && !demoModeRef.current) {
        setLoadingMore(false);
      }
    }
  }

  function activateDemoMode() {
    demoModeRef.current = true;
    requestSeqRef.current += 1;
    detailRequestSeqRef.current += 1;
    abortControllerRef.current?.abort();
    const demoMsgs = buildDemoMessages(caseId);
    setError(null);
    setDetailLoading(false);
    setLoadingMore(false);
    setMessageDetail(null);
    setDemoMode(true);
    setEvidenceItems(buildDemoEvidenceItems(caseId));
    setMessages(demoMsgs);
    setTotalMessages(demoMsgs.length);
    setLoading(false);
  }

  function exitDemoMode() {
    demoModeRef.current = false;
    appliedInitialMessageRef.current = true;
    requestSeqRef.current += 1;
    detailRequestSeqRef.current += 1;
    abortControllerRef.current?.abort();
    if (isDemoId(evidenceFilter)) {
      setEvidenceFilter("");
    }
    setSelectedGroupKey(null);
    setSelectedMessageId("");
    setMessageDetail(null);
    setDetailLoading(false);
    setLoadingMore(false);
    setTotalMessages(0);
    setError(null);
    setDemoMode(false);
  }

  const evidenceStatusById = useMemo(() => {
    const map = new Map<string, EvidenceItem>();
    for (const ev of evidenceItems) {
      map.set(ev.id, ev);
    }
    return map;
  }, [evidenceItems]);

  const filteredMessages = useMemo(() => {
    if (dateRangeError) return [];
    const q = searchQuery.trim().toLowerCase();
    return messages.filter((msg) => {
      if (evidenceFilter && msg.evidence_file_id !== evidenceFilter) return false;
      if (sourceFilter !== "all" && msg.source.toLowerCase() !== sourceFilter.toLowerCase()) {
        return false;
      }
      if (senderFilter !== "all" && (msg.sender ?? "") !== senderFilter) return false;
      const script = classifyMessageScript(msg.content, {
        isMedia: msg.is_media,
        declaredLanguage: extractDeclaredLanguage(msg.raw_metadata),
      });
      if (scriptFilter !== "all" && script !== scriptFilter) return false;
      if (!matchesDateRange(msg.timestamp ?? msg.provenance.timestamp, dateFrom, dateTo)) {
        return false;
      }
      if (q) {
        const meta = msg.raw_metadata;
        const normalized = extractNormalizedText(meta)?.text ?? "";
        const extraMeta = [
          meta?.english_gloss,
          meta?.normalized_text,
          meta?.normalized_manglish,
          meta?.transliteration,
          meta?.thread_label,
        ]
          .filter((v): v is string => typeof v === "string")
          .join(" ");
        const haystack = [
          msg.content,
          normalized,
          extraMeta,
          msg.sender ?? "",
          msg.receiver ?? "",
          msg.source,
          msg.message_id_original ?? "",
          msg.provenance.evidence?.original_filename ?? "",
        ]
          .join(" ")
          .toLowerCase();
        if (!haystack.includes(q)) return false;
      }
      return true;
    });
  }, [messages, evidenceFilter, sourceFilter, senderFilter, scriptFilter, dateFrom, dateTo, dateRangeError, searchQuery]);

  const groups = useMemo<ConversationGroup[]>(() => {
    const bucket = new Map<string, MessageRead[]>();
    for (const msg of filteredMessages) {
      const key = msg.evidence_file_id ?? `source:${msg.source}`;
      const existing = bucket.get(key);
      if (existing) {
        existing.push(msg);
      } else {
        bucket.set(key, [msg]);
      }
    }

    const result: ConversationGroup[] = [];
    for (const [key, items] of bucket.entries()) {
      const sorted = [...items].sort((a, b) => {
        const ta = a.timestamp ?? a.provenance.timestamp ?? "";
        const tb = b.timestamp ?? b.provenance.timestamp ?? "";
        return ta.localeCompare(tb);
      });
      const first = sorted[0];
      const latest = sorted[sorted.length - 1];
      const participantsSet = new Set<string>();
      for (const m of sorted) {
        if (m.sender) participantsSet.add(m.sender);
        if (m.receiver) participantsSet.add(m.receiver);
      }
      const evRecord = first.evidence_file_id
        ? evidenceStatusById.get(first.evidence_file_id)
        : undefined;
      const metaTitle =
        typeof first.raw_metadata?.thread_label === "string"
          ? first.raw_metadata.thread_label
          : null;

      result.push({
        key,
        title:
          metaTitle ||
          first.provenance.evidence?.original_filename ||
          `${first.source.toUpperCase()} Thread`,
        source: first.source,
        evidenceId: first.evidence_file_id,
        filename: first.provenance.evidence?.original_filename ?? evRecord?.original_filename ?? null,
        participants: Array.from(participantsSet),
        messages: sorted,
        latestTimestamp: latest.timestamp ?? latest.provenance.timestamp ?? null,
        processingStatus: evRecord?.processing_status ?? null,
      });
    }

    return result.sort((a, b) => (b.latestTimestamp ?? "").localeCompare(a.latestTimestamp ?? ""));
  }, [filteredMessages, evidenceStatusById]);

  useEffect(() => {
    if (groups.length === 0) {
      setSelectedGroupKey(null);
      setSelectedMessageId("");
      setMessageDetail(null);
      return;
    }
    if (!appliedInitialMessageRef.current && initialMessageId) {
      const matchGroup = groups.find((g) => g.messages.some((m) => m.id === initialMessageId));
      if (matchGroup) {
        appliedInitialMessageRef.current = true;
        setSelectedGroupKey(matchGroup.key);
        setSelectedMessageId(initialMessageId);
        setMessageDetail((cur) => (cur && cur.id === initialMessageId ? cur : null));
        return;
      }
      if (!loading) {
        appliedInitialMessageRef.current = true;
      }
    }
    const targetGroup = groups.find((g) => g.key === selectedGroupKey) ?? groups[0];
    if (selectedGroupKey !== targetGroup.key) {
      setSelectedGroupKey(targetGroup.key);
    }
    if (!selectedMessageId || !targetGroup.messages.some((m) => m.id === selectedMessageId)) {
      const fallbackId = targetGroup.messages[0]?.id ?? "";
      setSelectedMessageId(fallbackId);
      setMessageDetail((cur) => (cur && cur.id === fallbackId ? cur : null));
    }
  }, [groups, selectedGroupKey, selectedMessageId, initialMessageId, loading]);

  const activeGroup = useMemo(
    () => groups.find((g) => g.key === selectedGroupKey) ?? groups[0] ?? null,
    [groups, selectedGroupKey]
  );

  const selectedMessage = useMemo(() => {
    if (!activeGroup) return null;
    const inGroup = activeGroup.messages.find((m) => m.id === selectedMessageId);
    if (!inGroup) return null;
    if (messageDetail && messageDetail.id === inGroup.id) {
      return messageDetail;
    }
    return inGroup;
  }, [activeGroup, messageDetail, selectedMessageId]);

  useEffect(() => {
    if (!selectedMessageId || demoMode) {
      detailRequestSeqRef.current += 1;
      setDetailLoading(false);
      return;
    }
    const detailSeq = ++detailRequestSeqRef.current;
    setDetailLoading(true);
    getMessageDetail(caseId, selectedMessageId)
      .then((detail) => {
        if (detailSeq === detailRequestSeqRef.current && !demoModeRef.current) {
          setMessageDetail(detail);
        }
      })
      .catch(() => {
        // Fallback silently to the list item already rendered if detail request fails
      })
      .finally(() => {
        if (detailSeq === detailRequestSeqRef.current && !demoModeRef.current) {
          setDetailLoading(false);
        }
      });
  }, [caseId, selectedMessageId, demoMode]);

  const senderOptions = useMemo(() => {
    const set = new Set<string>();
    for (const msg of messages) {
      if (msg.sender) set.add(msg.sender);
    }
    return Array.from(set).sort();
  }, [messages]);

  const sourceOptions = useMemo(() => {
    const set = new Set<string>();
    for (const msg of messages) {
      if (msg.source) set.add(msg.source);
    }
    return Array.from(set).sort();
  }, [messages]);

  function resetFilters() {
    appliedInitialMessageRef.current = true;
    setSelectedMessageId("");
    setMessageDetail(null);
    setSearchQuery("");
    setSenderFilter("all");
    setSourceFilter("all");
    setEvidenceFilter("");
    setScriptFilter("all");
    setDateFrom("");
    setDateTo("");
  }

  async function copyText(label: string, value: string) {
    try {
      await navigator.clipboard.writeText(value);
      setCopiedHash(label);
      setTimeout(() => setCopiedHash(null), 1600);
    } catch {
      // Clipboard may be unavailable in restricted contexts
    }
  }

  const caseTz = caseData?.tz || "Asia/Kolkata";

  return (
    <div className="min-w-0 space-y-6">
      <InvestigationCaseHeader
        caseId={caseId}
        caseData={caseData}
        activeTab="conversations"
        title="Conversation Viewer"
        subtitle="Inspect extracted messages verbatim alongside script indicators, processing status, normalized representations, and source evidence provenance."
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
            <strong className="font-semibold">Demonstration Data:</strong>{" "}
            {DEMO_CONVERSATIONS_NOTICE}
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

      {/* Search & Filter Toolbar */}
      <section
        aria-label="Conversation filters"
        className="min-w-0 rounded-xl border border-slate-200 bg-white p-4 shadow-xs"
      >
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-6">
          <div className="min-w-0 sm:col-span-2 lg:col-span-2">
            <label htmlFor="conv-search" className="block text-[11px] font-semibold uppercase tracking-wide text-slate-500">
              Search Messages
            </label>
            <input
              id="conv-search"
              type="search"
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              placeholder="Search original text, Manglish, മലയാളം, sender..."
              className="mt-1 w-full min-w-0 rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900 placeholder:text-slate-400 focus:border-slate-900 focus:outline-none"
            />
          </div>

          <div>
            <label htmlFor="conv-sender" className="block text-[11px] font-semibold uppercase tracking-wide text-slate-500">
              Sender
            </label>
            <select
              id="conv-sender"
              value={senderFilter}
              onChange={(e) => setSenderFilter(e.target.value)}
              className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-2.5 py-2 text-sm text-slate-900 focus:border-slate-900 focus:outline-none"
            >
              <option value="all">All senders</option>
              {senderOptions.map((s) => (
                <option key={s} value={s}>
                  {s}
                </option>
              ))}
            </select>
          </div>

          <div>
            <label htmlFor="conv-script" className="block text-[11px] font-semibold uppercase tracking-wide text-slate-500">
              Language / Script
            </label>
            <select
              id="conv-script"
              value={scriptFilter}
              onChange={(e) => setScriptFilter(e.target.value as ScriptCategory | "all")}
              className="mt-1 w-full rounded-lg border border-slate-300 bg-white px-2.5 py-2 text-sm text-slate-900 focus:border-slate-900 focus:outline-none"
            >
              <option value="all">All scripts</option>
              <option value="english">English (Latin)</option>
              <option value="manglish">Manglish (Romanized ML)</option>
              <option value="malayalam_script">Malayalam Script (Unicode)</option>
              <option value="mixed_en_ml">Mixed EN / Malayalam</option>
              <option value="numeric_or_media">Media / Attachment</option>
            </select>
          </div>

          <div>
            <label htmlFor="conv-date-from" className="block text-[11px] font-semibold uppercase tracking-wide text-slate-500">
              Date From
            </label>
            <input
              id="conv-date-from"
              type="date"
              value={dateFrom}
              max={dateTo || undefined}
              aria-invalid={Boolean(dateRangeError)}
              aria-describedby={dateRangeError ? "conv-date-error" : undefined}
              onChange={(e) => setDateFrom(e.target.value)}
              className={`mt-1 w-full rounded-lg border bg-white px-2.5 py-2 text-sm text-slate-900 focus:outline-none ${
                dateRangeError
                  ? "border-rose-500 focus:border-rose-600"
                  : "border-slate-300 focus:border-slate-900"
              }`}
            />
          </div>

          <div>
            <label htmlFor="conv-date-to" className="block text-[11px] font-semibold uppercase tracking-wide text-slate-500">
              Date To
            </label>
            <input
              id="conv-date-to"
              type="date"
              value={dateTo}
              min={dateFrom || undefined}
              aria-invalid={Boolean(dateRangeError)}
              aria-describedby={dateRangeError ? "conv-date-error" : undefined}
              onChange={(e) => setDateTo(e.target.value)}
              className={`mt-1 w-full rounded-lg border bg-white px-2.5 py-2 text-sm text-slate-900 focus:outline-none ${
                dateRangeError
                  ? "border-rose-500 focus:border-rose-600"
                  : "border-slate-300 focus:border-slate-900"
              }`}
            />
          </div>
        </div>

        {dateRangeError && (
          <p
            id="conv-date-error"
            role="alert"
            className="mt-3 rounded-lg border border-rose-200 bg-rose-50 px-3 py-2 text-xs font-medium text-rose-900"
          >
            {dateRangeError}
          </p>
        )}

        {!demoMode && !dateRangeError && totalMessages > messages.length && (
          <div
            role="status"
            className="mt-3 flex flex-wrap items-center justify-between gap-2 rounded-lg border border-sky-200 bg-sky-50 px-3 py-2 text-xs text-sky-900"
          >
            <p>
              Showing the first <strong>{messages.length}</strong> of{" "}
              <strong>{totalMessages}</strong> matching messages. Narrow filters or load the next
              page to inspect additional messages.
            </p>
            <button
              type="button"
              onClick={() => void loadMoreMessages()}
              disabled={loadingMore}
              className="shrink-0 rounded-md border border-sky-300 bg-white px-2.5 py-1 text-xs font-semibold text-sky-900 hover:bg-sky-100 disabled:opacity-60"
            >
              {loadingMore ? "Loading..." : `Load Next ${Math.min(MESSAGE_PAGE_SIZE, totalMessages - messages.length)}`}
            </button>
          </div>
        )}

        <div className="mt-3 flex flex-wrap items-center justify-between gap-3 border-t border-slate-100 pt-3 text-xs text-slate-600">
          <div className="flex min-w-0 flex-wrap items-center gap-3">
            <label className="flex min-w-0 flex-wrap items-center gap-1.5">
              <span className="font-medium text-slate-500">Platform:</span>
              <select
                value={sourceFilter}
                onChange={(e) => setSourceFilter(e.target.value)}
                className="min-w-0 rounded border border-slate-300 bg-white px-2 py-1 text-xs text-slate-800"
              >
                <option value="all">All</option>
                {sourceOptions.map((src) => (
                  <option key={src} value={src}>
                    {src}
                  </option>
                ))}
              </select>
            </label>
            <label className="flex w-full min-w-0 flex-wrap items-center gap-1.5 sm:w-auto">
              <span className="font-medium text-slate-500">Evidence:</span>
              <select
                value={evidenceFilter}
                onChange={(e) => setEvidenceFilter(e.target.value)}
                className="w-full min-w-0 truncate rounded border border-slate-300 bg-white px-2 py-1 text-xs text-slate-800 sm:w-auto sm:max-w-[260px]"
              >
                <option value="">All evidence files</option>
                {evidenceItems.map((ev) => (
                  <option key={ev.id} value={ev.id}>
                    {ev.original_filename} ({ev.processing_status})
                  </option>
                ))}
              </select>
            </label>
            <span>
              Showing <strong className="text-slate-900">{filteredMessages.length}</strong> message(s) in{" "}
              <strong className="text-slate-900">{groups.length}</strong> conversation(s)
              {!demoMode && totalMessages > messages.length
                ? ` (${messages.length} of ${totalMessages} loaded)`
                : ""}
            </span>
          </div>

          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={resetFilters}
              className="rounded border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-100"
            >
              Clear Filters
            </button>
            {!demoMode && (
              <button
                type="button"
                onClick={activateDemoMode}
                className="rounded border border-amber-300 bg-amber-50 px-2.5 py-1 text-xs font-medium text-amber-900 hover:bg-amber-100"
              >
                Load Demo Preview
              </button>
            )}
          </div>
        </div>
      </section>

      {loading ? (
        <div className="rounded-xl border border-slate-200 bg-white p-10 text-center text-sm text-slate-600">
          Loading extracted conversations for this case...
        </div>
      ) : groups.length === 0 ? (
        <div className="rounded-xl border border-dashed border-slate-300 bg-white p-10 text-center">
          <h2 className="text-base font-semibold text-slate-900">
            {dateRangeError ? "Invalid date range" : "No messages available"}
          </h2>
          <p className="mx-auto mt-1 max-w-lg text-sm text-slate-600">
            {dateRangeError
              ? `${dateRangeError} Update the Date From or Date To field to view extracted messages.`
              : "No extracted messages match the active filters for this case. Upload and process chat evidence from the Case Workspace, or load clearly labelled demonstration data to preview the interface."}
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
        <div className="grid min-w-0 gap-4 lg:grid-cols-12">
          {/* Column 1: Conversation List */}
          <aside
            aria-label="Conversation threads"
            className="min-w-0 rounded-xl border border-slate-200 bg-white lg:col-span-3"
          >
            <div className="border-b border-slate-200 px-4 py-3">
              <h2 className="text-xs font-semibold uppercase tracking-wide text-slate-600">
                Conversations ({groups.length})
              </h2>
            </div>
            <ul className="divide-y divide-slate-100">
              {groups.map((group) => {
                const isSelected = activeGroup?.key === group.key;
                return (
                  <li key={group.key}>
                    <button
                      type="button"
                      aria-pressed={isSelected}
                      onClick={() => {
                        appliedInitialMessageRef.current = true;
                        setSelectedGroupKey(group.key);
                        const firstId = group.messages[0]?.id ?? "";
                        setSelectedMessageId(firstId);
                        setMessageDetail((cur) => (cur && cur.id === firstId ? cur : null));
                      }}
                      className={`w-full px-4 py-3 text-left transition-colors focus-visible:outline-2 focus-visible:outline-offset-[-2px] focus-visible:outline-slate-900 ${
                        isSelected
                          ? "border-l-4 border-l-slate-900 bg-slate-50"
                          : "border-l-4 border-l-transparent hover:bg-slate-50/70"
                      }`}
                    >
                      <div className="flex items-start justify-between gap-2">
                        <span className="truncate text-sm font-semibold text-slate-900">
                          {group.title}
                        </span>
                        <span className="shrink-0 rounded bg-slate-200/70 px-1.5 py-0.5 font-mono text-[10px] font-medium uppercase text-slate-700">
                          {group.source}
                        </span>
                      </div>
                      <p className="mt-1 truncate text-xs text-slate-500">
                        {group.participants.length > 0
                          ? group.participants.join(" ↔ ")
                          : "Participants unspecified"}
                      </p>
                      <div className="mt-2 flex flex-wrap items-center justify-between gap-2 text-[11px] text-slate-500">
                        <span>{group.messages.length} msg</span>
                        <EvidenceProcessingBadge status={group.processingStatus} />
                      </div>
                      {group.latestTimestamp && (
                        <p className="mt-1 text-[11px] text-slate-400">
                          Latest: {formatTimestamp(group.latestTimestamp, caseTz)}
                        </p>
                      )}
                    </button>
                  </li>
                );
              })}
            </ul>
          </aside>

          {/* Column 2: Verbatim Message Stream */}
          <section
            aria-label="Conversation message list"
            className="min-w-0 rounded-xl border border-slate-200 bg-white lg:col-span-5"
          >
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 px-4 py-3">
              <div className="min-w-0">
                <h2 className="truncate text-sm font-semibold text-slate-900">
                  {activeGroup?.title}
                </h2>
                <p className="text-xs text-slate-500">
                  Original evidence text displayed verbatim (read-only)
                </p>
              </div>
              {activeGroup?.evidenceId && (
                <Link
                  href={buildEvidenceHref(caseId, activeGroup.evidenceId, {
                    demo: demoMode || isDemoId(activeGroup.evidenceId),
                  })}
                  className="shrink-0 rounded border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-sky-700 hover:bg-sky-50"
                >
                  Source Evidence &rarr;
                </Link>
              )}
            </div>

            <div className="max-h-[680px] divide-y divide-slate-100 overflow-y-auto">
              {activeGroup?.messages.map((msg) => {
                const script = classifyMessageScript(msg.content, {
                  isMedia: msg.is_media,
                  declaredLanguage: extractDeclaredLanguage(msg.raw_metadata),
                });
                const meta = SCRIPT_META[script];
                const normalized = extractNormalizedText(msg.raw_metadata);
                const isSelected = selectedMessageId === msg.id;
                const ts = msg.timestamp ?? msg.provenance.timestamp;

                return (
                  <article key={msg.id}>
                    <button
                      type="button"
                      onClick={() => {
                        appliedInitialMessageRef.current = true;
                        setSelectedMessageId(msg.id);
                        setMessageDetail((cur) => (cur && cur.id === msg.id ? cur : null));
                      }}
                      aria-pressed={isSelected}
                      className={`block w-full cursor-pointer p-4 text-left transition-colors focus-visible:outline-2 focus-visible:outline-offset-[-2px] focus-visible:outline-slate-900 ${
                        isSelected ? "bg-sky-50/70" : "hover:bg-slate-50"
                      }`}
                    >
                    <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                      <div className="flex flex-wrap items-center gap-1.5">
                        <span className="font-semibold text-slate-900">
                          {msg.sender || "Unknown sender"}
                        </span>
                        <span className="text-slate-400" aria-hidden="true">
                          &rarr;
                        </span>
                        <span className="text-slate-600">
                          {msg.receiver || "Unspecified recipient"}
                        </span>
                      </div>
                      <span
                        title={meta.description}
                        className={`inline-flex items-center rounded border px-1.5 py-0.5 text-[10px] font-semibold uppercase ${meta.className}`}
                      >
                        {meta.shortLabel}
                      </span>
                    </div>

                    <div className="mt-2 rounded-lg border border-slate-200 bg-white px-3 py-2.5">
                      <p className="text-[10px] font-semibold uppercase tracking-wide text-slate-400">
                        Original Message Text
                      </p>
                      <p
                        dir="auto"
                        className="mt-1 whitespace-pre-wrap break-words text-[15px] leading-relaxed text-slate-900"
                      >
                        {msg.content}
                      </p>
                    </div>

                    {normalized && (
                      <div className="mt-2 rounded-lg border border-dashed border-indigo-200 bg-indigo-50/50 px-3 py-2">
                        <p className="text-[10px] font-semibold uppercase tracking-wide text-indigo-700">
                          {normalized.kind} (Non-Evidence Reference)
                        </p>
                        <p
                          dir="auto"
                          className="mt-0.5 whitespace-pre-wrap break-words text-xs leading-relaxed text-indigo-950"
                        >
                          {normalized.text}
                        </p>
                      </div>
                    )}

                    <div className="mt-2 flex flex-wrap items-center justify-between gap-2 text-[11px] text-slate-500">
                      <span>{ts ? formatTimestamp(ts, caseTz) : "Timestamp unavailable"}</span>
                      <span className="font-mono">
                        {msg.message_id_original ?? msg.id.slice(0, 12)}
                        {msg.provenance.line_start !== null
                          ? ` · L${msg.provenance.line_start}${
                              msg.provenance.line_end !== null &&
                              msg.provenance.line_end !== msg.provenance.line_start
                                ? `–${msg.provenance.line_end}`
                                : ""
                            }`
                          : ""}
                      </span>
                    </div>
                    </button>
                  </article>
                );
              })}
            </div>
          </section>

          {/* Column 3: Message Detail & Source Provenance Panel */}
          <aside
            aria-label="Message details and source evidence"
            className="min-w-0 rounded-xl border border-slate-200 bg-white p-4 lg:col-span-4"
          >
            <div className="flex items-center justify-between border-b border-slate-200 pb-3">
              <h2 className="text-xs font-semibold uppercase tracking-wide text-slate-600">
                Message Detail &amp; Provenance
              </h2>
              {detailLoading && (
                <span className="text-[11px] text-slate-500">Loading detail...</span>
              )}
            </div>

            {!selectedMessage ? (
              <p className="py-8 text-center text-sm text-slate-500">
                Select any message to inspect its verbatim text, script metadata, normalized
                representation, and source evidence hash.
              </p>
            ) : (() => {
              const script = classifyMessageScript(selectedMessage.content, {
                isMedia: selectedMessage.is_media,
                declaredLanguage: extractDeclaredLanguage(selectedMessage.raw_metadata),
              });
              const scriptMeta = SCRIPT_META[script];
              const normalized = extractNormalizedText(selectedMessage.raw_metadata);
              const englishGloss =
                typeof selectedMessage.raw_metadata?.english_gloss === "string"
                  ? selectedMessage.raw_metadata.english_gloss
                  : null;
              const evidence = selectedMessage.provenance.evidence;
              const evRecord = selectedMessage.evidence_file_id
                ? evidenceStatusById.get(selectedMessage.evidence_file_id)
                : undefined;

              return (
                <div className="mt-4 space-y-4">
                  <div className="flex flex-wrap items-center gap-2">
                    <span
                      className={`inline-flex items-center rounded border px-2 py-0.5 text-xs font-medium ${scriptMeta.className}`}
                    >
                      {scriptMeta.label}
                    </span>
                    <span className="rounded border border-slate-200 bg-slate-50 px-2 py-0.5 font-mono text-xs uppercase text-slate-700">
                      {selectedMessage.source}
                    </span>
                    {selectedMessage.is_media && (
                      <span className="rounded border border-amber-200 bg-amber-50 px-2 py-0.5 text-xs font-medium text-amber-900">
                        Media Entry
                      </span>
                    )}
                  </div>

                  {/* Original text */}
                  <div className="rounded-lg border border-slate-200 bg-slate-50 p-3">
                    <p className="text-[11px] font-semibold uppercase tracking-wide text-slate-500">
                      Original Evidence Text (Immutable)
                    </p>
                    <p
                      dir="auto"
                      className="mt-1.5 whitespace-pre-wrap break-words text-[15px] leading-relaxed text-slate-900"
                    >
                      {selectedMessage.content}
                    </p>
                  </div>

                  {/* Normalized representation (visually distinct) */}
                  <div className="rounded-lg border border-dashed border-indigo-200 bg-indigo-50/40 p-3">
                    <p className="text-[11px] font-semibold uppercase tracking-wide text-indigo-800">
                      Normalized Representation / Gloss (Non-Evidence)
                    </p>
                    {normalized ? (
                      <div className="mt-1.5 space-y-2 text-xs text-indigo-950">
                        <div>
                          <p className="font-semibold text-indigo-800">{normalized.kind}:</p>
                          <p dir="auto" className="mt-0.5 whitespace-pre-wrap break-words leading-relaxed">
                            {normalized.text}
                          </p>
                        </div>
                        {englishGloss && normalized.text !== englishGloss && (
                          <div className="border-t border-indigo-200/70 pt-2">
                            <p className="font-semibold text-indigo-800">English Gloss:</p>
                            <p className="mt-0.5 whitespace-pre-wrap break-words leading-relaxed">
                              {englishGloss}
                            </p>
                          </div>
                        )}
                      </div>
                    ) : (
                      <p className="mt-1 text-xs text-indigo-900/70">
                        No normalized text or translation attached to this message. Original text
                        remains unmodified.
                      </p>
                    )}
                  </div>

                  {/* Metadata */}
                  <dl className="grid grid-cols-1 gap-x-3 gap-y-2.5 text-xs sm:grid-cols-2">
                    <div className="min-w-0">
                      <dt className="text-slate-500">Sender</dt>
                      <dd className="mt-0.5 break-words font-medium text-slate-900">
                        {selectedMessage.sender || "Unknown"}
                      </dd>
                    </div>
                    <div className="min-w-0">
                      <dt className="text-slate-500">Recipient</dt>
                      <dd className="mt-0.5 break-words font-medium text-slate-900">
                        {selectedMessage.receiver || "Unspecified"}
                      </dd>
                    </div>
                    <div className="min-w-0">
                      <dt className="text-slate-500">Original Message ID</dt>
                      <dd className="mt-0.5 break-all font-mono text-slate-900">
                        {selectedMessage.message_id_original ?? selectedMessage.id}
                      </dd>
                    </div>
                    <div className="min-w-0">
                      <dt className="text-slate-500">Raw Source Timestamp</dt>
                      <dd className="mt-0.5 break-words font-mono text-slate-900">
                        {selectedMessage.provenance.ts_raw ?? "Unavailable"}
                      </dd>
                    </div>
                    <div className="min-w-0 sm:col-span-2">
                      <dt className="text-slate-500">Normalized Timestamp ({caseTz})</dt>
                      <dd className="mt-0.5 break-words font-medium text-slate-900">
                        {selectedMessage.timestamp
                          ? formatTimestamp(selectedMessage.timestamp, caseTz)
                          : "Unavailable"}
                      </dd>
                    </div>
                  </dl>

                  {/* Source evidence traceability */}
                  <div className="rounded-lg border border-slate-200 bg-white p-3">
                    <div className="flex items-center justify-between gap-2">
                      <p className="text-[11px] font-semibold uppercase tracking-wide text-slate-500">
                        Source Evidence Reference
                      </p>
                      <EvidenceProcessingBadge status={evRecord?.processing_status} />
                    </div>
                    {evidence ? (
                      <div className="mt-2 space-y-2 text-xs">
                        <p className="break-all font-medium text-slate-900">
                          {evidence.original_filename}
                        </p>
                        <p className="text-slate-500">
                          {evidence.source_label ?? evidence.file_type}
                          {selectedMessage.provenance.line_start !== null
                            ? ` · Lines ${selectedMessage.provenance.line_start}–${
                                selectedMessage.provenance.line_end ??
                                selectedMessage.provenance.line_start
                              }`
                            : ""}
                        </p>
                        <div className="flex items-center justify-between gap-2 rounded bg-slate-50 px-2 py-1.5 font-mono text-[11px] text-slate-700">
                          <span className="truncate" title={evidence.sha256_hash}>
                            SHA-256: {shortenHash(evidence.sha256_hash, 10)}
                          </span>
                          <button
                            type="button"
                            onClick={() => void copyText(evidence.evidence_id, evidence.sha256_hash)}
                            className="shrink-0 text-[11px] font-sans font-medium text-sky-700 hover:underline"
                          >
                            {copiedHash === evidence.evidence_id ? "Copied" : "Copy"}
                          </button>
                        </div>
                        <div className="flex flex-wrap gap-2 pt-1">
                          <Link
                            href={buildEvidenceHref(caseId, evidence.evidence_id, {
                              demo: demoMode || isDemoId(evidence.evidence_id),
                            })}
                            className="inline-flex items-center rounded-lg bg-slate-900 px-3 py-1.5 text-xs font-semibold text-white hover:bg-slate-800"
                          >
                            Open Source Evidence &rarr;
                          </Link>
                          <Link
                            href={buildTimelineHref(caseId, {
                              evidenceId: evidence.evidence_id,
                              messageId: selectedMessage.id,
                              demo:
                                demoMode ||
                                isDemoId(evidence.evidence_id) ||
                                isDemoId(selectedMessage.id),
                            })}
                            className="inline-flex items-center rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-100"
                          >
                            View in Timeline
                          </Link>
                        </div>
                      </div>
                    ) : (
                      <p className="mt-2 text-xs text-slate-500">
                        No source evidence file reference attached to this message record.
                      </p>
                    )}
                  </div>

                  {typeof selectedMessage.raw_metadata?.indicator_hint === "string" && (
                    <div className="rounded-lg border border-amber-200 bg-amber-50 p-3 text-xs text-amber-950">
                      <p className="font-semibold">
                        Unverified Automated Indicator Note (Not Investigator-Confirmed)
                      </p>
                      <p className="mt-1">{selectedMessage.raw_metadata.indicator_hint}</p>
                    </div>
                  )}
                </div>
              );
            })()}
          </aside>
        </div>
      )}
    </div>
  );
}
