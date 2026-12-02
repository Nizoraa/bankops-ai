---
name: Portfolio demo boundaries
description: User-stated product purpose and non-negotiable constraints for BankOps AI.
---

BankOps AI is a portfolio project. Use only synthetic data, keep a persistent “Demo environment, synthetic data” banner, never connect to real banks and never move real money. Simulated remediation must follow explicit human analyst approval; fraud/compliance restrictions cannot be overridden.

**Why:** The user explicitly defined these as product boundaries, not temporary implementation shortcuts.

**How to apply:** Keep these limits in future features, agent tools, data imports, documentation and demonstrations. Do not add real banking connectors or let model reasoning replace deterministic permission checks.

The user requires Python/FastAPI with Pydantic and SQLAlchemy/PostgreSQL, LangGraph orchestration, Replit-managed OpenAI-compatible reasoning, and React/TypeScript in a modular monolith.

**Why:** This stack is part of the requested portfolio deliverable.

**How to apply:** Do not substitute the initial template's TypeScript server or ORM when extending this product.
