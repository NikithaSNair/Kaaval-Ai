"use client";

import { Suspense } from "react";
import { AppShell } from "@/components/AppShell";
import { InvestigationTimeline } from "@/components/investigation/timeline/InvestigationTimeline";

export default function TimelinePage() {
  return (
    <AppShell>
      <Suspense
        fallback={
          <div className="rounded-xl border border-slate-200 bg-white p-10 text-center text-sm text-slate-600">
            Loading Investigation Timeline...
          </div>
        }
      >
        <InvestigationTimeline />
      </Suspense>
    </AppShell>
  );
}
