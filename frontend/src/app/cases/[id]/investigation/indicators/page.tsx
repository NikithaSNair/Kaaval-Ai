"use client";

import { useParams } from "next/navigation";
import { AppShell } from "@/components/AppShell";
import { IndicatorAnalysisView } from "@/components/investigation-analysis/IndicatorAnalysisView";

export default function IndicatorsPage() {
  const params = useParams<{ id: string }>();
  const caseId = Array.isArray(params.id) ? params.id[0] : params.id;

  return (
    <AppShell>
      <IndicatorAnalysisView caseId={caseId} />
    </AppShell>
  );
}