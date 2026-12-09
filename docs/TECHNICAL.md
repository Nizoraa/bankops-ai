# BankOps AI: technical reference

> Product overview, users and a guide to reading the codebase: see the [main README](../README.md). This document covers the implementation details.

An AI-assisted ACH exception operations **portfolio project**. All customers, accounts, payments, flags, transactions and outcomes are synthetic. **There are no bank connectors, real payment rails, email senders or money-moving integrations.**

## Start here: a guided demo

1. Open **BankOps AI** in Preview. Keep the amber “Demo environment, synthetic data” banner in view.
2. Select the **Insufficient available funds** demo (`PAY-10482`), then **Start investigation** if it has not run already.
3. Watch the agent timeline. The $2,500 ACH debit has a $4,300 ledger balance, but a $2,500 pending hold leaves only $1,800 available. Expect `INSUFFICIENT_FUNDS` and `CUSTOMER_NOTIFICATION`, **not a retry**.
4. Read the evidence and policy reasons. Enter an analyst comment, then **Approve** or **Reject**. Approval does not execute anything.
5. After approval, select **Execute (simulated)**. Notification is only recorded as a simulation; no email is sent. The case becomes `RESOLVED`, with approval and execution in the audit trail.
6. Open **Risk restriction** (`PAY-10491`). This $8,200 ACH credit is blocked by a restriction. Expect `ESCALATED`; approval and execution cannot override the restriction.
7. Open **Safe processor retry** (`PAY-10503`). The mock processor confirms a timeout, no settlement, a unique reference and no prior retries. Expect `RETRY_PAYMENT`. Approve it, then execute the simulation and inspect the audit trail.

Cases persist after reload. A previously investigated demo opens at its current state. Use **Reset demo** in the dashboard header to cancel running investigations and restore all 15 payments to `OPEN`, so the scenarios can be replayed. Failed investigations can be retried without discarding their audit history.

## Architecture

```text
React + TypeScript operations dashboard
              │ HTTP /api/v1
              ▼
Python FastAPI modular monolith ── Pydantic boundary contracts
  ├─ Mock banking API ──────────── SQLAlchemy ── PostgreSQL
  ├─ Application-owned audit, approvals and execution services
  ├─ Deterministic policy engine
  └─ LangGraph StateGraph supervisor
       Investigation → Payment Intelligence → Risk & Policy
          → Root Cause → Resolution → Audit → human approval pause
              │
              └─ Read-only BankingTools → mock API (ASGI transport)
```

The frontend and backend belong to one product and can publish together. Development uses the existing separate frontend and API services for hot reload; these are not independently deployed agents or microservices. For a single-process production launch, FastAPI can also serve the compiled React assets and SPA routes. Swagger documentation is at **`/docs`**, with the complete runtime specification at `/openapi.json`.

### Agent contracts and responsibilities

Each specialist has its own module in `artifacts/api-server/bankops/agents/`. Shared state is `InvestigationState`. Every specialist output is a Pydantic model carrying a `kind` and `schema_version`. Stored outputs are validated by shape when read back, so cases created by older versions still render.

Each piece of information has **one owning agent**. The LLM agents receive only the inputs their job needs, each has its own system prompt, and none restates another agent's content. A test fails if any sentence of eight or more words appears in more than one agent's output.

| Agent | Output contract (`kind`) | Owns |
|---|---|---|
| Payment Orchestrator | `OrchestratorOutput` (`orchestrator_status`) | The workflow: runs LangGraph, records lifecycle, handles failures, pauses for human approval. It cannot grant financial permissions. |
| Investigation | `InvestigationOutput` (`investigation_facts`) | **Facts.** Model-selected, allowlisted read-only tool calls. Mandatory evidence reads ensure payment, payment status, customer, account, balances and history are all present. Source paths and retrieval times come from code, not the model. |
| Payment Intelligence | `IntelligenceOutput` (`return_code_reference`) | **Return-code meaning.** A static, reviewable reference-table lookup (not AI, not RAG). |
| Risk & Policy | `RiskOutput` (`risk_policy`) | **Rules.** Retrieves risk signals. Plain-code policy produces the pass/fail checklist, a specific reason code for each failure (for example `SETTLEMENT_UNKNOWN`, `TIMEOUT_UNVERIFIED`, `RISK_FRAUD_SIGNAL`), an informational handling rule for the return code, informational notes, and the permitted action. |
| Root Cause | `RootCauseOutput` (`root_cause_diagnosis`) | **Diagnosis.** Classification, confidence, a one-sentence diagnosis, deciding evidence (by evidence ID), causes ruled out, and open questions. Confidence is a model assessment, not a calibrated probability. For R01 it never treats today's balance as the balance at presentment. |
| Resolution | `ResolutionOutput` (`resolution_action_plan`) | **Action plan.** Must return exactly the policy-permitted action (a mismatch fails closed). Numbered steps with owners, outcomes if approved or rejected, and what would change the recommendation. |
| Audit | `AuditOutput` (`audit_record`) | **Record.** A chronological narrative of who did what. It cannot write, change or erase the underlying audit events. |

