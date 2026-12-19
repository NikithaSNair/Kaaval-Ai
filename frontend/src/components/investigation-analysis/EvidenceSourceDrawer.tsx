"use client";

import Link from "next/link";
import { useEffect } from "react";
import { formatTimestamp, StaleEvidenceBadge } from "@/components/Badges";
import type {
  EvidenceSnapshotEntry,
  FindingSourceMessageRef,
  ProvenanceEvidence,
} from "@/lib/types";
import type { ScriptTaggedText } from "@/lib/investigation-analysis/localTypes";
import { MultilingualText } from "./MultilingualText";

interface EvidenceSourceDrawerProps {
  open: boolean;
  onClose: () => void;
  title: string;
  caseId: string;
  timeZone?: string;
  isDemo?: boolean;
  evidenceStale?: boolean;
  evidenceStaleAt?: string | null;
  liveMessages?: FindingSourceMessageRef[];
  liveEvidenceFiles?: ProvenanceEvidence[];
  snapshots?: EvidenceSnapshotEntry[];
  demoMessages?: ScriptTaggedText[];
  demoEvidenceFiles?: {
    evidenceId: string;
    filename: string;
    sourceLabel: string;
    fileType: string;
  }[];
}

export function EvidenceSourceDrawer({
  open,
  onClose,
  title,
  caseId,
  timeZone,
  isDemo = false,
  evidenceStale = false,
  evidenceStaleAt,
  liveMessages = [],
  liveEvidenceFiles = [],
  snapshots = [],
  demoMessages = [],
  demoEvidenceFiles = [],
}: EvidenceSourceDrawerProps) {
  useEffect(() => {
    if (!open) return;
    function onKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") onClose();
    }
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [open, onClose]);

  if (!open) return null;

  const hasMessages = isDemo ? demoMessages.length > 0 : liveMessages.length > 0;
  const hasEvidence = isDemo ? demoEvidenceFiles.length > 0 : liveEvidenceFiles.length > 0;

  return (
    <div
      className="fixed inset-0 z-50 flex justify-end bg-slate-900/40"
      role="dialog"
      aria-modal="true"
      aria-label={`Supporting evidence for ${title}`}
      onClick={onClose}
    >
      <div
        className="flex h-full w-full max-w-2xl flex-col bg-white shadow-xl"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-start justify-between gap-4 border-b border-slate-200 px-5 py-4">
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="text-base font-semibold text-slate-900">
                Supporting Messages &amp; Source Evidence
              </h2>
              {isDemo && (
                <span className="rounded-full border border-amber-300 bg-amber-100 px-2 py-0.5 text-[11px] font-semibold text-amber-950">
                  Demo Fixture
                </span>
              )}
              {evidenceStale && <StaleEvidenceBadge staleAt={evidenceStaleAt} />}
            </div>
            <p className="mt-0.5 text-xs text-slate-600">{title}</p>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="rounded-md border border-slate-300 bg-white px-2.5 py-1 text-xs font-medium text-slate-700 hover:bg-slate-100"
          >
            Close
          </button>
        </div>

        <div className="flex-1 space-y-6 overflow-y-auto px-5 py-5">
          {evidenceStale && (
            <div className="rounded-lg border border-amber-300 bg-amber-50 p-3 text-xs leading-relaxed text-amber-950">
              Supporting evidence was re-extracted after review. Frozen snapshot
              records (if captured by the backend) are shown separately below.
            </div>
          )}

          {/* Evidence Files */}
          <section className="space-y-2.5">
            <h3 className="text-xs font-semibold uppercase tracking-wide text-slate-500">
              Original Evidence References
            </h3>
            {!hasEvidence ? (
              <p className="rounded-lg border border-slate-200 bg-slate-50 p-3 text-xs text-slate-600">
                No source evidence file reference is attached to this record.
              </p>
            ) : isDemo ? (
              <div className="space-y-2">
                {demoEvidenceFiles.map((ev) => (
                  <div
                    key={ev.evidenceId}
                    className="rounded-lg border border-amber-200 bg-amber-50/60 p-3 text-xs"
                  >
                    <p className="font-semibold text-slate-900">{ev.filename}</p>
                    <p className="mt-1 font-mono text-[11px] text-slate-700">
                      Ref: {ev.evidenceId} &middot; Type: {ev.fileType}
                    </p>
                    <p className="mt-0.5 text-slate-600">Source: {ev.sourceLabel}</p>
                  </div>
                ))}
              </div>
            ) : (
              <div className="space-y-2">
                {liveEvidenceFiles.map((ev) => (
                  <div
                    key={ev.evidence_id}
                    className="rounded-lg border border-slate-200 bg-slate-50 p-3 text-xs"
                  >
                    <div className="flex flex-wrap items-start justify-between gap-2">
                      <div>
                        <p className="font-semibold text-slate-900">
                          {ev.original_filename}
                        </p>
                        <p className="mt-0.5 font-mono text-[11px] text-slate-600">
                          Evidence ID: {ev.evidence_id}
                        </p>
                      </div>
                      <Link
                        href={`/cases/${encodeURIComponent(caseId)}`}
                        className="rounded border border-slate-300 bg-white px-2 py-1 text-[11px] font-medium text-slate-700 hover:bg-slate-100"
                      >
                        Open Case Evidence
                      </Link>
                    </div>
                    <p className="mt-1 text-slate-600">
                      Type: <span className="font-mono">{ev.file_type}</span>
                      {ev.source_label ? ` · Source: ${ev.source_label}` : ""}
                      {ev.uploaded_at
                        ? ` · Uploaded: ${formatTimestamp(ev.uploaded_at, timeZone)}`
                        : ""}
                    </p>
                    <p className="mt-1 break-all font-mono text-[11px] text-slate-500">
                      SHA-256: {ev.sha256_hash}
                    </p>
                  </div>
                ))}
              </div>
            )}
          </section>

          {/* Supporting Messages */}
          <section className="space-y-2.5">
            <h3 className="text-xs font-semibold uppercase tracking-wide text-slate-500">
              Supporting Messages (Exact Original Text)
            </h3>
            {!hasMessages ? (
              <p className="rounded-lg border border-slate-200 bg-slate-50 p-3 text-xs text-slate-600">
                No supporting messages are linked to this item.
              </p>
            ) : isDemo ? (
              <div className="space-y-3">
                {demoMessages.map((msg) => (
                  <article
                    key={msg.id}
                    className="rounded-lg border border-amber-200 bg-white p-3.5"
                  >
                    <div className="mb-2 flex flex-wrap items-center justify-between gap-2 text-xs text-slate-500">
                      <span className="font-semibold text-slate-800">{msg.sender}</span>
                      <span>
                        {msg.timestamp ? formatTimestamp(msg.timestamp, timeZone) : "Time unavailable"}
                      </span>
                    </div>
                    <MultilingualText text={msg.content} languageHint={msg.languageLabel} />
                    <p className="mt-2 border-t border-slate-100 pt-2 font-mono text-[11px] text-slate-500">
                      Msg Ref: {msg.id} &middot; Evidence Ref: {msg.evidenceRef}
                    </p>
                  </article>
                ))}
              </div>
            ) : (
              <div className="space-y-3">
                {liveMessages.map((msg) => (
                  <article
                    key={`${msg.message_id}-${msg.from_snapshot ? "snap" : "live"}`}
                    className="rounded-lg border border-slate-200 bg-white p-3.5"
                  >
                    <div className="mb-2 flex flex-wrap items-center justify-between gap-2 text-xs text-slate-500">
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="font-semibold text-slate-800">
                          {msg.sender || "Unknown sender"}
                        </span>
                        <span className="rounded border border-slate-200 bg-slate-50 px-1.5 py-0.5 text-[10px] font-medium uppercase text-slate-600">
                          {msg.role}
                        </span>
                        {msg.from_snapshot && (
                          <span className="rounded border border-amber-300 bg-amber-50 px-1.5 py-0.5 text-[10px] font-semibold text-amber-900">
                            Snapshot
                          </span>
                        )}
                      </div>
                      <span>
                        {msg.timestamp ? formatTimestamp(msg.timestamp, timeZone) : "Time unavailable"}
                      </span>
                    </div>
                    <MultilingualText text={msg.content} />
                    <div className="mt-2 border-t border-slate-100 pt-2 font-mono text-[11px] text-slate-500">
                      <p className="break-all">
                        Msg ID: {msg.message_id} &middot; Source: {msg.source}
                      </p>
                      <p className="mt-0.5 break-all">
                        Evidence: {msg.evidence_filename || msg.evidence_file_id || "Unavailable"}
                      </p>
                    </div>
                  </article>
                ))}
              </div>
            )}
          </section>

          {/* Immutable Snapshots if present */}
          {!isDemo && snapshots.length > 0 && (
            <section className="space-y-2.5">
              <h3 className="text-xs font-semibold uppercase tracking-wide text-slate-500">
                Preserved Evidence Snapshots ({snapshots.length})
              </h3>
              <div className="space-y-2">
                {snapshots.map((snap, idx) => (
                  <div
                    key={`${snap.evidence_file_id}-${idx}`}
                    className="rounded-lg border border-amber-200 bg-amber-50/50 p-3 text-xs"
                  >
                    <p className="font-mono text-[11px] font-semibold text-slate-800">
                      Snapshot Evidence ID: {snap.evidence_file_id}
                    </p>
                    <p className="mt-0.5 text-slate-600">
                      Captured:{" "}
                      {snap.captured_at
                        ? formatTimestamp(snap.captured_at, timeZone)
                        : "Timestamp unavailable"}
                      {snap.reason ? ` · Reason: ${snap.reason}` : ""}
                    </p>
                    <p className="mt-0.5 text-slate-600">
                      Frozen messages linked: {snap.message_ids.length}
                    </p>
                  </div>
                ))}
              </div>
            </section>
          )}
        </div>
      </div>
    </div>
  );
}