"use client";

const MALAYALAM_RANGE = /[\u0D00-\u0D7F]/;

interface MultilingualTextProps {
  text: string;
  languageHint?: string | null;
  className?: string;
}

export function detectScriptLabel(text: string, hint?: string | null): string | null {
  if (hint?.trim()) return hint;
  const hasMalayalam = MALAYALAM_RANGE.test(text);
  const hasLatin = /[A-Za-z]/.test(text);
  if (hasMalayalam && hasLatin) return "Mixed Malayalam-English";
  if (hasMalayalam) return "Malayalam Unicode";
  return null;
}

export function MultilingualText({
  text,
  languageHint,
  className = "",
}: MultilingualTextProps) {
  const hasMalayalam = MALAYALAM_RANGE.test(text);
  const scriptLabel = detectScriptLabel(text, languageHint);
  const langAttr = hasMalayalam ? "ml" : "en";

  return (
    <div className="space-y-1">
      {scriptLabel && (
        <span className="inline-flex items-center rounded-md border border-slate-200 bg-slate-50 px-1.5 py-0.5 text-[11px] font-medium text-slate-600">
          {scriptLabel}
        </span>
      )}
      <p
        lang={langAttr}
        dir="auto"
        className={`whitespace-pre-wrap break-words text-sm leading-relaxed text-slate-900 ${className}`}
      >
        {text}
      </p>
    </div>
  );
}