import sys
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "artifacts" / "api-server"))

from bankops import app as app_module
from bankops import models, runtime, service, seed as seed_module
from bankops.agents import investigation, risk, root_cause, resolution, audit
from bankops.schemas import AuditOutput, ResolutionOutput, RootCauseOutput


@pytest.fixture
def demo(monkeypatch):
    """Isolate every API test in its own temporary PostgreSQL schema."""
    schema = f"bankops_test_{uuid.uuid4().hex}"
    admin_engine = create_engine(models.engine.url)
    with admin_engine.begin() as connection:
        connection.execute(text(f'CREATE SCHEMA "{schema}"'))

    test_engine = create_engine(
        models.engine.url,
        connect_args={"options": f"-csearch_path={schema}"},
    )
    models.Base.metadata.create_all(test_engine)
    TestSession = sessionmaker(test_engine, expire_on_commit=False)

    for module in (app_module, runtime, service, seed_module):
        monkeypatch.setattr(module, "Session", TestSession)

    monkeypatch.setattr(app_module, "seed", seed_module.seed)

    async def partial_tool_selection(names):
        # Deliberately select only one of the evidence tools.
        return ["get_payment_details"]

    async def stub_reason(schema_type, role, context):
        if role == "Root Cause Agent":
            code = context["payment"]["return_code"]
            classification = {
                "R01": "INSUFFICIENT_FUNDS",
                "R02": "ACCOUNT_CLOSED",
                "R03": "INVALID_ACCOUNT_INFO",
                "R04": "INVALID_ACCOUNT_INFO",
                "R08": "AUTHORIZATION_ISSUE",
                "R29": "AUTHORIZATION_ISSUE",
                "TIMEOUT": "PROCESSING_ERROR",
                "DUPLICATE": "DUPLICATE_PAYMENT",
                "RESTRICTED": "ACCOUNT_RESTRICTION",
            }.get(code, "UNKNOWN")
            return RootCauseOutput(
                classification=classification,
                confidence=0.95,
                explanation=f"Stubbed test explanation for {code}.",
                supporting_evidence=["Synthetic payment record"],
                alternative_causes=[],
                requires_human_review=True,
            )
        if role == "Resolution Agent":
            return ResolutionOutput(
                action=context["permitted_action"],
                rationale="Stubbed model rationale; deterministic policy action retained.",
            )
        if role == "Risk & Policy Agent":
            return AuditOutput(summary="Stubbed risk assessment.")
        if role == "Audit Agent":
            return AuditOutput(summary="Stubbed synthetic investigation summary.")
        raise AssertionError(f"Unexpected LLM role: {role}")

    monkeypatch.setattr(investigation, "choose_tools", partial_tool_selection)
    for module in (risk, root_cause, resolution, audit):
        monkeypatch.setattr(module, "reason", stub_reason)

    try:
        with TestClient(app_module.app) as client:
            yield client, TestSession
    finally:
        test_engine.dispose()
        with admin_engine.begin() as connection:
            connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
        admin_engine.dispose()
