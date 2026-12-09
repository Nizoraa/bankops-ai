from .schemas import PolicyCheck, PolicyCheckItem, PolicyHandlingRule, PolicyReason
from .reference import RULES

BLOCKING_SIGNAL_CODES = {
    "RESTRICTION": "RISK_RESTRICTION_SIGNAL",
    "FRAUD": "RISK_FRAUD_SIGNAL",
    "COMPLIANCE": "RISK_COMPLIANCE_SIGNAL",
}


def _reason(code: str, message: str) -> PolicyReason:
    return PolicyReason(code=code, message=message)


def evaluate(payment: dict, account: dict, signals: list, status: dict) -> PolicyCheck:
    reasons = []
    checks = []
    informational_notes = []

    def add_check(code, passed, reason_code=None, message=None):
        checks.append(PolicyCheckItem(
            code=code,
            passed=passed,
            reason_code=None if passed else reason_code,
        ))
        if not passed and reason_code and message:
            reasons.append(_reason(reason_code, message))

    active_blocks = [
        signal for signal in signals
        if signal.get("active", True) and str(signal.get("type", "")).upper() in BLOCKING_SIGNAL_CODES
    ]
    account_status = str(account.get("status") or "UNKNOWN").upper()
    blocked = bool(active_blocks) or account_status == "RESTRICTED"

    for signal_type, reason_code in BLOCKING_SIGNAL_CODES.items():
        matches = [
            signal for signal in active_blocks
            if str(signal.get("type", "")).upper() == signal_type
        ]
        message = None
        if matches:
            descriptions = "; ".join(
                str(signal.get("reason") or "No additional reason was recorded.")
                for signal in matches
            )
            message = (
                f"Active {signal_type} signal: {descriptions}. Route to the risk team; "
                "this block cannot be overridden."
            )
        add_check(f"{signal_type}_SIGNAL_CLEAR", not matches, reason_code, message)

    add_check(
        "ACCOUNT_ACTIVE",
        account_status == "ACTIVE",
        "ACCOUNT_NOT_ACTIVE",
        f"Account status is {account_status}, not ACTIVE. Confirm account eligibility before retry.",
    )

    if payment["return_code"] == "TIMEOUT":
        settlement = str(status.get("settlement_status") or "UNKNOWN").upper()
        settlement_code = None
        settlement_message = None
        if settlement != "NOT_SETTLED":
            if settlement == "UNKNOWN":
                settlement_code = "SETTLEMENT_UNKNOWN"
                settlement_message = (
                    "Settlement status is UNKNOWN. The original payment may already have settled, "
                    "so a retry could create a duplicate payment. Confirm settlement with the payment "
                    "processor before deciding whether to retry."
                )
            else:
                settlement_code = "SETTLEMENT_NOT_CONFIRMED"
                settlement_message = (
                    f"Settlement status is {settlement}, not confirmed as NOT_SETTLED. "
                    "Confirm settlement with the payment processor before considering a retry."
                )
        add_check(
            "SETTLEMENT_NOT_SETTLED", settlement == "NOT_SETTLED",
            settlement_code, settlement_message,
        )
        verified = status.get("verified") is True
        add_check(
            "TIMEOUT_VERIFIED", verified, "TIMEOUT_UNVERIFIED",
            "Processor timeout has not been verified with the payment processor.",
        )
        reference_unique = status.get("duplicate_reference") is False
        add_check(
            "PAYMENT_REFERENCE_UNIQUE", reference_unique, "DUPLICATE_PAYMENT_REFERENCE",
            "A unique payment reference has not been confirmed; a retry could duplicate an existing payment.",
        )
        retry_count = status.get("retry_count")
        retry_count_zero = type(retry_count) is int and retry_count == 0
        retry_count_code = None
        retry_count_message = None
        if not retry_count_zero:
            if isinstance(retry_count, int) and retry_count > 0:
                retry_count_code = "RETRY_LIMIT_REACHED"
                retry_count_message = (
                    f"Payment has already been retried {retry_count} time(s). "
                    "Do not retry it again automatically."
                )
            else:
                retry_count_code = "RETRY_COUNT_UNCONFIRMED"
                retry_count_message = "The prior retry count could not be confirmed, so another retry is not permitted."
        add_check("RETRY_COUNT_ZERO", retry_count_zero, retry_count_code, retry_count_message)
        if payment["ach_type"] == "ACH_DEBIT":
            try:
                available = float(account.get("available_balance"))
            except (TypeError, ValueError):
                available = None
            amount = float(payment["amount"])
            if available is None:
                add_check(
                    "AVAILABLE_BALANCE_SUFFICIENT", False, "AVAILABLE_BALANCE_UNCONFIRMED",
                    "Available balance could not be confirmed, so a debit retry is not permitted.",
                )
            else:
                add_check(
                    "AVAILABLE_BALANCE_SUFFICIENT", available >= amount,
                    "INSUFFICIENT_AVAILABLE_BALANCE",
                    f"Available balance is ${available:,.2f}, below the ${amount:,.2f} payment amount.",
                )

    retry = (
        payment["return_code"] == "TIMEOUT"
        and not blocked
        and account_status == "ACTIVE"
        and all(check.passed for check in checks if check.code in {
            "SETTLEMENT_NOT_SETTLED", "TIMEOUT_VERIFIED", "PAYMENT_REFERENCE_UNIQUE",
            "RETRY_COUNT_ZERO", "AVAILABLE_BALANCE_SUFFICIENT",
        })
    )

    code = payment["return_code"]
    rule_text = ""
    rule_action = "REQUEST_MORE_INVESTIGATION"
    if code == "R01":
        amount = float(payment["amount"])
        rule_text = (
            "Funds were insufficient at presentment. Notify the customer; do not automatically retry."
        )
        rule_action = "CUSTOMER_NOTIFICATION"
        try:
            available = float(account.get("available_balance"))
        except (TypeError, ValueError):
            available = None
        if available is None:
            informational_notes.append(
                "Current available balance could not be confirmed; it does not establish the balance at presentment."
            )
        elif available >= amount:
            informational_notes.append(
                f"Current available balance (${available:,.2f}) now covers the amount. "
                "It does not show the balance when the debit was presented, so it doesn't contradict the R01 return."
            )
        else:
            informational_notes.append(
                f"Current available balance (${available:,.2f}) remains below the ${amount:,.2f} amount. "
                "R01 still reflects the balance at presentment."
            )
    elif code == "R02":
        rule_text = "The account is closed. Request corrected account details; do not retry the closed account."
        rule_action = "MARK_NON_RETRYABLE"
    elif code == "R03":
        rule_text = "The receiving account could not be located. Request account information correction before resubmission."
        rule_action = "REQUEST_ACCOUNT_CORRECTION"
    elif code == "R04":
        rule_text = "The account number is invalid. Request corrected account details; do not retry unchanged details."
        rule_action = "REQUEST_ACCOUNT_CORRECTION"
    elif code == "R08":
        rule_text = "The payment was stopped. Honor the instruction, confirm its scope, and escalate authorization review; do not retry."
        rule_action = "ESCALATE"
        reasons.append(_reason("R08_PAYMENT_STOPPED", rule_text))
    elif code == "R29":
        rule_text = "The corporate customer advises this payment was not authorized. Verify authorization and escalate for review; do not retry."
        rule_action = "ESCALATE"
        reasons.append(_reason("R29_CORPORATE_PAYMENT_UNAUTHORIZED", rule_text))
    elif code == "DUPLICATE":
        rule_text = "The payment reference is duplicated. Reconcile the existing payment before any new attempt."
        rule_action = "MARK_NON_RETRYABLE"
    elif code == "RESTRICTED":
        rule_text = "The account is restricted. Route the case to the risk team; remediation must wait for clearance."
        rule_action = "ESCALATE"
        if not blocked:
            reasons.append(_reason(
                "ACCOUNT_RESTRICTION",
                "The payment was returned with an account restriction. Confirm the restriction and obtain risk-team clearance before remediation.",
            ))
    elif code == "TIMEOUT":
        rule_action = "RETRY_PAYMENT" if retry else "REQUEST_MORE_INVESTIGATION"
        rule_text = (
            "Retry only after settlement, processor verification, reference uniqueness, retry count, "
            "account status, and debit-balance checks all permit it."
        )
    else:
        rule_text = f"Return code {code} has no approved handling rule. Confirm its meaning before taking action."

    handling_rule = PolicyHandlingRule(
        code=code,
        rule_text=rule_text,
        action=rule_action,
    )

    return PolicyCheck(allowed=not blocked, retry_allowed=retry,
                       checks=checks, reasons=reasons, rules_checked=list(RULES),
                       handling_rule=handling_rule,
                       informational_notes=informational_notes)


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
