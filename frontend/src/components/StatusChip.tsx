export type ChipTone = "neutral" | "info" | "success" | "warning" | "danger";

interface StatusChipProps {
  label: string;
  tone?: ChipTone;
}

const TONE_CLASSES: Record<ChipTone, string> = {
  neutral: "bg-slate-100 text-slate-800 border-slate-300",
  info: "bg-blue-50 text-blue-800 border-blue-200",
  success: "bg-emerald-50 text-emerald-800 border-emerald-200",
  warning: "bg-amber-50 text-amber-900 border-amber-300",
  danger: "bg-rose-50 text-rose-800 border-rose-200",
};

export function StatusChip({ label, tone = "neutral" }: StatusChipProps) {
  return (
    <span
      className={`inline-flex items-center rounded-full border px-3 py-1 text-xs font-semibold tracking-wide ${TONE_CLASSES[tone]}`}
    >
      {label}
    </span>
  );
}
