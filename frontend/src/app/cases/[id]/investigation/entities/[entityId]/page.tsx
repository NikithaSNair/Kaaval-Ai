
"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { AppShell } from "@/components/AppShell";
import { getEntityDetail } from "@/lib/investigationApi";
import type { EntityRead } from "@/lib/types";

function formatDate(value: string | null | undefined) {
  if (!value) return "Not available";

  const date = new Date(value);

  if (Number.isNaN(date.getTime())) return value;

  return date.toLocaleString();
}

function EntityProfileContent() {
  const params = useParams<{ id: string; entityId: string }>();
  const { id: caseId, entityId } = params;

  const [entity, setEntity] = useState<EntityRead | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [retryCount, setRetryCount] = useState(0);

  const loadEntity = useCallback(async () => {
    setLoading(true);
    setError("");

    try {
      const response = await getEntityDetail(caseId, entityId);
      setEntity(response);
    } catch (err) {
      setEntity(null);
      setError(
        err instanceof Error
          ? err.message
          : "Unable to load entity details."
      );
    } finally {
      setLoading(false);
    }
  }, [caseId, entityId]);

  useEffect(() => {
    loadEntity();
  }, [loadEntity, retryCount]);

  const provenance = entity?.provenance;
  const sourceMessages = provenance?.source_messages ?? [];
  const evidenceFiles = provenance?.evidence_files ?? [];
  const relationships = provenance?.links ?? [];

  return (
    <main className="space-y-6 p-4 sm:p-6">
      <div>
        <Link
          href={`/cases/${caseId}/investigation/entities`}
          className="text-sm text-slate-500 hover:text-slate-800"
        >
          ← Back to entities
        </Link>

        <h1 className="mt-3 text-2xl font-semibold text-slate-900">
          Entity Profile
        </h1>

        <p className="mt-1 text-sm text-slate-600">
          View extracted entity details and their available evidence provenance.
        </p>
      </div>

      {loading ? (
        <div className="rounded-xl border border-slate-200 bg-white p-8 text-center text-sm text-slate-500">
          Loading entity profile...
        </div>
      ) : error ? (
        <div className="rounded-xl border border-rose-200 bg-white p-6">
          <p className="font-medium text-rose-700">
            Unable to load entity profile
          </p>
          <p className="mt-2 text-sm text-slate-600">{error}</p>
          <button
            onClick={() => setRetryCount((count) => count + 1)}
            className="mt-4 rounded-lg bg-blue-600 px-4 py-2 text-sm font-medium text-white hover:bg-blue-700"
          >
            Try again
          </button>
        </div>
      ) : entity ? (
        <>
          <section className="rounded-xl border border-slate-200 bg-white p-5">
            <div className="flex flex-wrap items-start justify-between gap-4">
              <div className="min-w-0">
                <p className="text-xs font-medium uppercase tracking-wide text-slate-500">
                  Entity value
                </p>
                <h2 className="mt-2 break-all text-xl font-semibold text-slate-900">
                  {entity.value}
                </h2>
                <span className="mt-3 inline-block rounded-full bg-slate-100 px-3 py-1 text-xs font-medium capitalize text-slate-700">
                  {entity.entity_type}
                </span>
              </div>

              <div className="rounded-lg bg-slate-50 px-4 py-3">
                <p className="text-xs text-slate-500">
                  Extraction confidence
                </p>
                <p className="mt-1 text-lg font-semibold text-slate-900">
                  {entity.confidence !== null
                    ? entity.confidence.toFixed(2)
                    : "Not available"}
                </p>
              </div>
            </div>

            <div className="mt-5 grid gap-4 border-t border-slate-100 pt-4 sm:grid-cols-2">
              <div>
                <p className="text-xs text-slate-500">Normalized value</p>
                <p className="mt-1 break-all text-sm text-slate-800">
                  {entity.normalized_value || "Not available"}
                </p>
              </div>

              <div>
                <p className="text-xs text-slate-500">First seen</p>
                <p className="mt-1 text-sm text-slate-800">
                  {formatDate(
                    entity.first_seen_at ?? provenance?.first_seen_at
                  )}
                </p>
              </div>

              <div>
                <p className="text-xs text-slate-500">Entity ID</p>
                <p className="mt-1 break-all text-sm text-slate-800">
                  {entity.id}
                </p>
              </div>

              <div>
                <p className="text-xs text-slate-500">Source message count</p>
                <p className="mt-1 text-sm text-slate-800">
                  {provenance?.source_messages_total ?? 0}
                </p>
              </div>
            </div>
          </section>

          <section className="rounded-xl border border-slate-200 bg-white">
            <div className="border-b border-slate-200 px-5 py-4">
              <h2 className="font-semibold text-slate-900">
                Source messages
              </h2>
              <p className="mt-1 text-xs text-slate-500">
                Available message references associated with this entity.
              </p>
            </div>

            {sourceMessages.length === 0 ? (
              <p className="p-6 text-sm text-slate-500">
                No source message references are available.
              </p>
            ) : (
              <div className="divide-y divide-slate-100">
                {sourceMessages.map((message) => (
                  <div key={message.message_id} className="p-5">
                    <p className="break-all text-sm font-medium text-slate-900">
                      Message ID: {message.message_id}
                    </p>

                    <div className="mt-3 grid gap-3 sm:grid-cols-2">
                      <div>
                        <p className="text-xs text-slate-500">Sender</p>
                        <p className="mt-1 text-sm text-slate-800">
                          {message.sender || "Not available"}
                        </p>
                      </div>

                      <div>
                        <p className="text-xs text-slate-500">Source</p>
                        <p className="mt-1 text-sm text-slate-800">
                          {message.source || "Not available"}
                        </p>
                      </div>

                      <div>
                        <p className="text-xs text-slate-500">Timestamp</p>
                        <p className="mt-1 text-sm text-slate-800">
                          {formatDate(message.timestamp)}
                        </p>
                      </div>

                      <div>
                        <p className="text-xs text-slate-500">Evidence file</p>
                        <p className="mt-1 break-all text-sm text-slate-800">
                          {message.evidence_filename || "Not available"}
                        </p>
                      </div>
                    </div>
                  </div>
                ))}
              </div>
            )}

            {provenance?.source_messages_truncated && (
              <p className="border-t border-amber-100 bg-amber-50 px-5 py-3 text-xs text-amber-800">
                Only some source message references are displayed. The
                complete source message count is{" "}
                {provenance.source_messages_total}.
              </p>
            )}
          </section>

          <section className="rounded-xl border border-slate-200 bg-white">
            <div className="border-b border-slate-200 px-5 py-4">
              <h2 className="font-semibold text-slate-900">
                Associated evidence files
              </h2>
            </div>

            {evidenceFiles.length === 0 ? (
              <p className="p-6 text-sm text-slate-500">
                No associated evidence files are available.
              </p>
            ) : (
              <div className="divide-y divide-slate-100">
                {evidenceFiles.map((file) => (
                  <div key={file.evidence_id} className="p-5">
                    <p className="break-all text-sm font-medium text-slate-900">
                      {file.original_filename}
                    </p>

                    <div className="mt-2 grid gap-2 sm:grid-cols-2">
                      <p className="text-xs text-slate-500">
                        File type: {file.file_type || "Not available"}
                      </p>
                      <p className="text-xs text-slate-500">
                        Source: {file.source_label || "Not available"}
                      </p>
                      <p className="text-xs text-slate-500">
                        Uploaded: {formatDate(file.uploaded_at)}
                      </p>
                      <p className="break-all text-xs text-slate-500">
                        SHA-256: {file.sha256_hash || "Not available"}
                      </p>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </section>

          <section className="rounded-xl border border-slate-200 bg-white">
            <div className="border-b border-slate-200 px-5 py-4">
              <h2 className="font-semibold text-slate-900">
                Relationship records
              </h2>
              <p className="mt-1 text-xs text-slate-500">
                Relationships returned by the backend. These are not
                automatically treated as investigator-confirmed findings.
              </p>
            </div>

            {relationships.length === 0 ? (
              <p className="p-6 text-sm text-slate-500">
                No relationship records are available for this entity.
              </p>
            ) : (
              <div className="divide-y divide-slate-100">
                {relationships.map((relationship) => {
                  const isSource =
                    relationship.source_entity_id === entity.id;

                  const relatedEntityId = isSource
                    ? relationship.target_entity_id
                    : relationship.source_entity_id;

                  return (
                    <div key={relationship.id} className="p-5">
                      <div className="flex flex-wrap items-center justify-between gap-3">
                        <p className="text-sm font-medium text-slate-900">
                          {isSource ? "→ " : "← "}
                          {relationship.relation_type}
                        </p>

                        <Link
                          href={`/cases/${caseId}/investigation/entities/${relatedEntityId}`}
                          className="text-sm text-blue-600 hover:underline"
                        >
                          View related entity →
                        </Link>
                      </div>

                      <p className="mt-2 break-all text-xs text-slate-500">
                        Related entity ID: {relatedEntityId}
                      </p>

                      <p className="mt-2 text-xs text-slate-500">
                        Confidence:{" "}
                        {relationship.confidence !== null
                          ? relationship.confidence.toFixed(2)
                          : "Not available"}
                      </p>

                      <p className="mt-2 text-sm text-slate-600">
                        Evidence: {relationship.evidence || "Not provided"}
                      </p>
                    </div>
                  );
                })}
              </div>
            )}
          </section>
        </>
      ) : null}
    </main>
  );
}

export default function EntityProfilePage() {
  return (
    <AppShell>
      <EntityProfileContent />
    </AppShell>
  );
}
