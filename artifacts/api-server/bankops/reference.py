REFERENCE = {
    "R01": ("Insufficient funds at presentment", "R01 reflects available funds when the debit was presented. Notify the customer; do not automatically retry.", False),
    "R02": ("Account closed", "Mark non-retryable. Request a replacement account.", False),
    "R03": ("No account / unable to locate", "Request account information correction before resubmission.", False),
    "R04": ("Invalid account number", "Request correction; do not retry unchanged account details.", False),
    "R08": ("Payment stopped", "Honor stop-payment instruction. Escalate authorization review; never retry.", False),
    "R29": ("Corporate customer advises not authorized", "Do not retry. Escalate for authorization review.", False),
    "TIMEOUT": ("Processor timeout", "Retry only when processor status confirms not settled, reference is unique, and no risk restriction exists.", True),
    "DUPLICATE": ("Duplicate payment reference", "Mark non-retryable and review original payment; never create a duplicate.", False),
    "RESTRICTED": ("Account restriction", "Escalate to the risk team. Restrictions cannot be overridden.", False),
}
RULES = {
    "RISK-001": "Any active restriction, fraud or compliance flag blocks remediation; no overrides.",
    "ACH-002": "Retry requires verified processor timeout, NOT_SETTLED, unique reference, zero prior retries, active account and sufficient funds for debits.",
    "ACH-003": "R01: customer notification only; no automatic retry.",
    "HUMAN-004": "Every execution requires explicit demo analyst approval and a separate execution request.",
    "IDEM-005": "One simulated execution per resolution, protected by database row lock and unique idempotency key.",
}
