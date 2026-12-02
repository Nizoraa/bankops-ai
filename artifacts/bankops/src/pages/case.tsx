import { useState } from "react";
import { Link, useParams } from "wouter";
import { useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, ArrowLeft, Check, CirclePause, Loader2, PlayCircle, ShieldAlert, ShieldCheck, X } from "lucide-react";
import {
  useGetPayment, getGetPaymentQueryKey, useGetInvestigation, getGetInvestigationQueryKey,
  useGetTimeline, getGetTimelineQueryKey, useGetAudit, getGetAuditQueryKey,
  useStartInvestigation, useApproveResolution, useExecuteResolution,
  getListPaymentsQueryKey, getGetDashboardQueryKey,
} from "@workspace/api-client-react";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { Skeleton } from "@/components/ui/skeleton";
import { useToast } from "@/hooks/use-toast";
import { ConfidenceBar, Panel, StatusPill } from "@/components/shell";
import { errMsg, fmtMoney, fmtTime, label, pct, statusTone } from "@/lib/ops";
import { cn } from "@/lib/utils";

const POLL = 1200;

function idemKey(resolutionId: string) {
  const k = `bankops:exec-key:${resolutionId}`;
  try {
    const existing = localStorage.getItem(k);
    if (existing) return existing;
    const fresh = crypto.randomUUID();
    localStorage.setItem(k, fresh);
    return fresh;
  } catch {
    return `exec-${resolutionId}`;
  }
}