`InvestigationState` includes investigation/payment identifiers, payment/account data, transaction history, payment intelligence, risk assessment, root cause, recommendation, approval status, execution result, audit events and current status. State snapshots and agent inputs/outputs are persisted in JSONB. Durable audit records are held separately and returned with each case.

### AI integration

Uses Replit AI Integrations through the official OpenAI Python SDK (`gpt-5.4-mini`) with the managed base URL and credential injected by Replit. No personal API key is needed. Usage is billed to Replit credits. Structured outputs are parsed and validated by Pydantic. The SDK retries transient failures with backoff; global model concurrency is bounded to three and investigation concurrency to two. Requests have a finite timeout. Failed or refused AI output produces a visible `FAILED` case and no permission to execute; no fabricated fallback findings are substituted.

### Deterministic policy and autonomy

Rules are maintained in plain code (`policy.py`) and listed as reference records in `policy_rules`. The database rows document the rules; modifying them does not dynamically change the executable policy.

- Active restriction, fraud or compliance flags block remediation. No override endpoint exists.
- R01 permits customer notification only; ledger balance does not substitute for available funds.
- Retry is permitted only for a verified processor timeout with `NOT_SETTLED`, a unique reference, zero prior retries, an active account, sufficient available funds for debits, and no blocking risk signals.
- Closed/invalid accounts, stopped payments, unauthorized returns and duplicate references cannot be retried unchanged.
- Data retrieval, code interpretation, diagnosis and recommendation are autonomous.
- Every available simulated execution requires **two separate human actions**: approval and execution.
- The API derives approver identity from the fixed demo analyst session, **Morgan Chen**. An identity supplied in an approval body is rejected.
- Rejected cases are terminal. Restricted/authorization/uncertain cases end in escalation. Investigations pause at awaiting approval, then end in resolved/rejected/escalated/failed as applicable.
- Reversal is not implemented or exposed; no agent can request or carry one out.
- Policy is re-evaluated at approval **and** execution using current mock banking records.

### Idempotency and audit integrity

`POST /api/v1/resolutions/{id}/execute` requires an `idempotency_key`. A PostgreSQL row lock serializes competing calls to the same resolution; status, key, simulated outcome and audit event commit in one transaction. Repeating the original key returns the same result without another execution event. Another key for an already executed resolution returns 409. Keys are unique across resolutions.

Application code appends audit events for investigation creation, state changes, agent start/completion/failure, policy decisions, human decisions and execution. During a case's lifetime there is no update/delete audit API, and SQLAlchemy model guards reject ORM updates/deletes to audit events. The explicitly confirmed **Reset demo** operation is the one intentional exception: it clears all demo case history so scenarios can be replayed. This is application-level append-only enforcement between resets, **not a tamper-proof external ledger or a claim that a database administrator cannot edit data**.

On restart, interrupted running investigations are marked `FAILED` with a recovery event, never automatically executed. This demo uses in-process background work, not a durable distributed job queue.

## Data model

PostgreSQL via SQLAlchemy:

`customers`, `accounts`, `payments`, `transactions`, `risk_signals`, `investigations`, `agent_runs`, `findings`, `resolutions`, `approvals`, `audit_events`, `policy_rules`.

Startup idempotently seeds 10 synthetic customers/accounts, five history entries per account, three risk signals, 15 payment exceptions and the policy reference. Monetary amounts use SQL numeric columns. Only last-four account identifiers are stored and shown.

## API

