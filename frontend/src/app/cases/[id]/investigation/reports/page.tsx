"use client";

import { useParams } from "next/navigation";
import { AppShell } from "@/components/AppShell";
import { InvestigationReportView } from "@/components/investigation-analysis/InvestigationReportView";

export default function ReportsPage() {
  const params = useParams<{ id: string }>();
  const caseId = Array.isArray(params.id) ? params.id[0] : params.id;

  return (
    <AppShell>
      <InvestigationReportView caseId={caseId} />
    </AppShell>
  );
}