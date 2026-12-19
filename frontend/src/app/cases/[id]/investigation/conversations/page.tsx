"use client";

import { Suspense } from "react";
import { AppShell } from "@/components/AppShell";
import { ConversationViewer } from "@/components/investigation/conversations/ConversationViewer";

export default function ConversationsPage() {
  return (
    <AppShell>
      <Suspense
        fallback={
          <div className="rounded-xl border border-slate-200 bg-white p-10 text-center text-sm text-slate-600">
            Loading Conversation Viewer...
          </div>
        }
      >
        <ConversationViewer />
      </Suspense>
    </AppShell>
  );
}
