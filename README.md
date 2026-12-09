# BankOps AI

**An agentic payment-operations platform that investigates failed ACH payments, explains why they failed, and recommends a policy-compliant fix. It acts only after a human analyst approves.**

### ▶ [Try the live demo](https://bank-ops-ai.replit.app/)

Click **Reset demo** first, then open **PAY-10482** (routine fix), **PAY-10491** (blocked and escalated) and **PAY-10503** (safe retry). The demo is shared and public, so usage limits apply. See [section 4](#4-what-it-does-a-case-walkthrough) for what to look for.

> ⚠️ **Portfolio demo, synthetic data only.** No real customers, bank connections, payment rails or money movement. Every "execution" is a recorded simulation.

---

## Contents

1. [The problem](#1-the-problem)
2. [Who it's for](#2-who-its-for)
3. [How it helps](#3-how-it-helps)
4. [What it does: a case walkthrough](#4-what-it-does-a-case-walkthrough)
5. [How it works](#5-how-it-works)
6. [Key product decisions](#6-key-product-decisions)
7. [How to read this codebase](#7-how-to-read-this-codebase)
8. [What testing uncovered](#8-what-testing-uncovered)
9. [Running it](#9-running-it)
10. [Status, roadmap and limitations](#10-status-roadmap-and-limitations)

---

## 1. The problem

Banks process huge volumes of ACH payments, and a share of them fail or are returned. Each failure becomes an **exception** that someone in payment operations has to investigate by hand. That means pulling the payment record, decoding the return code, checking the customer's balances and holds, looking for fraud or compliance flags, deciding whether a retry is safe, carrying out the fix in another system, and documenting it all for audit.

The hard part isn't any single step. It's **coordinating evidence and actions across disconnected systems**, so the work stays slow, manual, inconsistent and error-prone. The riskiest mistakes, like retrying a payment that may already have settled, happen when that context is missing.

## 2. Who it's for

| Role | Who | What they need |
|---|---|---|
| **Primary user** | Payment Operations Analyst | Understand why a payment failed and what to do next, without digging through five systems |
| **Secondary user** | Operations Manager | A prioritised queue, consistent decisions and visibility into what needs a human |
| **Economic buyer** | Head of Payment Operations | Lower cost per exception and faster resolution, without added risk |
| **Control stakeholders** | Risk, Compliance, Internal Audit | Proof that every decision followed policy and that no AI acted without authorisation |

**Job to be done:** *"When a payment fails, help me understand why, what should happen next, and resolve it, without manually investigating multiple systems."*

## 3. How it helps

| For the analyst | For the operation | For risk and audit |
|---|---|---|
| The investigation is already done when the case is opened: evidence collected, return code interpreted, root cause diagnosed | One consistent, policy-driven path for each type of exception, instead of analyst-by-analyst judgment calls | Plain-code policy, not the AI, decides what is allowed. Fraud and compliance blocks can't be overridden |
| A numbered action plan with owners, plus what happens if the analyst approves or rejects | Cases the AI can't resolve safely are escalated with a specific reason and next step | Every agent run, policy decision, approval and execution is written to an append-only audit trail |
| Clear "why this was escalated" explanations | Investigations run concurrently; analysts spend their time on decisions, not data gathering | Approval and execution are separate deliberate steps, and execution can't run twice |

**Illustrative business case (hypothetical, not a measured result):** suppose a bank handles 100,000 exceptions a year at 15 minutes of manual investigation each, with a $45/hour fully loaded cost. If 60% of those cases are suitable for AI-assisted investigation and the AI halves the manual effort on them, that is about **$337,500 a year in analyst time**, before software and operating costs. A real figure needs the evaluation benchmark on the [roadmap](#10-status-roadmap-and-limitations).

## 4. What it does: a case walkthrough

**Case PAY-10482: a $2,500 ACH debit returned with code R01 (insufficient funds)**

1. **Queue.** The analyst sees the exception with its amount, return code, masked account and status.
2. **Investigate.** Six specialist agents run in sequence, and their progress shows live:
   - **Investigation** collects the facts: ledger balance $4,300, a **$2,500 pending hold**, so **$1,800 available**.
   - **Payment Intelligence** looks up R01: insufficient funds.
   - **Risk & Policy** runs the policy checklist: 4 passed, 0 failed. Handling rule: *notify the customer; do not retry automatically.*
   - **Root Cause** diagnoses `INSUFFICIENT_FUNDS` and lists the alternatives it ruled out.
   - **Resolution** proposes `CUSTOMER_NOTIFICATION`, with numbered steps.
   - **Audit** records who decided what, in order.
3. **Pause.** The workflow stops at **Awaiting approval**. Nothing happens automatically.
4. **Approve → Execute (simulated).** The analyst approves with a comment, then separately runs the simulated execution. The case becomes **Resolved**, and the audit trail shows every step.

**Three scenarios show the range of behaviour:**

| Scenario | What happens | Why it matters |
|---|---|---|
| `PAY-10482` R01 insufficient funds | Recommends customer notification, no retry → approve → simulated execution | The routine path is fast and explained |
| `PAY-10491` Account restriction | **Blocked and escalated** to the risk team; Approve is unavailable | The agent knows when to stop |
| `PAY-10503` Verified processor timeout | Every retry check passes → recommends retry → approve → simulated execution | Autonomy is granted when it is provably safe |
| `PAY-10490` Unverified timeout | Same return code as PAY-10503, but **settlement status unknown** → escalated: "a retry could duplicate the payment" | The same symptom with different evidence leads to a different, explained decision |

The demo has 15 exceptions covering R01, R02, R03, R04, R08, R29, duplicates, timeouts and restrictions. **Reset demo** restores them so the scenarios can be replayed.

## 5. How it works

```mermaid
flowchart TD
    UI["Operations dashboard<br/>React + TypeScript"] -->|REST /api/v1| API["FastAPI application<br/>(modular monolith)"]
    API --> ORCH["Payment Orchestrator<br/>LangGraph supervisor"]
    ORCH --> A1["1 · Investigation<br/>facts"]
    A1 --> A2["2 · Payment Intelligence<br/>return-code lookup"]
    A2 --> A3["3 · Risk & Policy<br/>checklist"]
    A3 --> A4["4 · Root Cause<br/>diagnosis"]
    A4 --> A5["5 · Resolution<br/>action plan"]
    A5 --> A6["6 · Audit<br/>record"]
    A6 --> PAUSE{{"Human approval"}}
    A1 -. read-only tools .-> MOCK["Mock banking APIs<br/>payments · accounts · balances · transactions · risk"]
    A3 --> POLICY["Deterministic policy engine<br/>plain Python, not AI"]
    PAUSE -->|approve| EXEC["Simulated execution<br/>idempotent, policy re-checked"]
    API --> DB[("PostgreSQL<br/>banking data · cases · agent runs · audit events")]
```

### The agents: one owner for each piece of information

Each agent has its own job, its own instructions, only the inputs that job needs, and a structured (Pydantic-validated) output. Agents point to each other's work instead of repeating it.

| Agent | Owns | Output |
|---|---|---|
| Payment Orchestrator | The workflow | Sequences agents, tracks state, handles failures, pauses for approval. **Grants no permissions.** |
| Investigation | **Facts** | Source-referenced data points from the mock APIs. No interpretation |
| Payment Intelligence | **Meaning of the return code** | A reference-table lookup (deliberately not AI) |
| Risk & Policy | **Rules** | A pass/fail checklist, the specific reason for each failure, and the handling rule |
| Root Cause | **Diagnosis** | Classification, confidence, the evidence that decided it, causes ruled out, open questions |
| Resolution | **Action plan** | The policy-permitted action, numbered steps with owners, outcomes if approved or rejected |
| Audit | **Record** | A chronological account of who did what. The underlying audit events are written by application code, not the AI |

### Bounded autonomy

| Action | Autonomy |
|---|---|
| Retrieve payment, account, balance and transaction data | Autonomous |
| Interpret the return code, diagnose the root cause, recommend a resolution | Autonomous |
| Customer notification, account-correction request, payment retry | **Requires explicit analyst approval, then a separate execution step** |
| Override a fraud, compliance or restriction block | **Never permitted.** No endpoint exists |
| Payment reversal | Not implemented |

## 6. Key product decisions

1. **The AI recommends; code decides.** Permissions come from a deterministic policy engine (`policy.py`). If the AI proposes a different action from the one policy permits, the case **fails closed**. Policy is checked again at approval *and* at execution.
2. **Not everything should be an agent.** Return-code interpretation is a reviewable lookup table, and balance comparisons, permissions and idempotency are plain code. LLMs are used only where judgement and explanation add value.
3. **One owner for each piece of information.** Early testing showed agents repeating each other. Giving each agent its own inputs, prompt and output schema made the timeline readable and cut wasted tokens.
4. **Specific, actionable escalations.** "Escalated" alone is useless to an analyst or auditor. Every escalation names the checks that failed (for example `SETTLEMENT_UNKNOWN`, `TIMEOUT_UNVERIFIED`) and the next step.
5. **Today's balance is not the balance at presentment.** An R01 return reflects the balance *when the debit was presented*. The system never uses the current balance to argue that a return was wrong. It raises the historical balance as an open question instead.
6. **Built for safe failure.** Simulated execution can't run twice (idempotency keys plus row locks). Investigations interrupted by a restart or reset fail closed, and late AI responses are discarded.
7. **Start with a vertical slice.** One rail (ACH), one user (the analyst) and one complete loop (investigate → explain → approve → resolve → audit) before RAG, benchmarks or more payment types.

## 7. How to read this codebase

The repo was scaffolded on Replit, so it contains some workspace tooling you can skip. **The product lives in two folders:**

```text
artifacts/
├── api-server/bankops/        ★ BACKEND: Python, FastAPI, LangGraph
│   ├── app.py                 API routes: mock banking APIs, investigations, approve/execute, demo reset
│   ├── policy.py              ★ Deterministic policy engine: checks, escalation reasons, permitted actions
│   ├── agents/
│   │   ├── orchestrator.py    LangGraph graph: the order agents run in
│   │   ├── investigation.py   Facts: calls read-only banking tools
│   │   ├── intelligence.py    Return-code lookup (not AI)
│   │   ├── risk.py            Risk signals into the policy checklist
│   │   ├── root_cause.py      Diagnosis (LLM, own prompt and schema)
│   │   ├── resolution.py      Action plan (LLM, must match the policy-permitted action)
│   │   ├── audit.py           Readable record (LLM, cannot write audit events)
│   │   └── llm.py             Model client, structured outputs, concurrency limits
│   ├── runtime.py             Runs investigations, persists each agent step, cancellation and reset safety
│   ├── tools.py               Allowlisted read-only tools the agents use to call the mock APIs
│   ├── schemas.py             Pydantic contracts for every agent input and output
│   ├── models.py              Database tables (SQLAlchemy)
│   ├── service.py             Audit writes, state transitions, API views
│   ├── seed.py                The 15 synthetic exceptions and their accounts
│   └── reference.py           ACH return-code reference table
├── api-server/tests/          ★ 49 pytest tests (LLM stubbed, no AI cost)
└── bankops/src/               ★ FRONTEND: React + TypeScript dashboard
    ├── pages/queue.tsx        Exception queue, counts, Reset demo
    └── pages/case.tsx         Case page: agent timeline, evidence, approval, audit trail

lib/api-spec/openapi.yaml      API contract; the frontend's typed client is generated from it
lib/api-client-react/          Generated API hooks (don't edit by hand)
```

**Suggested reading order:** this README → `policy.py` (the rules) → `agents/orchestrator.py` (the flow) → one agent, such as `agents/root_cause.py` (an agent's contract) → `runtime.py` (how runs are persisted and made safe) → `tests/test_bankops.py` (what is guaranteed) → `pages/case.tsx` (what the analyst sees).

**Safe to ignore (Replit scaffold, not used by the product):** `artifacts/api-server/src/` (an unused Express template), `lib/db/` (an unused Drizzle setup), `lib/api-zod/`, `artifacts/mockup-sandbox/`, `scripts/`, and the `.replit`, `.replitignore` and `.agents/` files.

More technical depth (API endpoints, data model, idempotency, environment variables) is in [`docs/TECHNICAL.md`](docs/TECHNICAL.md).

## 8. What testing uncovered

Hands-on testing of the agents found real product issues. Each was fixed and covered with automated tests:

| What I saw | Root cause | Fix |
|---|---|---|
| "Reset demo" failed intermittently | A safety lock was held during slow AI calls, so reset waited minutes behind running investigations, and investigations ran one at a time | Lock only the short database writes. Reset cancels in-flight work, and a reset counter discards late writes. Reset now takes under 0.1 seconds in tests |
| PAY-10490 escalated without saying why | The policy engine recorded a generic reason | Specific reason codes for every failed check (`SETTLEMENT_UNKNOWN`, `TIMEOUT_UNVERIFIED`, named risk signals) plus a "Why this was escalated" panel |
| Agents repeated the same findings | Every agent saw the whole case and had the same instructions | One owner per piece of information, minimal inputs per agent, and a test that fails if any 8+ word sentence repeats across agents |
| A case page crashed after an agent output change | Stored outputs in the old format lacked the new fields | Validate stored outputs by shape, default missing lists, and version the outputs |
| Normal cases showed "1 check failed" | Return-code guidance was counted as a failed check | Separated **eligibility checks** from **handling rules** |
| PAY-10489 contradicted itself | The R01 explanation used *today's* $39,600 balance | Never treat the current balance as the balance at presentment. Flag it as an open question |

## 9. Running it

**Quickest:** use the [live demo](https://bank-ops-ai.replit.app/). API docs are at [`/docs`](https://bank-ops-ai.replit.app/docs). To run your own copy, open the project on Replit, run the **API Server** and **BankOps AI** workflows, and open the preview.

**Locally** (needs Python 3.12 with `uv`, Node with `pnpm`, and PostgreSQL):

```sh
pnpm install
uv sync --frozen
uv run python artifacts/api-server/init_db.py        # new development database only
PORT=8080 uv run python artifacts/api-server/run.py  # API
PORT=5173 BASE_PATH=/ pnpm --filter @workspace/bankops run dev   # dashboard
```

Environment variables: `DATABASE_URL`, plus an OpenAI-compatible endpoint in `AI_INTEGRATIONS_OPENAI_BASE_URL` and `AI_INTEGRATIONS_OPENAI_API_KEY`, which Replit provides automatically. **Never commit these values.** Locally, the frontend expects a same-origin proxy that sends `/api` and `/docs` to FastAPI; see [`docs/TECHNICAL.md`](docs/TECHNICAL.md).

**Tests:** `uv run pytest` runs in a temporary database schema with stubbed AI responses, so it costs nothing and never touches demo data.

## 10. Status, roadmap and limitations

**Milestone 1 (this repo): complete.** End-to-end ACH exception handling with six specialist agents, a deterministic policy engine, human approval, idempotent simulated execution, an append-only audit trail, a resettable demo and 55 automated tests.

**Next:**
- **Milestone 2:** a RAG knowledge base (ACH rules and synthetic resolution playbooks, using pgvector) with citations in agent output
- **Evaluation:** a benchmark of 1,000 synthetic exceptions with an answer key, measuring root-cause accuracy, recommendation accuracy, escalation precision and unsafe-action rate (target: zero)
- **Observability:** token usage, latency and tool-call tracing for each agent
- **Production readiness:** authentication and role-based access with separation of duties, a durable job queue, and cloud deployment

**Limitations (deliberate for a demo):** the analyst identity is a fixed demo session, not real authentication. Confidence scores are model assessments, not calibrated probabilities. The audit trail is append-only at the application level, not a tamper-proof ledger. This is not production banking software, so don't load real customer data into it. The public demo is a single shared instance with per-visitor and daily limits on AI-driven investigations to keep costs bounded, so one visitor's Reset demo affects everyone viewing it.

**Shared public demo usage limits:** each visitor IP can start 10 new single-case investigations per rolling hour, run “Investigate all open” once every 30 minutes, and reset the demo once every 2 minutes. Batch runs also have a shared 10-minute cooldown across visitors. All visitors share a cap of 300 new investigations per UTC day, including cases started in batches. Viewing existing cases, approvals and simulated executions are not throttled. These counters are in memory for the single demo instance and reset when that server process restarts.

---

*Built by Ragini Bhuyan, Product Manager (financial services and data platforms). Product strategy, specification, testing and iteration by me; implementation with AI coding tools (Replit Agent and Claude).*
