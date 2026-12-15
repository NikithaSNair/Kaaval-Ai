import type {
  ApprovedIndicatorCategory,
  DataClass,
  FindingReviewStatus,
  JobItem,
  PriorityLevel,
} from "@/lib/types";

const DATA_CLASS_STYLE: Record<DataClass, string> = {
  synthetic: "bg-indigo-100 text-indigo-800 border-indigo-200",
  real: "bg-amber-100 text-amber-800 border-amber-200",
  unknown: "bg-slate-100 text-slate-700 border-slate-200",
};

const JOB_STATUS_STYLE: Record<JobItem["status"], string> = {
  queued: "bg-slate-100 text-slate-700 border-slate-200",
  running: "bg-sky-100 text-sky-800 border-sky-200",
  done: "bg-emerald-100 text-emerald-800 border-emerald-200",
  retry: "bg-amber-100 text-amber-800 border-amber-200",
  failed: "bg-rose-100 text-rose-800 border-rose-200",
};

const PRIORITY_STYLE: Record<PriorityLevel, string> = {
  CRITICAL: "bg-rose-100 text-rose-900 border-rose-300",
  HIGH: "bg-orange-100 text-orange-900 border-orange-300",
  MEDIUM: "bg-amber-100 text-amber-900 border-amber-200",
  LOW: "bg-slate-100 text-slate-700 border-slate-200",
};

const REVIEW_STATUS_LABEL: Record<FindingReviewStatus, string> = {
  pending: "Pending",
  accepted: "Accepted",
  rejected: "Rejected",
  needs_review: "Needs Review",
};

const REVIEW_STATUS_STYLE: Record<FindingReviewStatus, string> = {
  pending: "bg-slate-100 text-slate-700 border-slate-200",
  accepted: "bg-emerald-100 text-emerald-900 border-emerald-200",
  rejected: "bg-rose-100 text-rose-900 border-rose-200",
  needs_review: "bg-amber-100 text-amber-900 border-amber-300",
};

export const INDICATOR_CATEGORY_LABELS: Record<ApprovedIndicatorCategory, string> = {
  secrecy_request: "Secrecy Request",
  intimate_photo_request: "Intimate Photo Solicitation",
  platform_migration: "Platform Migration",
  emotional_manipulation: "Emotional Manipulation",
  isolation_attempt: "Isolation Attempt",
  threats_coercion: "Threats & Coercion",
  personal_info_location: "Personal Info & Location",
};

const STRENGTH_STYLE: Record<string, string> = {
  strong: "bg-sky-100 text-sky-900 border-sky-200",
  moderate: "bg-indigo-50 text-indigo-800 border-indigo-200",
  low: "bg-slate-100 text-slate-700 border-slate-200",
};

export function DataClassBadge({ value }: { value: DataClass }) {
  return (
    <span
      className={`inline-flex items-center rounded-full border px-2.5 py-0.5 text-xs font-medium capitalize ${DATA_CLASS_STYLE[value]}`}
    >
      {value}
    </span>
  );
}

export function JobStatusBadge({ value }: { value: JobItem["status"] }) {
  return (
    <span
      className={`inline-flex items-center rounded-full border px-2 py-0.5 text-xs font-medium uppercase ${JOB_STATUS_STYLE[value]}`}
    >
      {value}
    </span>
  );
}

export function formatTimestamp(iso: string, timeZone?: string): string {
  try {
    return new Intl.DateTimeFormat("en-IN", {
      dateStyle: "medium",
      timeStyle: "short",
      timeZone: timeZone || "Asia/Kolkata",
    }).format(new Date(iso));
  } catch {
    return iso;
  }
}

export function formatBytes(bytes: number | null | undefined): string {
  if (bytes === null || bytes === undefined) return "—";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KiB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MiB`;
}

export function PriorityBadge({ value }: { value: PriorityLevel }) {
  const style = PRIORITY_STYLE[value] ?? PRIORITY_STYLE.LOW;
  return (
    <span
      aria-label={`Priority ${value}`}
      className={`inline-flex items-center rounded-full border px-2.5 py-0.5 text-xs font-semibold uppercase ${style}`}
    >
      {value}
    </span>
  );
}

export function ReviewStatusBadge({ value }: { value: FindingReviewStatus | string }) {
  const key = value as FindingReviewStatus;
  const label = REVIEW_STATUS_LABEL[key] ?? value;
  const style = REVIEW_STATUS_STYLE[key] ?? REVIEW_STATUS_STYLE.pending;
  return (
    <span
      aria-label={`Review status ${label}`}
      className={`inline-flex items-center rounded-full border px-2.5 py-0.5 text-xs font-medium ${style}`}
    >
      {label}
    </span>
  );
}

export function CategoryBadge({ value }: { value: ApprovedIndicatorCategory | string }) {
  const label =
    INDICATOR_CATEGORY_LABELS[value as ApprovedIndicatorCategory] ?? value;
  return (
    <span
      aria-label={`Indicator category ${label}`}
      className="inline-flex items-center rounded-full border border-slate-200 bg-slate-100 px-2.5 py-0.5 text-xs font-medium text-slate-800"
    >
      {label}
    </span>
  );
}

export function StrengthBadge({
  band,
  strength,
}: {
  band: string;
  strength?: number;
}) {
  const normalized = band.toLowerCase();
  const label = normalized.charAt(0).toUpperCase() + normalized.slice(1);
  const style = STRENGTH_STYLE[normalized] ?? STRENGTH_STYLE.low;
  const scoreText =
    typeof strength === "number" && Number.isFinite(strength)
      ? ` (${strength.toFixed(2)})`
      : "";
  return (
    <span
      title="Uncalibrated deterministic rule heuristic strength (not a statistical probability)"
      aria-label={`Heuristic strength ${label}${scoreText}`}
      className={`inline-flex items-center rounded-full border px-2.5 py-0.5 text-xs font-medium ${style}`}
    >
      {label}
      {scoreText}
    </span>
  );
}

export function StaleEvidenceBadge({ staleAt }: { staleAt?: string | null }) {
  const label = staleAt ? `Evidence Stale (${formatTimestamp(staleAt)})` : "Evidence Stale";
  return (
    <span
      title="Supporting evidence was re-extracted after review; immutable snapshot preserved."
      aria-label={label}
      className="inline-flex items-center rounded-full border border-amber-300 bg-amber-50 px-2.5 py-0.5 text-xs font-semibold text-amber-900"
    >
      Evidence Stale
    </span>
  );
}
