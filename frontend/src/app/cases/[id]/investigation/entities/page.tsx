
"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { AppShell } from "@/components/AppShell";
import { listEntities } from "@/lib/investigationApi";
import type { EntityRead } from "@/lib/types";

const PAGE_SIZE = 50;

const ENTITY_TYPES = [
  "person",
  "email",
  "phone",
  "username",
  "url",
];

function EntitiesContent() {
  const params = useParams<{ id: string }>();
  const caseId = params.id;

  const [entities, setEntities] = useState<EntityRead[]>([]);
  const [search, setSearch] = useState("");
  const [entityType, setEntityType] = useState("");
  const [offset, setOffset] = useState(0);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [retryCount, setRetryCount] = useState(0);

  useEffect(() => {
    let cancelled = false;

    async function loadEntities() {
      setLoading(true);
      setError("");

      try {
        const response = await listEntities(caseId, {
          q: search.trim() || undefined,
          entity_type: entityType || undefined,
          limit: PAGE_SIZE,
          offset,
        });

        if (!cancelled) {
          setEntities(response.items);
          setTotal(response.total);
        }
      } catch (err) {
        if (!cancelled) {
          setError(
            err instanceof Error
              ? err.message
              : "Unable to load entities."
          );
        }
      } finally {
        if (!cancelled) {
          setLoading(false);
        }
      }
    }

    if (caseId) {
      loadEntities();
    }

    return () => {
      cancelled = true;
    };
  }, [caseId, search, entityType, offset, retryCount]);

  function changeSearch(value: string) {
    setSearch(value);
    setOffset(0);
  }

  function changeType(value: string) {
    setEntityType(value);
    setOffset(0);
  }

  const hasPrevious = offset > 0;
  const hasNext = offset + PAGE_SIZE < total;

  return (
    <main className="space-y-6 p-4 sm:p-6">
      <div>
        <Link
          href={`/cases/${caseId}`}
          className="text-sm text-slate-500 hover:text-slate-800"
        >
          ← Back to case
        </Link>

        <h1 className="mt-3 text-2xl font-semibold text-slate-900">
          Entity Extraction
        </h1>

        <p className="mt-1 text-sm text-slate-600">
          View and search entities extracted from the case evidence.
        </p>
      </div>

      <section className="grid gap-3 rounded-xl border border-slate-200 bg-white p-4 sm:grid-cols-2">
        <div>
          <label
            htmlFor="entity-search"
            className="mb-1 block text-sm font-medium text-slate-700"
          >
            Search entities
          </label>
          <input
            id="entity-search"
            type="search"
            value={search}
            onChange={(event) => changeSearch(event.target.value)}
            placeholder="Search by entity value..."
            className="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm outline-none focus:border-blue-500 focus:ring-2 focus:ring-blue-100"
          />
        </div>

        <div>
          <label
            htmlFor="entity-type"
            className="mb-1 block text-sm font-medium text-slate-700"
          >
            Entity type
          </label>
          <select
            id="entity-type"
            value={entityType}
            onChange={(event) => changeType(event.target.value)}
            className="w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm outline-none focus:border-blue-500 focus:ring-2 focus:ring-blue-100"
          >
            <option value="">All types</option>
            {ENTITY_TYPES.map((type) => (
              <option key={type} value={type}>
                {type.charAt(0).toUpperCase() + type.slice(1)}
              </option>
            ))}
          </select>
        </div>
      </section>

      <section className="rounded-xl border border-slate-200 bg-white">
        <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 px-4 py-3">
          <h2 className="font-medium text-slate-900">
            Extracted entities
          </h2>
          <span className="text-sm text-slate-500">
            {total} {total === 1 ? "entity" : "entities"} found
          </span>
        </div>

        {loading ? (
          <div className="p-8 text-center text-sm text-slate-500">
            Loading entities...
          </div>
        ) : error ? (
          <div className="p-6 text-center">
            <p className="text-sm text-rose-600">{error}</p>
            <button
              onClick={() => setRetryCount((current) => current + 1)}
              className="mt-3 text-sm font-medium text-blue-600 hover:underline"
            >
              Try again
            </button>
          </div>
        ) : entities.length === 0 ? (
          <div className="p-8 text-center">
            <p className="font-medium text-slate-700">
              No entities found
            </p>
            <p className="mt-1 text-sm text-slate-500">
              Try changing your search or entity type filter.
            </p>
          </div>
        ) : (
          <>
            <div className="divide-y divide-slate-100">
              {entities.map((entity) => (
                <Link
                  key={entity.id}
                  href={`/cases/${caseId}/investigation/entities/${entity.id}`}
                  className="block px-4 py-4 transition hover:bg-slate-50"
                >
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div className="min-w-0">
                      <p className="break-all font-medium text-slate-900">
                        {entity.value}
                      </p>

                      <span className="mt-2 inline-block rounded-full bg-slate-100 px-2.5 py-1 text-xs font-medium capitalize text-slate-700">
                        {entity.entity_type}
                      </span>
                    </div>

                    <span className="shrink-0 text-sm text-blue-600">
                      View profile →
                    </span>
                  </div>

                  <div className="mt-3 flex flex-wrap gap-x-5 gap-y-1 text-xs text-slate-500">
                    <span>
                      Confidence:{" "}
                      {entity.confidence !== null
                        ? entity.confidence.toFixed(2)
                        : "Not available"}
                    </span>

                    <span>
                      Source messages:{" "}
                      {entity.provenance?.source_messages_total ?? 0}
                    </span>

                    <span>
                      Evidence files:{" "}
                      {entity.provenance?.evidence_files?.length ?? 0}
                    </span>
                  </div>
                </Link>
              ))}
            </div>

            <div className="flex items-center justify-between border-t border-slate-200 px-4 py-3">
              <button
                disabled={!hasPrevious}
                onClick={() =>
                  setOffset((current) =>
                    Math.max(0, current - PAGE_SIZE)
                  )
                }
                className="rounded-lg border border-slate-300 px-3 py-2 text-sm disabled:cursor-not-allowed disabled:opacity-40"
              >
                Previous
              </button>

              <span className="text-xs text-slate-500">
                Showing {offset + 1}–
                {Math.min(offset + entities.length, total)} of {total}
              </span>

              <button
                disabled={!hasNext}
                onClick={() => setOffset((current) => current + PAGE_SIZE)}
                className="rounded-lg border border-slate-300 px-3 py-2 text-sm disabled:cursor-not-allowed disabled:opacity-40"
              >
                Next
              </button>
            </div>
          </>
        )}
      </section>
    </main>
  );
}

export default function EntitiesPage() {
  return (
    <AppShell>
      <EntitiesContent />
    </AppShell>
  );
}
