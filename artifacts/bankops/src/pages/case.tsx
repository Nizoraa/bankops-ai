import { useRef, useState } from "react";
import { Link, useParams } from "wouter";
import { useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, ArrowLeft, Check, CirclePause, Loader2, PlayCircle, ShieldAlert, ShieldCheck, X } from "lucide-react";
import {
  type AgentOutput,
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

type PolicyReason = { code: string; message: string };
type CaseAgentRun = {
  id?: string;
  agent_name?: string;
  status?: string;
  output?: unknown;
  legacy_output?: boolean;
  summary?: string;
  duration_ms?: number | null;
  started_at?: string;
  completed_at?: string | null;
};

function arrayValues<T>(value: unknown): T[] {
  return Array.isArray(value) ? value.filter((item) => item != null) as T[] : [];
}

function objectValues<T extends object>(value: unknown): T[] {
  return arrayValues<unknown>(value).filter(
    (item): item is T => typeof item === "object" && item !== null,
  );
}

function stringValues(value: unknown): string[] {
  return arrayValues<unknown>(value).filter((item): item is string => typeof item === "string");
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isSupportedAgentOutput(output: unknown): output is AgentOutput {
  if (!isRecord(output)) return false;
  return [
    "orchestrator_status",
    "investigation_facts",
    "return_code_reference",
    "risk_policy",
    "root_cause_diagnosis",
    "resolution_action_plan",
    "audit_record",
  ].includes(String(output.kind));
}

function mergeRunSources(investigationRuns: unknown, timelineRuns: unknown): CaseAgentRun[] {
  const merged = new Map<string, CaseAgentRun>();
  for (const run of [
    ...objectValues<CaseAgentRun>(investigationRuns),
    ...objectValues<CaseAgentRun>(timelineRuns),
  ]) {
    const key = run.id ?? `${run.agent_name ?? "agent"}:${run.started_at ?? "unknown"}`;
    const previous = merged.get(key);
    const next = { ...previous, ...run };
    if (!isSupportedAgentOutput(run.output) && isSupportedAgentOutput(previous?.output)) {
      next.output = previous.output;
      next.legacy_output = false;
    }
    merged.set(key, next);
  }
  return [...merged.values()];
}

function preserveStructuredOutputs(
  runs: CaseAgentRun[],
  cache: Map<string, { revision: string; output: AgentOutput }>,
): CaseAgentRun[] {
  return runs.map((run) => {
    const key = run.id ?? `${run.agent_name ?? "agent"}:${run.started_at ?? "unknown"}`;
    const revision = [run.status, run.started_at, run.completed_at, run.summary].join("|");
    if (isSupportedAgentOutput(run.output)) {
      cache.set(key, { revision, output: run.output });
      return run;
    }
    const cached = cache.get(key);
    if (cached?.revision === revision) {
      return { ...run, output: cached.output, legacy_output: false };
    }
    if (cached) cache.delete(key);
    return run;
  });
}

function EvidenceRefs({ ids }: { ids?: unknown }) {
  const safeIds = stringValues(ids);
  if (!safeIds.length) return <span className="text-muted-foreground">No evidence references supplied.</span>;
  return <span className="flex flex-wrap gap-1.5">{safeIds.map((id) => (
    <a key={id} href={`#evidence-${id}`} className="rounded-sm bg-muted px-1.5 py-0.5 font-mono text-[10px] text-primary hover:underline">{id}</a>
  ))}</span>;
}

function AgentOutputDetails({ output, showPolicyReasons }: {
  output: AgentOutput;
  showPolicyReasons: boolean;
}) {
  const policyReasons = output.kind === "risk_policy"
    ? objectValues<PolicyReason>(output.policy_check?.reasons)
    : [];
  const reasonByCode = new Map(policyReasons.map((reason) => [reason.code, reason.message]));

  return (
    <details className="mt-2 rounded-sm border border-border/70 bg-muted/20 px-2.5 py-2 text-xs">
      <summary className="cursor-pointer font-medium text-foreground">Structured details</summary>
      <div className="mt-2 space-y-2.5">
        {output.kind === "orchestrator_status" && (
          <dl className="space-y-1.5">
            <div><dt className="inline font-medium">Workflow state: </dt><dd className="inline">{label(output.current_status)}</dd></div>
            <div><dt className="inline font-medium">Approval state: </dt><dd className="inline">{label(output.approval_status)}</dd></div>
          </dl>
        )}
        {output.kind === "investigation_facts" && (
          <div>
            <p className="mb-1 text-muted-foreground">Collected facts are listed in the Evidence panel.</p>
            <ul className="space-y-1">
              {objectValues<{id?: string; label?: string}>(output.evidence).map((fact, index) => (
                <li key={fact.id ?? index}><a href={`#evidence-${fact.id ?? ""}`} className="font-mono text-primary hover:underline">{fact.id ?? "Legacy evidence"}</a><span className="ml-2">{fact.label ?? "Unlabeled fact"}</span></li>
              ))}
            </ul>
          </div>
        )}
        {output.kind === "return_code_reference" && (
          <dl className="space-y-1.5">
            <div><dt className="inline font-medium">Lookup type: </dt><dd className="inline font-mono">{output.lookup_type}</dd></div>
            <div><dt className="inline font-medium">Definition: </dt><dd className="inline">{output.definition}</dd></div>
            <div><dt className="inline font-medium">Standard handling: </dt><dd className="inline">{output.standard_handling}</dd></div>
          </dl>
        )}
        {output.kind === "risk_policy" && (
          <div className="space-y-1.5">
            <p className="font-medium">Deterministic policy checklist</p>
            {output.policy_check?.handling_rule && (
              <div className="rounded-sm border border-border/60 bg-background/50 px-2 py-1.5" data-testid="agent-handling-rule">
                <p className="font-medium">Handling rule</p>
                <p className="text-muted-foreground">{output.policy_check.handling_rule.code}: {output.policy_check.handling_rule.rule_text}</p>
                <p className="text-muted-foreground">Action: {label(output.policy_check.handling_rule.action)}</p>
              </div>
            )}
            {stringValues(output.policy_check?.informational_notes).map((note, index) => (
              <p key={`${note}-${index}`} className="rounded-sm border border-border/60 px-2 py-1.5 text-muted-foreground" data-testid="agent-policy-note">
                <span className="font-medium text-foreground">Informational note: </span>{note}
              </p>
            ))}
            <div className="text-muted-foreground">Signal source: <EvidenceRefs ids={output.signal_evidence_ids} /></div>
            {objectValues<{code?: string; passed?: boolean; reason_code?: string | null}>(output.policy_check?.checks).map((check, index) => (
              <div key={check.code ?? index} className="rounded-sm border border-border/60 px-2 py-1.5">
                <div className="flex items-center gap-2">
                  <span className={cn("font-mono text-[10px] font-semibold", check.passed ? "text-[hsl(158_48%_34%)]" : "text-destructive")}>{check.passed ? "PASS" : "FAIL"}</span>
                  <span>{check.code ?? "Unknown check"}</span>
                  {!check.passed && check.reason_code && <span className="font-mono text-[10px] text-muted-foreground">({check.reason_code})</span>}
                </div>
                {!check.passed && showPolicyReasons && check.reason_code && reasonByCode.has(check.reason_code) && (
                  <p className="mt-1 text-muted-foreground">{reasonByCode.get(check.reason_code)}</p>
                )}
              </div>
            ))}
          </div>
        )}
        {output.kind === "root_cause_diagnosis" && (
          <>
            <div>
              <p className="mb-1 font-medium">Ruled out</p>
              {objectValues<{cause?: string; reason?: string}>(output.ruled_out).length ? <ul className="space-y-1">{objectValues<{cause?: string; reason?: string}>(output.ruled_out).map((item, index) => <li key={`${item.cause ?? "alternative"}-${index}`}><span className="font-medium">{item.cause ?? "Alternative"}:</span> {item.reason ?? "No reason supplied."}</li>)}</ul> : <p className="text-muted-foreground">No alternatives were ruled out.</p>}
            </div>
            <div>
              <p className="mb-1 font-medium">Open questions</p>
              {stringValues(output.open_questions).length ? <ul className="list-disc space-y-1 pl-4">{stringValues(output.open_questions).map((question, index) => <li key={`${question}-${index}`}>{question}</li>)}</ul> : <p className="text-muted-foreground">No open questions.</p>}
            </div>
          </>
        )}
        {output.kind === "resolution_action_plan" && (
          <>
            <div>
              <p className="mb-1 font-medium">Next steps</p>
              <ol className="space-y-1.5">
                {objectValues<{number?: number; owner?: string; task?: string}>(output.next_steps).map((step, index) => <li key={step.number ?? index} className="grid grid-cols-[1.25rem_minmax(0,1fr)] gap-1"><span className="font-mono text-muted-foreground">{step.number ?? index + 1}.</span><span><strong>{step.owner ?? "Unassigned"}:</strong> {step.task ?? "No task supplied."}</span></li>)}
              </ol>
            </div>
            <div><p className="font-medium">If approved</p><p className="text-muted-foreground">{output.if_approved}</p></div>
            <div><p className="font-medium">If rejected</p><p className="text-muted-foreground">{output.if_rejected}</p></div>
            <div>
              <p className="mb-1 font-medium">What could change the recommendation</p>
              {stringValues(output.recommendation_changes).length ? <ul className="list-disc space-y-1 pl-4">{stringValues(output.recommendation_changes).map((item, index) => <li key={`${item}-${index}`}>{item}</li>)}</ul> : <p className="text-muted-foreground">No change condition was identified.</p>}
            </div>
          </>
        )}
        {output.kind === "audit_record" && (
          <>
            <div>
              <p className="mb-1 font-medium">Chronology</p>
              <ol className="space-y-1">
                {objectValues<{order?: number; actor?: string; action?: string; state?: string}>(output.chronology).map((event, index) => <li key={event.order ?? index} className="grid grid-cols-[1.25rem_minmax(0,1fr)] gap-1"><span className="font-mono text-muted-foreground">{event.order ?? index + 1}.</span><span><strong>{event.actor ?? "Application"}:</strong> {event.action ?? "Event recorded"} <span className="text-muted-foreground">· {event.state ?? "Unknown state"}</span></span></li>)}
              </ol>
            </div>
            <p><span className="font-medium">Current state: </span>{label(output.current_state)}</p>
            <p><span className="font-medium">Execution: </span>{output.execution_status === "NOT_EXECUTED" ? "Nothing executed" : "Simulated execution recorded"}</p>
          </>
        )}
      </div>
    </details>
  );
}

function escalationNextStep(returnCode: string, reasons: PolicyReason[]) {
  const codes = new Set(reasons.map((reason) => reason.code));
  const actions: string[] = [];
  if (returnCode === "TIMEOUT" && (
    codes.has("SETTLEMENT_UNKNOWN") ||
    codes.has("SETTLEMENT_NOT_CONFIRMED") ||
    codes.has("TIMEOUT_UNVERIFIED")
  )) {
    actions.push("Confirm the original payment’s settlement status with the processor before deciding whether to retry. Do not retry while settlement or timeout verification is unresolved.");
  } else if (returnCode === "TIMEOUT" && codes.has("DUPLICATE_PAYMENT_REFERENCE")) {
    actions.push("Reconcile the payment reference with the processor before considering another attempt.");
  }
  if (returnCode === "R08") {
    actions.push("Honor the stop instruction and confirm its scope with the customer or originator. Do not retry.");
  } else if (returnCode === "R29") {
    actions.push("Ask the corporate customer to verify authorization; do not retry.");
  }
  const teams = [
    codes.has("RISK_FRAUD_SIGNAL") ? "fraud team" : "",
    codes.has("RISK_COMPLIANCE_SIGNAL") ? "compliance team" : "",
    codes.has("RISK_RESTRICTION_SIGNAL") || codes.has("ACCOUNT_NOT_ACTIVE") ? "risk team" : "",
  ].filter(Boolean);
  if (teams.length) {
    actions.push(`Route the case to the ${teams.join(" and ")} to review the listed signal(s). Do not approve or execute remediation while a block is active.`);
  }
  if (codes.has("RETRY_LIMIT_REACHED")) {
    actions.push("Review the prior retry history with operations; do not retry automatically.");
  }
  if (codes.has("INSUFFICIENT_AVAILABLE_BALANCE")) {
    actions.push("Confirm funds are available before considering another debit attempt.");
  }
  if (actions.length) return actions.join(" ");
  return "Review the listed policy findings with the appropriate operations or risk team before taking action.";
}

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
  const structuredRunCache = useRef(new Map<string, { revision: string; output: AgentOutput }>());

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
  const runs = preserveStructuredOutputs(
    mergeRunSources(i?.agent_runs, tl.data),
    structuredRunCache.current,
  );
  const riskRun = runs.find((run) => run.agent_name === "Risk & Policy Agent");
  const riskOutput = riskRun?.output;
  const policyCheck = isRecord(riskOutput) && riskOutput.kind === "risk_policy" && isRecord(riskOutput.policy_check)
    ? riskOutput.policy_check
    : undefined;
  const policyHandlingRule = isRecord(policyCheck?.handling_rule) ? policyCheck.handling_rule : undefined;
  const policyReasons = objectValues<PolicyReason>(policyCheck?.reasons);
  const policyChecks = objectValues<{passed?: boolean}>(policyCheck?.checks);
  const policyNotes = stringValues(policyCheck?.informational_notes);
  const evidence = objectValues<{id?: string; label?: string; value?: string; source?: string; timestamp?: string}>(i?.evidence);
  const events = objectValues<{id?: string; event_type?: string; actor?: string; message?: string; created_at?: string}>(audit.data ?? i?.audit_events);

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

      {i?.compatibility_notice && (
        <div role="status" className="flex items-start gap-3 rounded-md border border-[hsl(24_85%_50%/0.35)] bg-[hsl(24_85%_50%/0.07)] p-3 text-sm" data-testid="legacy-format-notice">
          <AlertTriangle className="mt-0.5 h-4 w-4 shrink-0 text-[hsl(20_80%_40%)]" />
          <p>{i.compatibility_notice}</p>
        </div>
      )}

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
          <div className="min-w-0 flex-1">
            <p className="font-semibold">Why this was escalated</p>
            <ul className="mt-2 space-y-1.5">
              {policyReasons.map((reason) => (
                <li key={reason.code} className="leading-relaxed">
                  <span className="mr-1 font-mono text-[10px] font-semibold">{reason.code}</span>
                  <span className="text-muted-foreground">{reason.message}</span>
                </li>
              ))}
            </ul>
            <p className="mt-2"><span className="font-semibold">Next step:</span> {escalationNextStep(p.return_code, policyReasons)}</p>
            <p className="mt-1 text-xs text-muted-foreground">Automated execution is blocked for this case.</p>
          </div>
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
                  const hasLegacyOutput = Boolean(
                    r.legacy_output || (r.output && !isSupportedAgentOutput(r.output))
                  );
                  return (
                    <li key={r.id} className="rise relative pl-6" data-testid={`row-run-${r.id}`}>
                      <span className={cn("absolute left-0 top-1 h-[11px] w-[11px] rounded-full border-2 border-card", t === "ok" ? "bg-[hsl(158_48%_34%)]" : t === "danger" ? "bg-destructive" : t === "pause" ? "bg-accent" : "bg-primary", t === "info" && "pulse-dot text-primary")} />
                      <div className="flex items-baseline gap-2">
                        <span className="text-sm font-medium">{label(r.agent_name)}</span>
                        <span className="ml-auto font-mono text-[10px] text-muted-foreground">{r.duration_ms != null ? `${r.duration_ms} ms` : label(r.status)}</span>
                      </div>
                      <p className="mt-0.5 text-xs leading-relaxed text-muted-foreground">{r.summary}</p>
                      {r.status === "COMPLETED" && isSupportedAgentOutput(r.output) && (
                        <AgentOutputDetails output={r.output} showPolicyReasons={!escalated} />
                      )}
                      {r.status === "COMPLETED" && hasLegacyOutput && (
                        <p className="mt-2 rounded-sm border border-border/70 bg-muted/20 px-2.5 py-2 text-xs text-muted-foreground" data-testid={`legacy-agent-output-${r.id ?? "unknown"}`}>
                          Structured details are unavailable for this agent version. The run summary above is retained.
                        </p>
                      )}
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
                  </div>
                  <p className="text-sm leading-relaxed" data-testid="text-explanation">{rc.diagnosis}</p>
                  <div><p className="mb-1 font-mono text-[10px] uppercase tracking-widest text-muted-foreground">Deciding evidence</p><EvidenceRefs ids={rc.deciding_evidence} /></div>
                </div>
              )}
            </Panel>

            <Panel title="Evidence" kicker={`${evidence.length} items`} testId="panel-evidence">
              {!evidence.length ? <p className="text-sm text-muted-foreground">Evidence will appear as agents collect it.</p> : (
                <div className="-mx-4 overflow-x-auto">
                  <table className="w-full text-xs">
                    <tbody>
                      {evidence.map((e, k) => (
                        <tr id={`evidence-${e.id ?? `legacy-${k}`}`} key={e.id ?? `legacy-${k}`} className="border-b border-border/60 last:border-0" data-testid={`row-evidence-${k}`}>
                          <td className="px-4 py-2 font-mono text-[10px] text-muted-foreground">{e.id ?? "—"}</td>
                          <td className="px-4 py-2 font-medium">{e.label ?? "Unlabeled evidence"}</td>
                          <td className="px-2 py-2 font-mono">{e.value ?? "—"}</td>
                          <td className="px-2 py-2 text-muted-foreground">{e.source ?? "Unknown source"}</td>
                          <td className="whitespace-nowrap px-4 py-2 text-right font-mono text-[10px] text-muted-foreground">{e.timestamp ? fmtTime(e.timestamp) : "—"}</td>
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
                    <p className="mt-1 text-xs text-muted-foreground">Owner assignments and decision outcomes are in the Resolution Agent details.</p>
                  </div>
                  <div className="rounded-sm border border-border bg-muted/40 p-3">
                    <div className="mb-2 flex items-center gap-2 text-xs font-medium">
                      {policyCheck?.allowed ? <ShieldCheck className="h-4 w-4 text-[hsl(158_48%_34%)]" /> : <ShieldAlert className="h-4 w-4 text-destructive" />}
                      Policy {policyCheck?.allowed ? "permits action" : "blocks action"} · retry {policyCheck?.retry_allowed ? "allowed" : "not allowed"}
                    </div>
                    <p className="text-xs text-muted-foreground">
                      {policyChecks.filter((check) => check.passed).length} checks passed · {policyChecks.filter((check) => !check.passed).length} failed
                    </p>
                    {policyHandlingRule && (
                      <p className="mt-2 text-xs" data-testid="summary-handling-rule">
                        <span className="font-semibold">Handling rule:</span> {String(policyHandlingRule.code ?? "")}: {String(policyHandlingRule.rule_text ?? "")}
                        {typeof policyHandlingRule.action === "string" && <> <span className="text-muted-foreground">Action: {label(policyHandlingRule.action)}</span></>}
                      </p>
                    )}
                    {policyNotes.map((note, index) => (
                      <p key={`${note}-${index}`} className="mt-1 text-xs text-muted-foreground" data-testid="summary-policy-note">
                        <span className="font-medium text-foreground">Informational note:</span> {note}
                      </p>
                    ))}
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
                      <Button className="w-full bg-accent text-accent-foreground hover:bg-accent/90" data-testid="button-execute" disabled={execute.isPending || !policyCheck?.allowed}
                        onClick={() => execute.mutate({ id: res.id, data: { idempotency_key: idemKey(res.id) } }, {
                          onSuccess: () => { refreshAll(); toast({ title: "Simulated execution complete", description: "Recorded in the audit trail." }); },
                          onError: (e) => toast({ variant: "destructive", title: "Execution failed", description: errMsg(e) }),
                        })}>{execute.isPending ? <Loader2 className="h-4 w-4 animate-spin" /> : <PlayCircle className="h-4 w-4" />}Execute (simulated)</Button>
                    </div>
                  )}
                  {executed && <div className="rounded-sm border border-[hsl(158_48%_34%/0.3)] bg-[hsl(158_48%_34%/0.08)] p-3 text-xs" data-testid="status-executed"><p className="font-semibold text-[hsl(158_55%_24%)]">Resolved via simulated execution</p><p className="mt-1 text-muted-foreground">No real funds moved.</p></div>}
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
