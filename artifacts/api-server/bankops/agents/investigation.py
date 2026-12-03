from datetime import datetime, timezone
import json
from .llm import choose_tools
from ..schemas import InvestigationOutput, Evidence

async def run(state, tools) -> InvestigationOutput:
    names = ["get_payment_details", "get_customer_profile", "get_account_details",
             "get_account_balance", "get_transaction_history", "get_payment_status",
             "get_risk_signals"]
    selected = await choose_tools(names)
    # The model may choose a subset, but required facts are always retrieved.
    payment = await tools.get_payment_details()
    results = {"get_payment_details":payment}
    for name in dict.fromkeys(selected + names):
        if name not in results:
            results[name] = await getattr(tools, name)()
    account = {**results["get_account_details"], **results["get_account_balance"]}
    ts = datetime.now(timezone.utc).isoformat()
    aid, pid = tools.account_id, tools.payment_id

    def fact(evidence_id, label, value, source):
        return Evidence(
            id=evidence_id, label=label, value=value, source=source, timestamp=ts
        )

    payment_status = results["get_payment_status"]
    risk_signals = results["get_risk_signals"]
    evidence = [
        fact("EV-PAYMENT", "ACH payment record", json.dumps(payment, sort_keys=True),
             f"/api/v1/payments/{pid}"),
        fact("EV-STATUS", "Payment processing status", json.dumps(payment_status, sort_keys=True),
             f"/api/v1/payments/{pid}/status"),
        fact("EV-ACCOUNT", "Account record", json.dumps(results["get_account_details"], sort_keys=True),
             f"/api/v1/accounts/{aid}"),
        fact("EV-BALANCE", "Account balances and holds",
             json.dumps(results["get_account_balance"], sort_keys=True),
             f"/api/v1/accounts/{aid}/balance"),
        fact("EV-CUSTOMER", "Customer profile",
             json.dumps(results["get_customer_profile"], sort_keys=True),
             f"/api/v1/accounts/{aid}/customer"),
        fact("EV-TRANSACTIONS", "Transaction history",
             json.dumps(results["get_transaction_history"], sort_keys=True),
             f"/api/v1/accounts/{aid}/transactions"),
        fact("EV-RISK-SIGNALS", "Risk signals", json.dumps(risk_signals, sort_keys=True),
             f"/api/v1/accounts/{aid}/risk-signals"),
    ]
    return InvestigationOutput(
        kind="investigation_facts",
        headline=f"Collected {len(evidence)} source-referenced data points from 7 banking APIs.",
        payment_data=payment,
        payment_status=payment_status,
        account_data=account,
        transaction_history=results["get_transaction_history"],
        risk_signals=risk_signals,
        evidence=evidence,
    )
