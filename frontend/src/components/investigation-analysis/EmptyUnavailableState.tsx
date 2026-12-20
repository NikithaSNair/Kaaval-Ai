"use client";

interface StateBoxProps {
  title: string;
  description: string;
  tone?: "neutral" | "error" | "unavailable" | "demo";
  action?: React.ReactNode;
}

const TONE_CLASSES = {
  neutral: "border-slate-200 bg-white text-slate-800",
  error: "border-rose-200 bg-rose-50 text-rose-900",
  unavailable: "border-amber-200 bg-amber-50 text-amber-950",
  demo: "border-indigo-200 bg-indigo-50 text-indigo-950",
};

export function EmptyUnavailableState({
  title,
  description,
  tone = "neutral",
  action,
}: StateBoxProps) {
  return (
    <div
      role={tone === "error" ? "alert" : "status"}
      className={`rounded-xl border p-6 shadow-xs ${TONE_CLASSES[tone]}`}
    >
      <h3 className="text-sm font-semibold">{title}</h3>
      <p className="mt-1.5 text-sm leading-relaxed opacity-90">{description}</p>
      {action && <div className="mt-4 flex flex-wrap gap-2">{action}</div>}
    </div>
  );
}

export function LoadingState({ label = "Loading..." }: { label?: string }) {
  return (
    <div className="rounded-xl border border-slate-200 bg-white p-6 shadow-xs">
      <div className="flex items-center gap-3">
        <span
          className="h-4 w-4 animate-spin rounded-full border-2 border-slate-300 border-t-slate-900"
          aria-hidden="true"
        />
        <p className="text-sm font-medium text-slate-600">{label}</p>
      </div>
    </div>
  );
}