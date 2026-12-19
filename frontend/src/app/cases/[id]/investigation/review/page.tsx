"use client";

import { useParams } from "next/navigation";
import { AppShell } from "@/components/AppShell";
import { HumanReviewView } from "@/components/investigation-analysis/HumanReviewView";

export default function HumanReviewPage() {
  const params = useParams<{ id: string }>();
  const caseId = Array.isArray(params.id) ? params.id[0] : params.id;

  return (
    <AppShell>
      <HumanReviewView caseId={caseId} />
    </AppShell>
  );
}