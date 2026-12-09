export const norm = (s?: string | null) => (s ?? "").toLowerCase().replace(/[\s-]+/g, "_");

export const fmtMoney = (n: number, cur = "USD") =>
  new Intl.NumberFormat("en-US", { style: "currency", currency: cur || "USD" }).format(n);

export const fmtTime = (s?: string | null) => {
  if (!s) return "—";
  const d = new Date(s);
  if (isNaN(d.getTime())) return s;
  return d.toLocaleString("en-US", { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit", second: "2-digit" });
};

export const pct = (c?: number | null) => {
  if (c == null) return null;
  const v = c <= 1 ? c * 100 : c;
  return Math.round(v * 10) / 10;
};

export const label = (s?: string | null) =>
  (s ?? "").replace(/_/g, " ").toLowerCase().replace(/^\w/, (c) => c.toUpperCase());

export type Tone = "neutral" | "info" | "warn" | "danger" | "ok" | "pause";

export function statusTone(s?: string | null): Tone {
  const n = norm(s);
  if (n === "approved") return "info";
  if (n === "completed") return "ok";
  if (n.includes("await") || n.includes("pending")) return "pause";
  if (n.includes("fail") || n.includes("reject")) return "danger";
  if (n.includes("escalat")) return "warn";
  if (n.includes("resolv") || n.includes("complet") || n.includes("execut") || n.includes("approved") || n.includes("success")) return "ok";
  if (n.includes("investigat") || n.includes("running") || n.includes("progress") || n.includes("queued")) return "info";
  return "neutral";
}

export const toneClass: Record<Tone, string> = {
  neutral: "bg-secondary text-secondary-foreground border-border",
  info: "bg-[hsl(192_68%_24%/0.1)] text-[hsl(192_68%_22%)] border-[hsl(192_68%_24%/0.25)]",
  warn: "bg-[hsl(24_85%_50%/0.12)] text-[hsl(20_80%_32%)] border-[hsl(24_85%_50%/0.3)]",
  danger: "bg-[hsl(4_68%_46%/0.1)] text-[hsl(4_68%_38%)] border-[hsl(4_68%_46%/0.3)]",
  ok: "bg-[hsl(158_48%_34%/0.12)] text-[hsl(158_55%_24%)] border-[hsl(158_48%_34%/0.3)]",
  pause: "bg-[hsl(38_92%_52%/0.16)] text-[hsl(32_80%_28%)] border-[hsl(38_92%_52%/0.45)]",
};

export const errMsg = (e: unknown) => {
  if (!e) return "Unknown error";
  const anyE = e as {
    message?: string;
    data?: { detail?: unknown };
    response?: { data?: { detail?: unknown } };
  };
  const d = anyE.data?.detail ?? anyE.response?.data?.detail;
  if (typeof d === "string") return d;
  return anyE.message || "Request failed";
};

export const isOpenish = (s?: string | null) => {
  const n = norm(s);
  return n === "open" || n === "new" || n === "exception";
};
