"use client";

import { Suspense } from "react";
import { AppShell } from "@/components/AppShell";
import { AuditLogViewer } from "@/components/investigation/audit/AuditLogViewer";

export default function AuditLogPage() {
  return (
    <AppShell>
      <Suspense
        fallback={
          <div className="rounded-xl border border-slate-200 bg-white p-10 text-center text-sm text-slate-600">
            Loading Case Audit Log...
          </div>
        }
      >
        <AuditLogViewer />
      </Suspense>
    </AppShell>
  );
}

