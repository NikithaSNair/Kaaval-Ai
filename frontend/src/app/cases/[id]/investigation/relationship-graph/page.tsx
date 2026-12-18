
"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { AppShell } from "@/components/AppShell";
import { listEntities } from "@/lib/investigationApi";
import type { EntityLinkRead, EntityRead } from "@/lib/types";

type GraphNode = {
  entity: EntityRead;
  x: number;
  y: number;
};

const WIDTH = 1000;
const HEIGHT = 680;

const TYPE_COLORS: Record<string, string> = {
  person: "#2563eb",
  email: "#0d9488",
  phone: "#7c3aed",
  username: "#d97706",
  url: "#db2777",
  location: "#16a34a",
  default: "#64748b",
};

function getNodeColor(type: string) {
  return TYPE_COLORS[type.toLowerCase()] ?? TYPE_COLORS.default;
}

function RelationshipGraphContent() {
  const params = useParams<{ id: string }>();
  const caseId = params.id;

  const [entities, setEntities] = useState<EntityRead[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  const [search, setSearch] = useState("");
  const [selectedType, setSelectedType] = useState("");
  const [selectedRelation, setSelectedRelation] = useState("");
  const [selectedNode, setSelectedNode] = useState<string | null>(null);
  const [selectedEdge, setSelectedEdge] = useState<EntityLinkRead | null>(null);

  const [zoom, setZoom] = useState(1);
  const [pan, setPan] = useState({ x: 0, y: 0 });
  const [dragStart, setDragStart] = useState<{
    x: number;
    y: number;
    panX: number;
    panY: number;
  } | null>(null);

  const loadEntities = useCallback(async () => {
    setLoading(true);
    setError("");

    try {
      const firstPage = await listEntities(caseId, {
        limit: 200,
        offset: 0,
      });

      let allEntities = [...firstPage.items];
      let currentOffset = firstPage.items.length;

      while (
        currentOffset < firstPage.total &&
        firstPage.items.length > 0
      ) {
        const nextPage = await listEntities(caseId, {
          limit: 200,
          offset: currentOffset,
        });

        if (nextPage.items.length === 0) break;

        allEntities = [...allEntities, ...nextPage.items];
        currentOffset += nextPage.items.length;
      }

      setEntities(allEntities);
    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : "Unable to load graph data."
      );
    } finally {
      setLoading(false);
    }
  }, [caseId]);

  useEffect(() => {
    loadEntities();
  }, [loadEntities]);

  const entityTypes = useMemo(
    () => [...new Set(entities.map((entity) => entity.entity_type))].sort(),
    [entities]
  );

  const allEdges = useMemo(() => {
    const uniqueEdges = new Map<string, EntityLinkRead>();

    entities.forEach((entity) => {
      (entity.provenance?.links ?? []).forEach((link) => {
        uniqueEdges.set(link.id, link);
      });
    });

    return [...uniqueEdges.values()];
  }, [entities]);

  const relationTypes = useMemo(
    () =>
      [...new Set(allEdges.map((edge) => edge.relation_type))].sort(),
    [allEdges]
  );

  const filteredEntities = useMemo(() => {
    const query = search.trim().toLowerCase();

    return entities.filter((entity) => {
      const matchesSearch =
        !query ||
        entity.value.toLowerCase().includes(query) ||
        entity.entity_type.toLowerCase().includes(query);

      const matchesType =
        !selectedType || entity.entity_type === selectedType;

      return matchesSearch && matchesType;
    });
  }, [entities, search, selectedType]);

  const filteredIds = useMemo(
    () => new Set(filteredEntities.map((entity) => entity.id)),
    [filteredEntities]
  );

  const filteredEdges = useMemo(
    () =>
      allEdges.filter(
        (edge) =>
          filteredIds.has(edge.source_entity_id) &&
          filteredIds.has(edge.target_entity_id) &&
          (!selectedRelation ||
            edge.relation_type === selectedRelation)
      ),
    [allEdges, filteredIds, selectedRelation]
  );

  const graphNodes = useMemo<GraphNode[]>(() => {
    const centerX = WIDTH / 2;
    const centerY = HEIGHT / 2;
    const radius = Math.min(250, 100 + filteredEntities.length * 12);

    return filteredEntities.map((entity, index) => {
      const angle =
        (2 * Math.PI * index) /
        Math.max(filteredEntities.length, 1);

      return {
        entity,
        x: centerX + radius * Math.cos(angle),
        y: centerY + radius * Math.sin(angle),
      };
    });
  }, [filteredEntities]);

  const nodeMap = useMemo(
    () =>
      new Map(graphNodes.map((node) => [node.entity.id, node])),
    [graphNodes]
  );

  const connectedIds = useMemo(() => {
    const connected = new Set<string>();

    if (!selectedNode) return connected;

    connected.add(selectedNode);

    filteredEdges.forEach((edge) => {
      if (edge.source_entity_id === selectedNode) {
        connected.add(edge.target_entity_id);
      }

      if (edge.target_entity_id === selectedNode) {
        connected.add(edge.source_entity_id);
      }
    });

    return connected;
  }, [selectedNode, filteredEdges]);

  const handlePanStart = (
    event: React.PointerEvent<SVGSVGElement>
  ) => {
    if (event.button !== 0) return;

    setDragStart({
      x: event.clientX,
      y: event.clientY,
      panX: pan.x,
      panY: pan.y,
    });

    event.currentTarget.setPointerCapture(event.pointerId);
  };

  const handlePanMove = (
    event: React.PointerEvent<SVGSVGElement>
  ) => {
    if (!dragStart) return;

    setPan({
      x: dragStart.panX + event.clientX - dragStart.x,
      y: dragStart.panY + event.clientY - dragStart.y,
    });
  };

  const handlePanEnd = () => {
    setDragStart(null);
  };

  const resetGraph = () => {
    setZoom(1);
    setPan({ x: 0, y: 0 });
    setSelectedNode(null);
    setSelectedEdge(null);
  };

  const chooseNode = (entityId: string) => {
    setSelectedNode(entityId);
    setSelectedEdge(null);
  };

  const selectedEntity = entities.find(
    (entity) => entity.id === selectedNode
  );

  const sourceNode = selectedEdge
    ? entities.find(
        (entity) => entity.id === selectedEdge.source_entity_id
      )
    : null;

  const targetNode = selectedEdge
    ? entities.find(
        (entity) => entity.id === selectedEdge.target_entity_id
      )
    : null;

  return (
    <main className="space-y-5 p-4 sm:p-6">
      <div>
        <Link
          href={`/cases/${caseId}`}
          className="text-sm text-slate-500 hover:text-slate-800"
        >
          ← Back to case
        </Link>

        <h1 className="mt-3 text-2xl font-semibold text-slate-900">
          Relationship Graph
        </h1>

        <p className="mt-1 text-sm text-slate-600">
          Explore entities and relationship records associated with
          this investigation.
        </p>
      </div>

      <section className="grid gap-3 sm:grid-cols-3">
        <div className="rounded-xl border border-slate-200 bg-white p-4">
          <p className="text-xs text-slate-500">Entities</p>
          <p className="mt-1 text-2xl font-semibold text-slate-900">
            {entities.length}
          </p>
        </div>

        <div className="rounded-xl border border-slate-200 bg-white p-4">
          <p className="text-xs text-slate-500">Relationship records</p>
          <p className="mt-1 text-2xl font-semibold text-slate-900">
            {allEdges.length}
          </p>
        </div>

        <div className="rounded-xl border border-slate-200 bg-white p-4">
          <p className="text-xs text-slate-500">Visible entities</p>
          <p className="mt-1 text-2xl font-semibold text-slate-900">
            {filteredEntities.length}
          </p>
        </div>
      </section>

      <section className="grid gap-3 rounded-xl border border-slate-200 bg-white p-4 sm:grid-cols-3">
        <div>
          <label
            htmlFor="graph-search"
            className="mb-1 block text-sm font-medium text-slate-700"
          >
            Search entities
          </label>
          <input
            id="graph-search"
            value={search}
            onChange={(event) => {
              setSearch(event.target.value);
              setSelectedNode(null);
              setSelectedEdge(null);
            }}
            placeholder="Search entity..."
            className="w-full rounded-lg border border-slate-300 px-3 py-2 text-sm"
          />
        </div>

        <div>
          <label
            htmlFor="graph-type"
            className="mb-1 block text-sm font-medium text-slate-700"
          >
            Entity type
          </label>
          <select
            id="graph-type"
            value={selectedType}
            onChange={(event) => {
              setSelectedType(event.target.value);
              setSelectedNode(null);
              setSelectedEdge(null);
            }}
            className="w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm"
          >
            <option value="">All types</option>
            {entityTypes.map((type) => (
              <option key={type} value={type}>
                {type}
              </option>
            ))}
          </select>
        </div>

        <div>
          <label
            htmlFor="graph-relation"
            className="mb-1 block text-sm font-medium text-slate-700"
          >
            Relationship type
          </label>
          <select
            id="graph-relation"
            value={selectedRelation}
            onChange={(event) => {
              setSelectedRelation(event.target.value);
              setSelectedEdge(null);
            }}
            className="w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm"
          >
            <option value="">All relationships</option>
            {relationTypes.map((type) => (
              <option key={type} value={type}>
                {type}
              </option>
            ))}
          </select>
        </div>
      </section>

      <section className="overflow-hidden rounded-xl border border-slate-200 bg-white">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 px-4 py-3">
          <div>
            <h2 className="font-semibold text-slate-900">
              Investigation network
            </h2>
            <p className="mt-1 text-xs text-slate-500">
              Select a node or connection to inspect its details.
            </p>
          </div>

          <div className="flex items-center gap-2">
            <button
              onClick={() => setZoom((value) => Math.min(2.5, value + 0.2))}
              className="rounded-lg border border-slate-300 px-3 py-2 text-sm"
              aria-label="Zoom in"
            >
              +
            </button>

            <button
              onClick={() => setZoom((value) => Math.max(0.5, value - 0.2))}
              className="rounded-lg border border-slate-300 px-3 py-2 text-sm"
              aria-label="Zoom out"
            >
              −
            </button>

            <button
              onClick={resetGraph}
              className="rounded-lg border border-slate-300 px-3 py-2 text-sm"
            >
              Reset
            </button>
          </div>
        </div>

        {loading ? (
          <div className="p-12 text-center text-sm text-slate-500">
            Loading investigation graph...
          </div>
        ) : error ? (
          <div className="p-8 text-center">
            <p className="text-sm text-rose-600">{error}</p>
            <button
              onClick={loadEntities}
              className="mt-3 rounded-lg bg-blue-600 px-4 py-2 text-sm text-white"
            >
              Try again
            </button>
          </div>
        ) : entities.length === 0 ? (
          <div className="p-12 text-center">
            <p className="font-medium text-slate-800">
              No entities available
            </p>
            <p className="mt-2 text-sm text-slate-500">
              Entities will appear here when they are extracted from
              case evidence.
            </p>
          </div>
        ) : (
          <>
            <div className="relative overflow-hidden bg-slate-50">
              <svg
                viewBox={`0 0 ${WIDTH} ${HEIGHT}`}
                className="block h-[480px] w-full touch-none sm:h-[600px]"
                onPointerDown={handlePanStart}
                onPointerMove={handlePanMove}
                onPointerUp={handlePanEnd}
                onPointerCancel={handlePanEnd}
                onLostPointerCapture={handlePanEnd}
                style={{ cursor: dragStart ? "grabbing" : "grab" }}
                role="img"
                aria-label="Interactive entity relationship graph"
              >
                <rect
                  width={WIDTH}
                  height={HEIGHT}
                  fill="#f8fafc"
                />

                <g
                  transform={`translate(${pan.x} ${pan.y}) translate(${WIDTH / 2} ${HEIGHT / 2}) scale(${zoom}) translate(${-WIDTH / 2} ${-HEIGHT / 2})`}
                >
                  {filteredEdges.map((edge) => {
                    const source = nodeMap.get(edge.source_entity_id);
                    const target = nodeMap.get(edge.target_entity_id);

                    if (!source || !target) return null;

                    const isSelected = selectedEdge?.id === edge.id;
                    const isConnected =
                      !selectedNode ||
                      (edge.source_entity_id === selectedNode ||
                        edge.target_entity_id === selectedNode);

                    return (
                      <g key={edge.id}>
                        <line
                          x1={source.x}
                          y1={source.y}
                          x2={target.x}
                          y2={target.y}
                          stroke={isSelected ? "#2563eb" : "#94a3b8"}
                          strokeWidth={isSelected ? 3 : 1.8}
                          opacity={isConnected ? 0.85 : 0.12}
                          onClick={(event) => {
                            event.stopPropagation();
                            setSelectedEdge(edge);
                            setSelectedNode(null);
                          }}
                          style={{ cursor: "pointer" }}
                        />
                        <line
                          x1={source.x}
                          y1={source.y}
                          x2={target.x}
                          y2={target.y}
                          stroke="transparent"
                          strokeWidth={14}
                          onClick={(event) => {
                            event.stopPropagation();
                            setSelectedEdge(edge);
                            setSelectedNode(null);
                          }}
                          style={{ cursor: "pointer" }}
                        />
                      </g>
                    );
                  })}

                  {graphNodes.map((node) => {
                    const isSelected =
                      selectedNode === node.entity.id;

                    const isConnected =
                      !selectedNode ||
                      connectedIds.has(node.entity.id);

                    return (
                      <g
                        key={node.entity.id}
                        transform={`translate(${node.x} ${node.y})`}
                        onClick={(event) => {
                          event.stopPropagation();
                          chooseNode(node.entity.id);
                        }}
                        style={{ cursor: "pointer" }}
                      >
                        <circle
                          r={isSelected ? 23 : 19}
                          fill={getNodeColor(node.entity.entity_type)}
                          stroke={isSelected ? "#0f172a" : "#ffffff"}
                          strokeWidth={isSelected ? 4 : 2.5}
                          opacity={isConnected ? 1 : 0.2}
                        />

                        <text
                          y={36}
                          textAnchor="middle"
                          fontSize={13}
                          fontWeight={isSelected ? 700 : 500}
                          fill="#334155"
                          opacity={isConnected ? 1 : 0.25}
                          style={{ pointerEvents: "none" }}
                        >
                          {node.entity.value.length > 19
                            ? `${node.entity.value.slice(0, 17)}...`
                            : node.entity.value}
                        </text>
                      </g>
                    );
                  })}
                </g>
              </svg>

              <div className="absolute bottom-3 left-3 rounded-lg border border-slate-200 bg-white/95 p-3 shadow-sm">
                <p className="mb-2 text-xs font-semibold text-slate-700">
                  Entity legend
                </p>
                <div className="flex flex-wrap gap-x-3 gap-y-2">
                  {entityTypes.map((type) => (
                    <span
                      key={type}
                      className="flex items-center gap-1.5 text-xs text-slate-600"
                    >
                      <span
                        className="h-2.5 w-2.5 rounded-full"
                        style={{
                          backgroundColor: getNodeColor(type),
                        }}
                      />
                      {type}
                    </span>
                  ))}
                </div>
              </div>
            </div>

            <div className="border-t border-slate-200 px-4 py-3 text-xs text-slate-500">
              Drag the background to pan. Use the zoom controls to
              explore the network. Select a node to highlight its
              directly connected entities.
            </div>

            {filteredEdges.length === 0 && (
              <div className="border-t border-amber-200 bg-amber-50 p-4">
                <p className="text-sm font-medium text-amber-900">
                  No relationship records are available for this view.
                </p>
                <p className="mt-1 text-xs text-amber-800">
                  The graph does not generate connections from
                  co-occurrence or proximity. It displays only
                  relationships returned by the backend.
                </p>
              </div>
            )}
          </>
        )}
      </section>

      {selectedEntity && (
        <section className="rounded-xl border border-blue-200 bg-white p-5">
          <div className="flex flex-wrap items-start justify-between gap-3">
            <div>
              <p className="text-xs font-medium uppercase tracking-wide text-slate-500">
                Selected entity
              </p>
              <h2 className="mt-1 break-all font-semibold text-slate-900">
                {selectedEntity.value}
              </h2>
              <p className="mt-1 text-xs capitalize text-slate-500">
                {selectedEntity.entity_type}
              </p>
            </div>

            <Link
              href={`/cases/${caseId}/investigation/entities/${selectedEntity.id}`}
              className="text-sm font-medium text-blue-600 hover:underline"
            >
              Open profile →
            </Link>
          </div>

          <p className="mt-3 text-sm text-slate-600">
            {connectedIds.size - 1} directly connected{" "}
            {connectedIds.size - 1 === 1 ? "entity" : "entities"} in
            the current graph view.
          </p>
        </section>
      )}

      {selectedEdge && (
        <section className="rounded-xl border border-blue-200 bg-white p-5">
          <div className="flex items-start justify-between gap-3">
            <div>
              <p className="text-xs font-medium uppercase tracking-wide text-slate-500">
                Selected relationship
              </p>
              <h2 className="mt-1 font-semibold text-slate-900">
                {selectedEdge.relation_type}
              </h2>
            </div>

            <button
              onClick={() => setSelectedEdge(null)}
              className="text-sm text-slate-500 hover:text-slate-900"
            >
              Close
            </button>
          </div>

          <div className="mt-4 grid gap-4 sm:grid-cols-2">
            <div>
              <p className="text-xs text-slate-500">Source entity</p>
              <p className="mt-1 break-all text-sm text-slate-800">
                {sourceNode?.value ?? selectedEdge.source_entity_id}
              </p>
            </div>

            <div>
              <p className="text-xs text-slate-500">Target entity</p>
              <p className="mt-1 break-all text-sm text-slate-800">
                {targetNode?.value ?? selectedEdge.target_entity_id}
              </p>
            </div>

            <div>
              <p className="text-xs text-slate-500">Confidence</p>
              <p className="mt-1 text-sm text-slate-800">
                {selectedEdge.confidence !== null
                  ? selectedEdge.confidence.toFixed(2)
                  : "Not available"}
              </p>
            </div>

            <div>
              <p className="text-xs text-slate-500">Relationship ID</p>
              <p className="mt-1 break-all text-sm text-slate-800">
                {selectedEdge.id}
              </p>
            </div>
          </div>

          <div className="mt-4 border-t border-slate-100 pt-3">
            <p className="text-xs text-slate-500">
              Supporting evidence
            </p>
            <p className="mt-1 text-sm text-slate-700">
              {selectedEdge.evidence || "No evidence description provided."}
            </p>
          </div>
        </section>
      )}
    </main>
  );
}

export default function RelationshipGraphPage() {
  return (
    <AppShell>
      <RelationshipGraphContent />
    </AppShell>
  );
}