export default function CasePage() {
  const { paymentId = "" } = useParams<{ paymentId: string }>();
  const qc = useQueryClient();
  const { toast } = useToast();
  const [comment, setComment] = useState("");

  const pay = useGetPayment(paymentId, { query: { enabled: !!paymentId, refetchInterval: POLL, queryKey: getGetPaymentQueryKey(paymentId) } });
  const invId = pay.data?.investigation_id ?? "";
  const inv = useGetInvestigation(invId, { query: { enabled: !!invId, refetchInterval: POLL, queryKey: getGetInvestigationQueryKey(invId) } });
  const tl = useGetTimeline(invId, { query: { enabled: !!invId, refetchInterval: POLL, queryKey: getGetTimelineQueryKey(invId) } });
  const audit = useGetAudit(invId, { query: { enabled: !!invId, refetchInterval: POLL, queryKey: getGetAuditQueryKey(invId) } });

  const start = useStartInvestigation();
  const approve = useApproveResolution();
  const execute = useExecuteResolution();

  const refreshAll = (id = invId) => {
    qc.invalidateQueries({ queryKey: getGetPaymentQueryKey(paymentId) });
    qc.invalidateQueries({ queryKey: getListPaymentsQueryKey() });
    qc.invalidateQueries({ queryKey: getGetDashboardQueryKey() });
    if (id) {
      qc.invalidateQueries({ queryKey: getGetInvestigationQueryKey(id) });
      qc.invalidateQueries({ queryKey: getGetTimelineQueryKey(id) });
      qc.invalidateQueries({ queryKey: getGetAuditQueryKey(id) });
    }
  };

  if (pay.isLoading) return <div className="space-y-4"><Skeleton className="h-24" /><div className="grid gap-4 lg:grid-cols-3"><Skeleton className="h-80" /><Skeleton className="h-80" /><Skeleton className="h-80" /></div></div>;
  if (pay.isError || !pay.data) return (
    <div className="mx-auto max-w-md rounded-md border border-border bg-card p-8 text-center">
      <AlertTriangle className="mx-auto h-6 w-6 text-destructive" />
      <h1 className="mt-3 font-semibold">Case could not be loaded</h1>
      <p className="mt-1 text-sm text-muted-foreground">{errMsg(pay.error)}</p>
      <div className="mt-4 flex justify-center gap-2">
        <Button variant="outline" size="sm" onClick={() => pay.refetch()} data-testid="button-retry">Retry</Button>
        <Link href="/" className="inline-flex h-8 items-center rounded-md bg-primary px-3 text-sm text-primary-foreground" data-testid="link-back">Back to queue</Link>
      </div>
    </div>
  );

  const p = pay.data;
  const i = inv.data;
  const rc = i?.root_cause;
  const res = i?.resolution;
  const iStatus = (i?.status ?? p.status ?? "").toUpperCase();
  const appr = (i?.approval_status ?? "").toUpperCase();
  const resStatus = (res?.status ?? "").toUpperCase();
  const executed = iStatus === "RESOLVED";
  const failed = iStatus === "FAILED";
  const escalated = iStatus === "ESCALATED";
  const rejected = iStatus === "REJECTED" || appr === "REJECTED" || resStatus === "REJECTED";
  const approved = !executed && (iStatus === "APPROVED" || appr === "APPROVED" || resStatus === "APPROVED");
  const awaiting = !!res && iStatus === "AWAITING_APPROVAL";
  const running = iStatus === "INVESTIGATING" || iStatus === "OPEN" && !!i;
  const runs = tl.data ?? i?.agent_runs ?? [];
  const events = audit.data ?? i?.audit_events ?? [];

  const decide = (ok: boolean) => {
    if (!res) return;
    if (!ok && !comment.trim()) { toast({ variant: "destructive", title: "Comment required", description: "Explain why you are rejecting this recommendation." }); return; }
    approve.mutate({ id: res.id, data: { approved: ok, comment: comment.trim() } }, {
      onSuccess: () => { setComment(""); refreshAll(); toast({ title: ok ? "Recommendation approved" : "Recommendation rejected", description: ok ? "Execution is now available. Nothing has run yet." : "Case will not execute. Logged to audit." }); },
      onError: (e) => toast({ variant: "destructive", title: "Decision not recorded", description: errMsg(e) }),
    });
  };

  return (
    <div className="space-y-5">
      <Link href="/" className="inline-flex items-center gap-1.5 text-xs text-muted-foreground hover:text-foreground" data-testid="link-back-queue"><ArrowLeft className="h-3.5 w-3.5" />Exception queue</Link>

      <section className="rise grid gap-4 rounded-md border border-card-border bg-card p-4 shadow-sm md:grid-cols-[1.4fr_repeat(4,1fr)]" data-testid="panel-summary">
        <div>
          <p className="font-mono text-[11px] uppercase tracking-widest text-muted-foreground">Case {p.id}</p>
          <h1 className="mt-0.5 text-xl font-semibold tracking-tight" data-testid="text-customer">{p.customer_name}</h1>
          <div className="mt-1.5 flex flex-wrap gap-1.5">
            <StatusPill tone={statusTone(i?.status ?? p.status)} live={running} testId="status-case">{label(i?.status ?? p.status)}</StatusPill>
            <StatusPill tone={p.priority?.toLowerCase().includes("high") ? "warn" : "neutral"}>{label(p.priority)} priority</StatusPill>
          </div>
        </div>
        {[
          ["Amount", fmtMoney(p.amount, p.currency)],
          ["ACH / Return", `${p.ach_type} · ${p.return_code}`],
          ["Account", `${p.account_id.slice(0, 4)}… ••••${p.account_last4}`],
          ["Received", fmtTime(p.created_at)],
        ].map(([k, v]) => (
          <div key={k}><p className="text-[11px] text-muted-foreground">{k}</p><p className="mt-0.5 font-mono text-sm font-medium tnum" data-testid={`text-${k.toLowerCase().split(" ")[0]}`}>{v}</p></div>
        ))}
        <p className="text-xs text-muted-foreground md:col-span-5"><span className="font-mono font-semibold text-foreground">{p.return_code}</span> {p.return_description}</p>
      </section>

      {!i && !invId && (
        <div className="rise flex flex-wrap items-center gap-4 rounded-md border border-dashed border-primary/40 bg-card p-5">
          <div className="flex-1">
            <h2 className="font-semibold">No investigation yet</h2>
            <p className="text-sm text-muted-foreground">Start one to dispatch the evidence, root-cause and policy agents. They will stop and wait for your approval.</p>
          </div>
          <Button data-testid="button-investigate" disabled={start.isPending} onClick={() => start.mutate({ data: { payment_id: p.id } }, {
            onSuccess: (r) => { refreshAll(r.id); toast({ title: "Investigation started" }); },
            onError: (e) => toast({ variant: "destructive", title: "Could not start", description: errMsg(e) }),
          })}>{start.isPending ? <Loader2 className="h-4 w-4 animate-spin" /> : <PlayCircle className="h-4 w-4" />}Investigate</Button>
        </div>
      )}
      {invId && inv.isError && (
        <div className="flex items-center gap-3 rounded-md border border-destructive/30 bg-destructive/5 p-3 text-sm">
          <AlertTriangle className="h-4 w-4 text-destructive" />Investigation failed to load: {errMsg(inv.error)}
          <Button size="sm" variant="outline" className="ml-auto" onClick={() => inv.refetch()} data-testid="button-retry-investigation">Retry</Button>
        </div>
      )}
      {(failed || i?.error) && !executed && (
        <div className="flex items-start gap-3 rounded-md border border-destructive/30 bg-destructive/5 p-4 text-sm" data-testid="status-failed">
          <AlertTriangle className="mt-0.5 h-4 w-4 text-destructive" />
          <div className="flex-1"><p className="font-semibold">Investigation failed</p><p className="text-muted-foreground">{i?.error ?? "An agent did not complete. No action was taken."}</p></div>
          {failed && <Button size="sm" variant="outline" data-testid="button-retry-investigation-run" disabled={start.isPending} onClick={() => start.mutate({ data: { payment_id: p.id } }, {
            onSuccess: (r) => { refreshAll(r.id); toast({ title: "Investigation restarted" }); },
            onError: (e) => toast({ variant: "destructive", title: "Retry failed", description: errMsg(e) }),
          })}>{start.isPending ? <Loader2 className="h-4 w-4 animate-spin" /> : <PlayCircle className="h-4 w-4" />}Retry investigation</Button>}
        </div>
      )}
      {escalated && (
        <div className="flex items-start gap-3 rounded-md border border-[hsl(24_85%_50%/0.35)] bg-[hsl(24_85%_50%/0.07)] p-4 text-sm" data-testid="status-escalated">
          <ShieldAlert className="mt-0.5 h-4 w-4 text-[hsl(20_80%_40%)]" />
          <div><p className="font-semibold">Escalated to specialist review</p><p className="text-muted-foreground">Policy or confidence thresholds were not met. Automated execution is blocked for this case.</p></div>
        </div>
      )}

      {invId && (
        <div className="grid gap-5 lg:grid-cols-2 xl:grid-cols-[300px_minmax(0,1fr)_340px] [&>*]:min-w-0">
          <Panel title="Agent timeline" kicker="Live" testId="panel-timeline" right={running && <StatusPill tone="info" live>Polling</StatusPill>}>
            {tl.isLoading && !runs.length ? <div className="space-y-3">{[0, 1, 2].map((k) => <Skeleton key={k} className="h-14" />)}</div> : runs.length === 0 ? (
              <p className="text-sm text-muted-foreground">Agents are being dispatched…</p>
            ) : (
              <ol className="relative space-y-4 before:absolute before:bottom-2 before:left-[5px] before:top-2 before:w-px before:bg-border">
                {runs.map((r) => {
                  const t = statusTone(r.status);
                  return (
                    <li key={r.id} className="rise relative pl-6" data-testid={`row-run-${r.id}`}>
                      <span className={cn("absolute left-0 top-1 h-[11px] w-[11px] rounded-full border-2 border-card", t === "ok" ? "bg-[hsl(158_48%_34%)]" : t === "danger" ? "bg-destructive" : t === "pause" ? "bg-accent" : "bg-primary", t === "info" && "pulse-dot text-primary")} />
                      <div className="flex items-baseline gap-2">
                        <span className="text-sm font-medium">{label(r.agent_name)}</span>
                        <span className="ml-auto font-mono text-[10px] text-muted-foreground">{r.duration_ms != null ? `${r.duration_ms} ms` : label(r.status)}</span>
                      </div>
                      <p className="mt-0.5 text-xs leading-relaxed text-muted-foreground">{r.summary}</p>
                      <p className="mt-0.5 font-mono text-[10px] text-muted-foreground/70">{fmtTime(r.started_at)}</p>
                    </li>
                  );
                })}
                {awaiting && (
                  <li className="rise relative pl-6" data-testid="row-run-pause">
                    <CirclePause className="absolute -left-[3px] top-0.5 h-[17px] w-[17px] rounded-full bg-card text-accent" />
                    <span className="text-sm font-semibold">Paused for human approval</span>
                    <p className="text-xs text-muted-foreground">Workflow halted. It will not continue on its own.</p>
                  </li>
                )}
              </ol>
            )}
          </Panel>

          <div className="space-y-5">
            <Panel title="Root cause" kicker="Explanation" testId="panel-root-cause">
              {!rc ? <div className="space-y-2"><Skeleton className="h-5 w-1/2" /><Skeleton className="h-16" /><p className="text-xs text-muted-foreground">{failed ? "Not available." : "Awaiting root-cause agent…"}</p></div> : (
                <div className="space-y-3">
                  <div className="flex flex-wrap items-center gap-3">
                    <h3 className="text-lg font-semibold" data-testid="text-classification">{label(rc.classification)}</h3>
                    <ConfidenceBar value={pct(rc.confidence)} />
                    {rc.requires_human_review && <StatusPill tone="pause">Human review required</StatusPill>}
                  </div>
                  <p className="text-sm leading-relaxed" data-testid="text-explanation">{rc.explanation}</p>
                  {rc.supporting_evidence.length > 0 && <div><p className="mb-1 font-mono text-[10px] uppercase tracking-widest text-muted-foreground">Supporting evidence</p><ul className="space-y-1 text-xs">{rc.supporting_evidence.map((s, k) => <li key={k} className="flex gap-2"><Check className="mt-0.5 h-3 w-3 shrink-0 text-[hsl(158_48%_34%)]" />{s}</li>)}</ul></div>}
                  {rc.alternative_causes.length > 0 && <div><p className="mb-1 font-mono text-[10px] uppercase tracking-widest text-muted-foreground">Alternatives considered</p><ul className="space-y-1 text-xs text-muted-foreground">{rc.alternative_causes.map((s, k) => <li key={k} className="border-l-2 border-border pl-2">{s}</li>)}</ul></div>}
                </div>
              )}
            </Panel>

            <Panel title="Evidence" kicker={`${i?.evidence.length ?? 0} items`} testId="panel-evidence">
              {!i?.evidence.length ? <p className="text-sm text-muted-foreground">Evidence will appear as agents collect it.</p> : (
                <div className="-mx-4 overflow-x-auto">
                  <table className="w-full text-xs">
                    <tbody>
                      {i.evidence.map((e, k) => (
                        <tr key={k} className="border-b border-border/60 last:border-0" data-testid={`row-evidence-${k}`}>
                          <td className="px-4 py-2 font-medium">{e.label}</td>
                          <td className="px-2 py-2 font-mono">{e.value}</td>
                          <td className="px-2 py-2 text-muted-foreground">{e.source}</td>
                          <td className="whitespace-nowrap px-4 py-2 text-right font-mono text-[10px] text-muted-foreground">{fmtTime(e.timestamp)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </Panel>
          </div>

          <div className="space-y-5">
            <Panel title="Recommendation" kicker="Decision" testId="panel-recommendation" className={cn(awaiting && "ring-2 ring-accent/60")}>
              {!res ? <div className="space-y-2"><Skeleton className="h-6 w-2/3" /><Skeleton className="h-12" /><p className="text-xs text-muted-foreground">Recommendation not ready.</p></div> : (
                <div className="space-y-4">
                  <div>
                    <div className="flex items-center gap-2"><h3 className="text-base font-semibold" data-testid="text-action">{label(res.action)}</h3><StatusPill tone={statusTone(res.status)} testId="status-resolution">{label(res.status)}</StatusPill></div>
                    <p className="mt-1 text-sm text-muted-foreground">{res.rationale}</p>
                  </div>
                  <div className="rounded-sm border border-border bg-muted/40 p-3">
                    <div className="mb-2 flex items-center gap-2 text-xs font-medium">
                      {res.policy_check.allowed ? <ShieldCheck className="h-4 w-4 text-[hsl(158_48%_34%)]" /> : <ShieldAlert className="h-4 w-4 text-destructive" />}
                      Policy {res.policy_check.allowed ? "permits action" : "blocks action"} · retry {res.policy_check.retry_allowed ? "allowed" : "not allowed"}
                    </div>
                    <ul className="space-y-1 text-xs">{res.policy_check.reasons.map((r, k) => <li key={k} className="flex gap-1.5"><span className="text-muted-foreground">—</span>{r}</li>)}</ul>
                    {res.policy_check.rules_checked.length > 0 && <div className="mt-2 flex flex-wrap gap-1">{res.policy_check.rules_checked.map((r) => <span key={r} className="rounded-sm bg-card px-1.5 py-0.5 font-mono text-[10px] text-muted-foreground">{r}</span>)}</div>}
                  </div>

                  {awaiting && (
                    <div className="space-y-2 border-t border-border pt-3" data-testid="panel-approval">
                      <p className="flex items-center gap-1.5 text-xs font-semibold text-[hsl(32_80%_30%)]"><CirclePause className="h-4 w-4" />Awaiting your approval. Nothing executes automatically.</p>
                      <Textarea data-testid="input-comment" value={comment} maxLength={2000} onChange={(e) => setComment(e.target.value)} placeholder="Analyst comment (required to reject)" rows={3} />
                      <div className="flex gap-2">
                        <Button className="flex-1" data-testid="button-approve" disabled={approve.isPending} onClick={() => decide(true)}>{approve.isPending ? <Loader2 className="h-4 w-4 animate-spin" /> : <Check className="h-4 w-4" />}Approve</Button>
                        <Button className="flex-1" variant="outline" data-testid="button-reject" disabled={approve.isPending} onClick={() => decide(false)}><X className="h-4 w-4" />Reject</Button>
                      </div>
                    </div>
                  )}
                  {res.approved_by && <p className="text-xs text-muted-foreground" data-testid="text-approved-by">{rejected ? "Rejected" : "Approved"} by <span className="font-medium text-foreground">{res.approved_by}</span>{res.analyst_comment ? `: "${res.analyst_comment}"` : ""}</p>}
                  {approved && !executed && (
                    <div className="space-y-2 border-t border-border pt-3">
                      <p className="text-xs text-muted-foreground">Approved. Execution is a separate, deliberate step. This is a simulation; no funds move.</p>
                      <Button className="w-full bg-accent text-accent-foreground hover:bg-accent/90" data-testid="button-execute" disabled={execute.isPending || !res.policy_check.allowed}
                        onClick={() => execute.mutate({ id: res.id, data: { idempotency_key: idemKey(res.id) } }, {
                          onSuccess: () => { refreshAll(); toast({ title: "Simulated execution complete", description: "Recorded in the audit trail." }); },
                          onError: (e) => toast({ variant: "destructive", title: "Execution failed", description: errMsg(e) }),
                        })}>{execute.isPending ? <Loader2 className="h-4 w-4 animate-spin" /> : <PlayCircle className="h-4 w-4" />}Execute (simulated)</Button>
                    </div>
                  )}
                  {executed && <div className="rounded-sm border border-[hsl(158_48%_34%/0.3)] bg-[hsl(158_48%_34%/0.08)] p-3 text-xs" data-testid="status-executed"><p className="font-semibold text-[hsl(158_55%_24%)]">Resolved via simulated execution</p>{i?.audit_summary && <p className="mt-1 text-muted-foreground">{i.audit_summary}</p>}</div>}
                  {rejected && <div className="rounded-sm border border-destructive/30 bg-destructive/5 p-3 text-xs" data-testid="status-rejected"><p className="font-semibold text-destructive">Recommendation rejected</p><p className="mt-1 text-muted-foreground">No action will be executed. Case remains with operations.</p></div>}
                </div>
              )}
            </Panel>

            <Panel title="Audit trail" kicker="Append-only" testId="panel-audit" right={<span className="font-mono text-[10px] text-muted-foreground">{events.length} events</span>}>
              {audit.isError ? <p className="text-sm text-destructive">Audit unavailable: {errMsg(audit.error)}</p> : events.length === 0 ? <p className="text-sm text-muted-foreground">No events recorded yet.</p> : (
                <ol className="max-h-[420px] space-y-2.5 overflow-y-auto pr-1">
                  {events.map((e, k) => (
                    <li key={e.id} className="rise border-l-2 border-primary/30 pl-3" data-testid={`row-audit-${e.id}`}>
                      <div className="flex items-baseline gap-2 font-mono text-[10px] text-muted-foreground"><span>#{String(k + 1).padStart(3, "0")}</span><span className="font-semibold uppercase text-primary">{e.event_type}</span><span className="ml-auto">{fmtTime(e.created_at)}</span></div>
                      <p className="text-xs">{e.message}</p>
                      <p className="text-[10px] text-muted-foreground">by {e.actor}</p>
                    </li>
                  ))}
                </ol>
              )}
            </Panel>
          </div>
        </div>
      )}
    </div>
  );
}
