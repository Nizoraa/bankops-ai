import { useMemo, useState } from "react";
import { Link, useLocation } from "wouter";
import { useQueryClient } from "@tanstack/react-query";
import { ArrowRight, Loader2, PlayCircle, RefreshCw, Search, Zap, RotateCcw } from "lucide-react";
import {
  useGetDashboard, getGetDashboardQueryKey, useListPayments, getListPaymentsQueryKey,
  useStartInvestigation, useInvestigateAll, getGetPaymentQueryKey, useResetDemo,
} from "@workspace/api-client-react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { useToast } from "@/hooks/use-toast";
import { ConfidenceBar, Panel, StatusPill } from "@/components/shell";
import { errMsg, fmtMoney, isOpenish, label, norm, pct, statusTone } from "@/lib/ops";
import { cn } from "@/lib/utils";
import {
  AlertDialog, AlertDialogCancel, AlertDialogContent, AlertDialogDescription,
  AlertDialogFooter, AlertDialogHeader, AlertDialogTitle,
} from "@/components/ui/alert-dialog";

const COUNT_KEYS = [
  { k: "open", t: "Open", hint: "Untouched returns" },
  { k: "investigating", t: "Investigating", hint: "Agents working" },
  { k: "awaiting_approval", t: "Awaiting approval", hint: "Paused for you" },
  { k: "escalated", t: "Escalated", hint: "Needs specialist" },
  { k: "resolved", t: "Resolved", hint: "Closed with audit" },
];

