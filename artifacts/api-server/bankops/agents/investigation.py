from datetime import datetime, timezone
from .llm import choose_tools
from ..schemas import InvestigationOutput, Evidence

async def run(state, tools) -> InvestigationOutput:
    names = ["get_payment_details", "get_customer_profile", "get_account_details",
             "get_account_balance", "get_transaction_history"]
    selected = await choose_tools(names)
    # Identity dependencies are resolved first; mandatory reads prevent incomplete evidence.
    payment = await tools.get_payment_details()
    results = {"get_payment_details":payment}
    for name in dict.fromkeys(selected + names):
        if name not in results:
            results[name] = await getattr(tools, name)()
    account = {**results["get_account_details"], **results["get_account_balance"]}
    ts = datetime.now(timezone.utc).isoformat()
    aid, pid = tools.account_id, tools.payment_id
    evidence = [
        Evidence(label="ACH exception",value=f'{payment["return_code"]}: {payment["return_description"]}',source=f"/api/v1/payments/{pid}",timestamp=ts),
        Evidence(label="Payment amount",value=f'${payment["amount"]:,.2f} · {payment["ach_type"]}',source=f"/api/v1/payments/{pid}",timestamp=ts),
        Evidence(label="Available balance",value=f'${account["available_balance"]:,.2f}',source=f"/api/v1/accounts/{aid}/balance",timestamp=ts),
        Evidence(label="Ledger balance",value=f'${account["ledger_balance"]:,.2f}',source=f"/api/v1/accounts/{aid}/balance",timestamp=ts),
        Evidence(label="Pending holds",value=f'${account["pending_holds"]:,.2f}',source=f"/api/v1/accounts/{aid}/balance",timestamp=ts),
        Evidence(label="Account status",value=account["status"],source=f"/api/v1/accounts/{aid}",timestamp=ts),
        Evidence(label="Customer",value=results["get_customer_profile"]["name"],source=f"/api/v1/accounts/{aid}/customer",timestamp=ts),
        Evidence(label="Transaction history",value=f'{len(results["get_transaction_history"])} synthetic transactions retrieved',source=f"/api/v1/accounts/{aid}/transactions",timestamp=ts),
    ]
    return InvestigationOutput(payment_data=payment,account_data=account,
        transaction_history=results["get_transaction_history"],evidence=evidence)
