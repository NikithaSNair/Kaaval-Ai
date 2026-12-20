"use client";

import { useParams } from "next/navigation";
import { AppShell } from "@/components/AppShell";
import { StageAnalysisView } from "@/components/investigation-analysis/StageAnalysisView";

export default function StageAnalysisPage() {
  const params = useParams<{ id: string }>();
  const caseId = Array.isArray(params.id) ? params.id[0] : params.id;

  return (
    <AppShell>
      <StageAnalysisView caseId={caseId} />
    </AppShell>
  );
}