export default function Queue() {
  const qc = useQueryClient();
  const { toast } = useToast();
  const [, nav] = useLocation();
  const [q, setQ] = useState("");
  const [status, setStatus] = useState("all");
  const [ach, setAch] = useState("all");
  const [pendingId, setPendingId] = useState<string | null>(null);
  const [resetOpen, setResetOpen] = useState(false);

  const dash = useGetDashboard({ query: { refetchInterval: 2500, queryKey: getGetDashboardQueryKey() } });
  const pays = useListPayments({ query: { refetchInterval: 2500, queryKey: getListPaymentsQueryKey() } });
  const start = useStartInvestigation();
  const all = useInvestigateAll();
  const reset = useResetDemo();

  const invalidate = (pid?: string) => {
    qc.invalidateQueries({ queryKey: getGetDashboardQueryKey() });
    qc.invalidateQueries({ queryKey: getListPaymentsQueryKey() });
    if (pid) qc.invalidateQueries({ queryKey: getGetPaymentQueryKey(pid) });
  };

  const investigate = (pid: string, go = true) => {
    setPendingId(pid);
    start.mutate({ data: { payment_id: pid } }, {
      onSuccess: () => { invalidate(pid); toast({ title: "Investigation started", description: `Agents assigned to ${pid}.` }); if (go) nav(`/cases/${pid}`); },
      onError: (e) => toast({ variant: "destructive", title: "Could not start investigation", description: errMsg(e) }),
      onSettled: () => setPendingId(null),
    });
  };

  const counts = useMemo(() => {
    const m: Record<string, number> = {};
    Object.entries(dash.data?.counts ?? {}).forEach(([k, v]) => { m[norm(k)] = v; });
    return m;
  }, [dash.data]);

  const list = pays.data ?? [];
  const statuses = useMemo(() => Array.from(new Set(list.map((p) => p.status))), [list]);
  const achTypes = useMemo(() => Array.from(new Set(list.map((p) => p.ach_type))), [list]);
  const openCount = list.filter((p) => isOpenish(p.status) && !p.investigation_id).length;
  const batchCooldownSeconds = dash.data?.batch_cooldown_remaining_seconds ?? 0;
  const batchCooldownNote = batchCooldownSeconds > 0
    ? `Available again in ${Math.max(1, Math.ceil(batchCooldownSeconds / 60))} min`
    : null;

  const rows = list.filter((p) => {
    if (status !== "all" && p.status !== status) return false;
    if (ach !== "all" && p.ach_type !== ach) return false;
    if (!q) return true;
    const s = q.toLowerCase();
    return [p.id, p.customer_name, p.return_code, p.return_description, p.account_last4, p.ai_assessment ?? "", p.recommended_action ?? ""].some((x) => x.toLowerCase().includes(s));
  });

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-end gap-4">
        <div className="min-w-0">
          <p className="font-mono text-[11px] uppercase tracking-[0.2em] text-muted-foreground">Exception queue · NACHA returns</p>
          <h1 className="mt-1 text-2xl font-semibold tracking-tight md:text-3xl">Every return explained. Nothing moves without you.</h1>
        </div>
        <div className="ml-auto flex flex-wrap items-center justify-end gap-3">
          {dash.data && (
            <div className="text-right" data-testid="text-total">
              <div className="font-mono text-lg font-semibold tnum">{fmtMoney(dash.data.total_amount)}</div>
              <div className="text-[11px] text-muted-foreground">{dash.data.total_exceptions} synthetic exceptions in queue</div>
            </div>
          )}
          <Button variant="outline" data-testid="button-reset-demo" disabled={reset.isPending} onClick={() => setResetOpen(true)}>
            {reset.isPending ? <Loader2 className="h-4 w-4 animate-spin" /> : <RotateCcw className="h-4 w-4" />}
            Reset demo
          </Button>
          <div className="flex flex-col items-end gap-1">
            <Button data-testid="button-investigate-all" disabled={all.isPending || openCount === 0 || batchCooldownSeconds > 0} onClick={() => all.mutate(undefined, {
              onSuccess: (r) => { invalidate(); toast({ title: `${r.started} investigations started`, description: "Agents will pause at approval for each case." }); },
              onError: (e) => toast({ variant: "destructive", title: "Batch failed", description: errMsg(e) }),
            })}>
              {all.isPending ? <Loader2 className="h-4 w-4 animate-spin" /> : <Zap className="h-4 w-4" />}
              Investigate all open{openCount ? ` (${openCount})` : ""}
            </Button>
            {batchCooldownNote && (
              <span className="text-[10px] text-muted-foreground" data-testid="text-batch-cooldown">
                {batchCooldownNote}
              </span>
            )}
          </div>
        </div>
      </div>

      <AlertDialog open={resetOpen} onOpenChange={(open) => !reset.isPending && setResetOpen(open)}>
        <AlertDialogContent data-testid="dialog-reset-demo">
          <AlertDialogHeader>
            <AlertDialogTitle>Reset the synthetic demo?</AlertDialogTitle>
            <AlertDialogDescription>
              This permanently clears every investigation, agent run, finding, resolution, approval and audit event in this demo. All 15 synthetic payments will return to OPEN with their original seed values. This cannot be undone.
              Any running or queued investigations will be stopped first.
            </AlertDialogDescription>
          </AlertDialogHeader>
          {reset.error && <p role="alert" className="text-sm text-destructive">{errMsg(reset.error)}</p>}
          <AlertDialogFooter>
            <AlertDialogCancel disabled={reset.isPending}>Cancel</AlertDialogCancel>
            <Button
              variant="destructive"
              data-testid="button-confirm-reset-demo"
              disabled={reset.isPending}
              onClick={() => reset.mutate({ data: { confirm: true } }, {
                onSuccess: async (result) => {
                  await qc.invalidateQueries();
                  setResetOpen(false);
                  toast({ title: "Demo reset", description: `${result.payments_reset} synthetic payments restored to OPEN. Previous case history was cleared.` });
                },
                onError: (error) => toast({ variant: "destructive", title: `Reset failed: ${errMsg(error)}` }),
              })}
            >
              {reset.isPending ? <Loader2 className="h-4 w-4 animate-spin" /> : <RotateCcw className="h-4 w-4" />}
              Reset all demo data
            </Button>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>

      <div className="grid grid-cols-2 gap-px overflow-hidden rounded-md border border-border bg-border sm:grid-cols-5">
        {COUNT_KEYS.map((c, i) => {
          const active = status !== "all" && norm(status) === c.k;
          return (
            <button key={c.k} data-testid={`card-count-${c.k}`} onClick={() => setStatus(active ? "all" : statuses.find((s) => norm(s) === c.k) ?? "all")}
              className={cn("rise group bg-card px-4 py-3 text-left transition-colors hover:bg-secondary", active && "bg-secondary", c.k === "awaiting_approval" && "relative")}
              style={{ animationDelay: `${i * 40}ms` }}>
              <div className="flex items-center gap-2 text-xs text-muted-foreground">
                <span className={cn("h-2 w-2 rounded-[2px] border", c.k === "awaiting_approval" ? "border-accent bg-accent" : "border-current")} />
                {c.t}
              </div>
              {dash.isLoading ? <Skeleton className="mt-2 h-7 w-10" /> : <div className="mt-1 font-mono text-2xl font-semibold tnum" data-testid={`text-count-${c.k}`}>{counts[c.k] ?? 0}</div>}
              <div className="text-[11px] text-muted-foreground opacity-0 transition-opacity group-hover:opacity-100">{c.hint}</div>
            </button>
          );
        })}
      </div>

      <div className="grid gap-5 lg:grid-cols-[minmax(0,1fr)_300px]">
        <Panel title="Exceptions" kicker="Worklist" testId="panel-exceptions" className="min-w-0"
          right={<Button variant="ghost" size="sm" data-testid="button-refresh" onClick={() => invalidate()}><RefreshCw className={cn("h-3.5 w-3.5", pays.isFetching && "animate-spin")} /></Button>}>
          <div className="mb-3 flex flex-wrap gap-2">
            <div className="relative min-w-[200px] flex-1">
              <Search className="absolute left-2.5 top-2.5 h-4 w-4 text-muted-foreground" />
              <Input data-testid="input-search" value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search ID, customer, return code, last4..." className="pl-8" />
            </div>
            <Select value={status} onValueChange={setStatus}>
              <SelectTrigger className="w-[170px]" data-testid="select-status"><SelectValue /></SelectTrigger>
              <SelectContent><SelectItem value="all">All statuses</SelectItem>{statuses.map((s) => <SelectItem key={s} value={s}>{label(s)}</SelectItem>)}</SelectContent>
            </Select>
            <Select value={ach} onValueChange={setAch}>
              <SelectTrigger className="w-[140px]" data-testid="select-ach"><SelectValue /></SelectTrigger>
              <SelectContent><SelectItem value="all">All ACH types</SelectItem>{achTypes.map((s) => <SelectItem key={s} value={s}>{s}</SelectItem>)}</SelectContent>
            </Select>
          </div>

          {pays.isError ? (
            <div className="rounded-sm border border-destructive/30 bg-destructive/5 p-6 text-center text-sm">
              <p className="font-medium">Queue failed to load</p>
              <p className="mt-1 text-muted-foreground">{errMsg(pays.error)}</p>
              <Button size="sm" variant="outline" className="mt-3" data-testid="button-retry" onClick={() => pays.refetch()}>Retry</Button>
            </div>
          ) : pays.isLoading ? (
            <div className="space-y-2">{Array.from({ length: 6 }).map((_, i) => <Skeleton key={i} className="h-11 w-full" />)}</div>
          ) : rows.length === 0 ? (
            <div className="rounded-sm border border-dashed border-border py-12 text-center">
              <p className="font-mono text-xs uppercase tracking-widest text-muted-foreground">No matching exceptions</p>
              <p className="mt-1 text-sm text-muted-foreground">Clear the search or status filter to see the full queue.</p>
              <Button size="sm" variant="outline" className="mt-3" data-testid="button-clear-filters" onClick={() => { setQ(""); setStatus("all"); setAch("all"); }}>Clear filters</Button>
            </div>
          ) : (
            <div className="-mx-4 max-w-[calc(100%+2rem)] overflow-x-auto overscroll-x-contain">
              <table className="w-full min-w-[980px] text-sm">
                <thead>
                  <tr className="border-y border-border bg-muted/60 text-left font-mono text-[10px] uppercase tracking-wider text-muted-foreground">
                    <th className="px-4 py-2 font-medium">Payment</th><th className="px-2 py-2 text-right font-medium">Amount</th><th className="px-2 py-2 font-medium">ACH</th>
                    <th className="px-2 py-2 font-medium">Return</th><th className="px-2 py-2 font-medium">Acct</th><th className="px-2 py-2 font-medium">Status</th>
                    <th className="px-2 py-2 font-medium">AI assessment</th><th className="px-2 py-2 font-medium">Recommended</th><th className="px-2 py-2 font-medium">Conf.</th><th className="px-4 py-2" />
                  </tr>
                </thead>
                <tbody>
                  {rows.map((p) => {
                    const tone = statusTone(p.status);
                    return (
                      <tr key={p.id} data-testid={`row-payment-${p.id}`} className="group border-b border-border/70 transition-colors hover:bg-secondary/60">
                        <td className="px-4 py-2.5">
                          <Link href={`/cases/${p.id}`} data-testid={`link-case-${p.id}`} className="block">
                            <span className="font-mono text-xs font-medium text-primary group-hover:underline">{p.id}</span>
                            <span className="block max-w-[160px] truncate text-xs text-muted-foreground">{p.customer_name}{p.demo_scenario ? " · scenario" : ""}</span>
                          </Link>
                        </td>
                        <td className="px-2 text-right font-mono tnum">{fmtMoney(p.amount, p.currency)}</td>
                        <td className="px-2"><span className="rounded-sm bg-secondary px-1.5 py-0.5 font-mono text-[11px]">{p.ach_type}</span></td>
                        <td className="px-2"><span className="font-mono text-xs font-semibold">{p.return_code}</span><span className="block max-w-[140px] truncate text-[11px] text-muted-foreground">{p.return_description}</span></td>
                        <td className="px-2 font-mono text-xs text-muted-foreground">••••{p.account_last4}</td>
                        <td className="px-2"><StatusPill tone={tone} live={tone === "info"} testId={`status-${p.id}`}>{label(p.status)}</StatusPill></td>
                        <td className="max-w-[200px] px-2 text-xs">{p.ai_assessment ? <span className="line-clamp-2">{p.ai_assessment}</span> : <span className="text-muted-foreground">Not yet analyzed</span>}</td>
                        <td className="px-2 text-xs">{p.recommended_action ? label(p.recommended_action) : <span className="text-muted-foreground">—</span>}</td>
                        <td className="px-2"><ConfidenceBar value={pct(p.confidence)} /></td>
                        <td className="px-4 text-right">
                          {p.investigation_id ? (
                            <Button size="sm" variant="outline" data-testid={`button-open-${p.id}`} onClick={() => nav(`/cases/${p.id}`)}>Open<ArrowRight className="h-3.5 w-3.5" /></Button>
                          ) : (
                            <Button size="sm" data-testid={`button-investigate-${p.id}`} disabled={pendingId === p.id} onClick={() => investigate(p.id)}>
                              {pendingId === p.id ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <PlayCircle className="h-3.5 w-3.5" />}Investigate
                            </Button>
                          )}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </Panel>

        <div className="min-w-0 space-y-5">
          <Panel title="Demo scenarios" kicker="Start here" testId="panel-scenarios">
            {dash.isLoading ? <div className="space-y-2">{[0, 1, 2].map((i) => <Skeleton key={i} className="h-16" />)}</div> :
              dash.isError ? <p className="text-sm text-muted-foreground">Scenarios unavailable. <button className="underline" onClick={() => dash.refetch()} data-testid="button-retry-dashboard">Retry</button></p> :
              (dash.data?.scenarios ?? []).length === 0 ? <p className="text-sm text-muted-foreground">No scenarios configured.</p> : (
              <ol className="space-y-2">
                {dash.data!.scenarios.slice(0, 3).map((s, i) => (
                  <li key={s.payment_id}>
                    <Link href={`/cases/${s.payment_id}`} data-testid={`link-scenario-${i}`} className="group flex gap-3 rounded-sm border border-border p-3 transition-all hover:-translate-y-px hover:border-primary/40 hover:bg-secondary/50">
                      <span className="font-mono text-xl font-semibold leading-none text-accent">{String(i + 1).padStart(2, "0")}</span>
                      <span className="min-w-0">
                        <span className="block text-sm font-medium group-hover:text-primary">{s.title}</span>
                        <span className="mt-0.5 block text-xs text-muted-foreground">{s.description}</span>
                        <span className="mt-1 block font-mono text-[10px] text-muted-foreground">{s.payment_id}</span>
                      </span>
                    </Link>
                  </li>
                ))}
              </ol>
            )}
          </Panel>
          <Panel title="How this demo works" kicker="Guide" testId="panel-guide">
            <ol className="space-y-2.5 text-xs leading-relaxed text-muted-foreground">
              {[
                ["Pick a case", "Open a scenario or click Investigate on any open return."],
                ["Watch the agents", "The timeline streams each agent step as evidence is gathered."],
                ["Review the reasoning", "Root cause, confidence, alternatives and policy checks are shown in full."],
                ["Decide", "The workflow pauses at Awaiting approval. Approve or reject with a comment."],
                ["Execute", "Only after approval can you run the simulated action. Every step is audited."],
              ].map(([t, d], i) => (
                <li key={t} className="flex gap-2.5"><span className="mt-px font-mono text-[10px] font-semibold text-primary">{i + 1}</span><span><span className="font-medium text-foreground">{t}.</span> {d}</span></li>
              ))}
            </ol>
          </Panel>
        </div>
      </div>
    </div>
  );
}