Mock banking and operations endpoints under `/api/v1`:

- `GET /payments`, `GET /payments/{id}`, `GET /payments/{id}/status`
- `GET /accounts/{id}`, `GET /accounts/{id}/balance`
- `GET /accounts/{id}/transactions`, `GET /accounts/{id}/risk-signals`
- `GET /accounts/{id}/customer`
- `GET /dashboard`
- `POST /demo/reset` with `{"confirm":true}` after confirming in the dashboard. Cancels active and queued investigations, deletes every investigation, run, finding, resolution, approval and audit event, then restores the original seeded payment details and sets every payment to `OPEN`. It preserves synthetic customers, accounts, transactions and risk signals. A reset generation prevents any late model response from writing into the fresh demo.
- `POST /investigations` with `{"payment_id":"PAY-10482"}`
- `POST /investigations/batch` to investigate all open cases
- `GET /investigations/{id}`, `/timeline`, `/audit`
- `POST /investigations/{id}/recommendations` to review a pending, policy-permitted recommendation
- `POST /resolutions/{id}/approve` with `{"approved":true,"comment":"Reviewed synthetic evidence"}`
- `POST /resolutions/{id}/execute` with `{"idempotency_key":"a-stable-unique-key"}`

Specialists retrieve banking information through allowlisted tool functions calling these mock endpoints using HTTPX's in-process ASGI transport. Specialist modules have no SQLAlchemy imports or database access; the orchestrator's surrounding application services own persistence. Up to two investigations run concurrently; the task registry includes individual runs and the batch coordinator. A short database-write lock coordinates reset with persistence and is never held across model calls.

## Run locally / in Replit

Requirements: Node.js/pnpm, Python 3.12 with `uv`, and PostgreSQL.

Environment:

- `DATABASE_URL`: managed PostgreSQL connection, supplied through Secrets.
- `AI_INTEGRATIONS_OPENAI_BASE_URL` and `AI_INTEGRATIONS_OPENAI_API_KEY`: provisioned by Replit AI Integrations; do not commit values.
- API `PORT` and frontend `PORT`/`BASE_PATH` are supplied by the Replit managed workflows.

From the repository root:

```sh
pnpm install
uv sync --frozen
# Prepare a NEW DEVELOPMENT database only:
uv run python artifacts/api-server/init_db.py
```

In Replit, run the configured **API Server** and **BankOps AI** workflows. Do not create duplicate servers.

Outside Replit, start these in separate terminals:

```sh
PORT=8080 uv run python artifacts/api-server/run.py
PORT=5173 BASE_PATH=/ pnpm --filter @workspace/bankops run dev
```

Development requires a same-origin reverse proxy routing `/api`, `/docs`, `/openapi.json` and `/redoc` to FastAPI, and other paths to Vite. Replit supplies that proxy.

For a single-process launch, compile the frontend, then run FastAPI:

```sh
PORT=5173 BASE_PATH=/ pnpm --filter @workspace/bankops run build
PORT=8080 uv run python artifacts/api-server/run.py
```

Open the FastAPI origin for the built dashboard and `/docs`. Apply schema changes explicitly in development; Replit Publish handles the managed production schema. Startup performs data seeding, **not schema migrations**.

Type/syntax checks:

```sh
pnpm --filter @workspace/bankops run typecheck
uv run python -m compileall -q artifacts/api-server/bankops
```

## Running tests

Run the backend regression suite with:

```sh
uv run pytest
```

Tests create a temporary, uniquely named PostgreSQL schema and drop it afterward; they do not use or reset the demo's live data. Agent model responses and tool selection are stubbed, so the test suite never calls the real LLM or incurs AI usage. Slow-model tests cover prompt cancellation of single and batch investigations, rejection of late writes, and two investigations running concurrently. `DATABASE_URL` must point to a PostgreSQL database where the test user can create and drop schemas.

## Deliberate demo limitations

This is not a production bank operations system. The analyst is fixed and shared, not authenticated; anyone with access to the demo can act as that demo analyst. Do not upload real banking/customer data or expose it as a real operations service. Production would require real identity/RBAC, authorization on every endpoint, durable jobs, institutional policy review, monitored connectors, calibrated model evaluations, immutable audit infrastructure and regulatory/security assessment. None of those are implied by this portfolio demo.
