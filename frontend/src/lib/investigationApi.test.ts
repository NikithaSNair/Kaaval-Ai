import assert from "node:assert/strict";
import test from "node:test";
import { ApiError } from "./api";
import {
  buildEntitiesQuery,
  buildFindingsQuery,
  buildMessagesQuery,
  buildTimelineQuery,
  classifyApiError,
  getEntityDetail,
  getFindingDetail,
  getMessageDetail,
  listEntities,
  listFindings,
  listMessages,
  listTimelineEvents,
  submitFindingReview,
} from "./investigationApi";

test("query builders omit blank filters and clamp bounded pagination", () => {
  assert.equal(buildFindingsQuery(), "");

  const fq = buildFindingsQuery({
    indicator_type: "secrecy_request",
    priority: "HIGH",
    review_status: "needs_review",
    evidence_id: " 11111111-2222-3333-4444-555555555555 ",
    evidence_stale: false,
    limit: 500,
    offset: -10,
  });
  const fParams = new URLSearchParams(fq);
  assert.equal(fParams.get("indicator_type"), "secrecy_request");
  assert.equal(fParams.get("priority"), "HIGH");
  assert.equal(fParams.get("review_status"), "needs_review");
  assert.equal(fParams.get("evidence_id"), "11111111-2222-3333-4444-555555555555");
  assert.equal(fParams.get("evidence_stale"), "false");
  assert.equal(fParams.get("limit"), "200");
  assert.equal(fParams.get("offset"), "0");

  const tq = buildTimelineQuery({
    event_type: "  ",
    date_from: "2026-05-01T00:00:00Z",
    limit: 0,
    offset: 25,
  });
  const tParams = new URLSearchParams(tq);
  assert.equal(tParams.has("event_type"), false);
  assert.equal(tParams.get("date_from"), "2026-05-01T00:00:00Z");
  assert.equal(tParams.get("limit"), "1");
  assert.equal(tParams.get("offset"), "25");

  const mq = buildMessagesQuery({ q: "  telegram  ", sender: "ContactA" });
  const mParams = new URLSearchParams(mq);
  assert.equal(mParams.get("q"), "telegram");
  assert.equal(mParams.get("sender"), "ContactA");

  const eq = buildEntitiesQuery({ entity_type: "phone", q: "+91" });
  const eParams = new URLSearchParams(eq);
  assert.equal(eParams.get("entity_type"), "phone");
  assert.equal(eParams.get("q"), "+91");
});

test("investigation API attaches bearer token and handles 401/403/404/409/422", async () => {
  const storage = new Map<string, string>([["kaaval_access_token", "test-jwt-token"]]);
  const prevWindow = (globalThis as { window?: unknown }).window;
  const prevFetch = globalThis.fetch;

  let navigatedTo: string | null = null;
  (globalThis as { window: unknown }).window = {
    localStorage: {
      getItem: (key: string) => storage.get(key) ?? null,
      setItem: (key: string, val: string) => {
        storage.set(key, val);
      },
      removeItem: (key: string) => {
        storage.delete(key);
      },
    },
    location: {
      pathname: "/cases/case-1",
      assign: (url: string) => {
        navigatedTo = url;
      },
    },
  };

  try {
    const calls: Array<{ url: string; method: string; auth: string | null; body?: string }> = [];

    globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
      const headers = new Headers(init?.headers);
      calls.push({
        url: String(input),
        method: init?.method ?? "GET",
        auth: headers.get("Authorization"),
        body: typeof init?.body === "string" ? init.body : undefined,
      });
      return new Response(JSON.stringify({ ok: true }), {
        status: 200,
        headers: { "Content-Type": "application/json" },
      });
    }) as typeof fetch;

    await listFindings("case/1", { priority: "MEDIUM" });
    await getFindingDetail("case-1", "find-1");
    await submitFindingReview("case-1", "find-1", {
      status: "rejected",
      notes: "Benign school chat",
      expected_status: "pending",
    });
    await listTimelineEvents("case-1", { event_type: "indicator:secrecy_request" });
    await listMessages("case-1", { q: "secret" });
    await getMessageDetail("case-1", "msg-1");
    await listEntities("case-1", { entity_type: "email" });
    await getEntityDetail("case-1", "ent-1");

    assert.equal(calls.length, 8);
    assert.ok(calls[0].url.endsWith("/api/v1/cases/case%2F1/findings?priority=MEDIUM"));
    assert.equal(calls[0].auth, "Bearer test-jwt-token");
    assert.equal(calls[2].method, "POST");
    assert.equal(
      calls[2].body,
      JSON.stringify({
        status: "rejected",
        notes: "Benign school chat",
        expected_status: "pending",
      })
    );

    const statusExpectations: Array<{
      status: number;
      detail: unknown;
      expectedKind: ReturnType<typeof classifyApiError>["kind"];
      expectedSubstring: string;
    }> = [
      {
        status: 403,
        detail: "Investigator or admin membership required",
        expectedKind: "forbidden",
        expectedSubstring: "Investigator or admin membership required",
      },
      {
        status: 404,
        detail: "Finding not found",
        expectedKind: "not_found",
        expectedSubstring: "Finding not found",
      },
      {
        status: 409,
        detail: "Concurrent review detected; refresh and retry",
        expectedKind: "conflict",
        expectedSubstring: "Concurrent review detected",
      },
      {
        status: 422,
        detail: [{ msg: "Review notes are required when rejecting a finding" }],
        expectedKind: "validation",
        expectedSubstring: "Review notes are required",
      },
    ];

    for (const item of statusExpectations) {
      globalThis.fetch = (async () =>
        new Response(JSON.stringify({ detail: item.detail }), {
          status: item.status,
          headers: { "Content-Type": "application/json" },
        })) as typeof fetch;

      await assert.rejects(
        () => getFindingDetail("case-1", "find-1"),
        (err: unknown) => {
          assert.ok(err instanceof ApiError);
          const classified = classifyApiError(err);
          assert.equal(classified.kind, item.expectedKind);
          assert.equal(classified.status, item.status);
          assert.ok(classified.message.includes(item.expectedSubstring));
          return true;
        }
      );
    }

    // 401 clears stored token and triggers /login redirect
    globalThis.fetch = (async () =>
      new Response(JSON.stringify({ detail: "Not authenticated" }), {
        status: 401,
        headers: { "Content-Type": "application/json" },
      })) as typeof fetch;

    await assert.rejects(
      () => listFindings("case-1"),
      (err: unknown) => {
        const classified = classifyApiError(err);
        assert.equal(classified.kind, "unauthorized");
        assert.equal(classified.status, 401);
        return true;
      }
    );
    assert.equal(storage.has("kaaval_access_token"), false);
    assert.equal(navigatedTo, "/login");

    assert.equal(classifyApiError(new Error("Network down")).kind, "unknown");
  } finally {
    globalThis.fetch = prevFetch;
    if (prevWindow === undefined) {
      delete (globalThis as { window?: unknown }).window;
    } else {
      (globalThis as { window?: unknown }).window = prevWindow;
    }
  }
});
