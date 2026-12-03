from .schemas import PolicyCheck, PolicyCheckItem, PolicyReason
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
    if code == "R01":
        available = float(account.get("available_balance") or 0)
        amount = float(payment["amount"])
        add_check(
            "R01_CUSTOMER_NOTIFICATION_ONLY", False, "R01_INSUFFICIENT_FUNDS",
            f"ACH return R01 indicates insufficient funds: available balance is ${available:,.2f} "
            f"for a ${amount:,.2f} debit. Notify the customer; do not automatically retry.",
        )
    elif code == "R02":
        add_check("R02_ACCOUNT_OPEN", False, "R02_ACCOUNT_CLOSED",
                  "ACH return R02 means the account is closed. Request corrected account details; do not retry it.")
    elif code == "R03":
        add_check("R03_ACCOUNT_LOCATED", False, "R03_ACCOUNT_NOT_LOCATED",
                  "ACH return R03 means the receiving account could not be located. Confirm account details before resubmission.")
    elif code == "R04":
        add_check("R04_ACCOUNT_NUMBER_VALID", False, "R04_INVALID_ACCOUNT_NUMBER",
                  "ACH return R04 means the account number is invalid. Verify corrected account details; do not retry as-is.")
    elif code == "R08":
        add_check("R08_PAYMENT_AUTHORIZED", False, "R08_PAYMENT_STOPPED",
                  "ACH return R08 means the payment was stopped. Honor the stop instruction, confirm its scope with the customer or originator, and escalate authorization review; do not retry.")
    elif code == "R29":
        add_check("R29_CORPORATE_AUTHORIZATION", False, "R29_CORPORATE_PAYMENT_UNAUTHORIZED",
                  "ACH return R29 means the corporate customer advises this payment was not authorized. Verify authorization with the corporate customer and escalate for review; do not retry.")
    elif code == "DUPLICATE":
        add_check("DUPLICATE_REFERENCE_CLEAR", False, "DUPLICATE_PAYMENT_REFERENCE",
                  "The payment reference is duplicated. Reconcile the existing payment before considering any new attempt.")
    elif code == "RESTRICTED" and not active_blocks:
        add_check("ACCOUNT_RESTRICTION_CLEARED", False, "ACCOUNT_RESTRICTION",
                  "The account is restricted. Route the case to the risk team; remediation cannot be approved until the restriction is cleared.")
    elif code not in {"TIMEOUT", "R01", "R02", "R03", "R04", "R08", "R29", "DUPLICATE", "RESTRICTED"}:
        add_check("RETURN_CODE_SUPPORTED", False, "RETURN_CODE_UNCLASSIFIED",
                  f"Return code {code} has no approved handling rule. Confirm its meaning with the payment processor before taking action.")

    return PolicyCheck(allowed=not blocked, retry_allowed=retry,
                       checks=checks, reasons=reasons, rules_checked=list(RULES))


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
