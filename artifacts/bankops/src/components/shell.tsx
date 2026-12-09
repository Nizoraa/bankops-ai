import { type ReactNode } from "react";
import { Link } from "wouter";
import { FlaskConical, ShieldCheck, UserRound } from "lucide-react";
import { useGetDashboard, useHealthCheck, getGetDashboardQueryKey, getHealthCheckQueryKey } from "@workspace/api-client-react";
import { Tone, toneClass } from "@/lib/ops";
import { cn } from "@/lib/utils";

export function StatusPill({ tone, children, live, testId }: { tone: Tone; children: ReactNode; live?: boolean; testId?: string }) {
  return (
    <span data-testid={testId} className={cn("inline-flex items-center gap-1.5 whitespace-nowrap rounded-sm border px-1.5 py-0.5 text-[11px] font-medium uppercase tracking-wide", toneClass[tone])}>
      {live && <span className="pulse-dot h-1.5 w-1.5 rounded-full bg-current" />}
      {children}
    </span>
  );
}

export function Shell({ children }: { children: ReactNode }) {
  const { data: dash } = useGetDashboard({ query: { refetchInterval: 5000, queryKey: getGetDashboardQueryKey() } });
  const { data: health, isError } = useHealthCheck({ query: { refetchInterval: 15000, queryKey: getHealthCheckQueryKey() } });
  const ok = !isError && health?.status;
  return (
    <div className="min-h-[100dvh] bg-background guilloche">
      <div data-testid="banner-demo" className="sticky top-0 z-50 flex items-center justify-center gap-2 bg-accent px-4 py-1.5 text-center text-xs font-semibold text-accent-foreground">
        <FlaskConical className="h-3.5 w-3.5" />
        Demo environment, synthetic data <span className="font-medium opacity-90">· Shared public demo: usage limits apply.</span>
      </div>
      <header className="border-b border-sidebar-border bg-sidebar text-sidebar-foreground">
        <div className="mx-auto flex max-w-[1440px] flex-wrap items-center gap-x-6 gap-y-2 px-4 py-3 md:px-6">
          <Link href="/" data-testid="link-home" className="flex items-center gap-2.5">
            <span className="grid h-8 w-8 place-items-center rounded-sm bg-accent font-mono text-sm font-bold text-accent-foreground">R</span>
            <span className="leading-tight">
              <span className="block text-[15px] font-semibold tracking-tight">BankOps AI</span>
              <span className="block font-mono text-[10px] uppercase tracking-[0.18em] opacity-60">ACH return exceptions</span>
            </span>
          </Link>
          <div className="ml-auto flex items-center gap-4 text-xs">
            <span className="hidden items-center gap-1.5 sm:flex" data-testid="status-ai">
              <ShieldCheck className="h-3.5 w-3.5 text-accent" />
              {dash ? (dash.ai_enabled ? "AI agents enabled" : "Deterministic mode") : "—"}
              <span className="opacity-40">·</span>
              <span className={cn("h-1.5 w-1.5 rounded-full", ok ? "bg-[hsl(158_60%_50%)]" : "bg-[hsl(4_70%_60%)]")} />
              {ok ? "API online" : isError ? "API unreachable" : "Checking"}
            </span>
            <span className="flex items-center gap-2 rounded-sm border border-sidebar-border bg-sidebar-accent px-2.5 py-1" data-testid="text-analyst">
              <UserRound className="h-3.5 w-3.5" />
              <span className="opacity-60">Analyst</span>
              <span className="font-medium">{dash?.analyst ?? "Morgan Chen"}</span>
            </span>
          </div>
        </div>
      </header>
      <main className="mx-auto max-w-[1440px] px-4 py-6 md:px-6">{children}</main>
      <footer className="mx-auto max-w-[1440px] px-4 pb-8 pt-2 font-mono text-[10px] uppercase tracking-widest text-muted-foreground md:px-6">
        All payments, accounts and institutions are fictional. No funds move.
      </footer>
    </div>
  );
}

export function Panel({ title, kicker, right, children, className, testId }: { title: string; kicker?: string; right?: ReactNode; children: ReactNode; className?: string; testId?: string }) {
  return (
    <section data-testid={testId} className={cn("rise rounded-md border border-card-border bg-card shadow-sm", className)}>
      <div className="flex items-center gap-3 border-b border-border px-4 py-2.5">
        {kicker && <span className="font-mono text-[10px] uppercase tracking-[0.16em] text-muted-foreground">{kicker}</span>}
        <h2 className="text-sm font-semibold">{title}</h2>
        <div className="ml-auto">{right}</div>
      </div>
      <div className="p-4">{children}</div>
    </section>
  );
}

export function ConfidenceBar({ value }: { value: number | null }) {
  if (value == null) return <span className="text-muted-foreground">—</span>;
  const color = value >= 80 ? "bg-[hsl(158_48%_34%)]" : value >= 60 ? "bg-accent" : "bg-destructive";
  return (
    <span className="inline-flex items-center gap-2">
      <span className="relative h-1.5 w-14 overflow-hidden rounded-full bg-muted">
        <span className={cn("absolute inset-y-0 left-0 origin-left rounded-full transition-transform duration-500", color)} style={{ width: "100%", transform: `scaleX(${value / 100})` }} />
      </span>
      <span className="font-mono text-xs tnum">{value}%</span>
    </span>
  );
}
