from .schemas import PolicyCheck
from .reference import RULES

def evaluate(payment: dict, account: dict, signals: list, status: dict) -> PolicyCheck:
    blocked = any(s.get("active", True) and s.get("type") in
                  {"RESTRICTION", "FRAUD", "COMPLIANCE"} for s in signals)
    blocked = blocked or account.get("status") == "RESTRICTED"
    retry = (
        not blocked and payment["return_code"] == "TIMEOUT"
        and status.get("settlement_status") == "NOT_SETTLED"
        and status.get("verified") is True
        and status.get("duplicate_reference") is False
        and status.get("retry_count") == 0
        and account.get("status") == "ACTIVE"
        and (payment["ach_type"] == "ACH_CREDIT" or
             account.get("available_balance", 0) >= payment["amount"])
    )
    reasons = []
    if blocked:
        reasons.append("BLOCKED: active account restriction, fraud or compliance signal. Risk team review required. No override permitted.")
    else:
        reasons.append("No active restriction, fraud or compliance block found.")
    if retry:
        reasons.append("Verified not settled, unique reference and zero prior retries. Safe simulated retry is eligible after analyst approval.")
    elif not blocked:
        reasons.append("Automatic retry is not permitted. Only the case-specific non-retry action may be approved.")
    else:
        reasons.append("Neither retry nor any other remediation may be approved while the restriction remains active.")
    if payment["return_code"] == "R01":
        reasons.append("Available balance, not ledger balance, determines sufficiency. Notify customer; do not retry.")
    return PolicyCheck(allowed=not blocked, retry_allowed=retry,
                       reasons=reasons, rules_checked=list(RULES))

def permitted_action(payment: dict, policy: PolicyCheck) -> str:
    if not policy.allowed:
        return "ESCALATE"
    return {
        "R01": "CUSTOMER_NOTIFICATION",
        "R02": "MARK_NON_RETRYABLE",
        "R03": "REQUEST_ACCOUNT_CORRECTION",
        "R04": "REQUEST_ACCOUNT_CORRECTION",
        "R08": "ESCALATE",
        "R29": "ESCALATE",
        "DUPLICATE": "MARK_NON_RETRYABLE",
        "RESTRICTED": "ESCALATE",
        "TIMEOUT": "RETRY_PAYMENT" if policy.retry_allowed else "REQUEST_MORE_INVESTIGATION",
    }.get(payment["return_code"], "REQUEST_MORE_INVESTIGATION")
