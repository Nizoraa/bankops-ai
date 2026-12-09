# BankOps AI

Synthetic ACH exception investigations for a portfolio demonstration. No real customer data, bank connectivity, money movement or external notification delivery is permitted.

## Run & operate

- API workflow: `artifacts/api-server: API Server` runs the Python FastAPI modular monolith through `uv`.
- Frontend workflow: `artifacts/bankops: web` runs React/Vite.
- Swagger: `/docs`; complete runtime OpenAPI: `/openapi.json`.
- Frontend typecheck: `pnpm --filter @workspace/bankops run typecheck`.
- Python syntax check: `uv run python -m compileall -q artifacts/api-server/bankops`.
- Development schema initialization only: `uv run python artifacts/api-server/init_db.py`.
- Contract codegen: `pnpm --filter @workspace/api-spec run codegen`.
- See `README.md` for the product overview and `docs/TECHNICAL.md` for architecture and the guided demo.

## Architecture decisions

- The user requires Python/FastAPI, SQLAlchemy/PostgreSQL and LangGraph; do not replace these with the scaffold's unused Express/Drizzle stack.
- AI uses Replit-managed OpenAI access. Specialist agents fetch banking records through allowlisted mock API tools, not database sessions.
- The deterministic policy engine owns permissions. The model may explain a decision but may never override fraud, compliance or restriction blocks.
- Approval and execution are separate requests. The approver comes from the fixed demo analyst session; never accept request-supplied identity.
- Audit events are application-owned and append-only. Execution is simulated and idempotent.
- This is a shared public-style demo session, not authenticated analyst access. Never describe it as production banking software.
