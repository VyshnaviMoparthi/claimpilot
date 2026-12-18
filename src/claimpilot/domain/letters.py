"""Customer letter rules: plain-English reasons, a safe template, and checks on LLM-written letters."""
from __future__ import annotations

import re
from decimal import Decimal

from . import rules

PLAIN_REASONS = {
    rules.R_COVERED: "Your policy covers this loss.",
    rules.R_TOTAL_LOSS: "The repair cost is more than 75% of your vehicle's value, so we are treating it as a "
                        "total loss and paying its actual cash value, minus your deductible.",
    rules.R_RENTAL_CAPPED: "Rental car costs are paid up to your daily limit, for up to 30 days.",
    rules.R_RENTAL_NOT_COVERED: "Your plan does not include rental reimbursement, so rental costs are not included.",
    rules.R_OUTSIDE_PERIOD: "The loss happened when your policy was not in force.",
    rules.R_POLICY_CANCELLED: "The loss happened after your policy was cancelled.",
    rules.R_LATE_REPORT: "Your policy requires losses to be reported within 30 days, and this loss was reported later.",
    rules.R_NO_COLLISION: "Your plan does not include collision coverage for damage to your own vehicle.",
    rules.R_NO_COMPREHENSIVE: "Your plan does not include comprehensive coverage for this type of loss.",
    rules.R_EXCLUDED_USE: "Your policy does not cover the vehicle while it is used this way.",
    rules.R_THEFT_NO_POLICE: "Your policy requires a theft to be reported to the police, and we have no police "
                             "report for this theft.",
    rules.R_BELOW_DEDUCTIBLE: "The cost of the damage is less than your deductible, so there is no payment due.",
    rules.R_DUPLICATE: "This loss was already reported under another claim, which is being handled separately.",
}

# Words that must never appear in a customer letter: suspicions are handled internally, not in letters.
BANNED_WORDS = ["fraud", "fraudulent", "suspicious", "suspect", "lying", "lie", "investigation", "score"]
NAME_PLACEHOLDER = "{customer_name}"
_MONEY = re.compile(r"\$\s?([\d,]+(?:\.\d{1,2})?)")


def plain_reasons(codes: list[str]) -> list[str]:
    return [PLAIN_REASONS[c] for c in codes if c in PLAIN_REASONS]


def money(x) -> str:
    return f"${Decimal(str(x)):,.2f}"


def check_letter(body: str, allowed_amounts: set[Decimal], decision: str, payout: Decimal) -> list[str]:
    """Problems with an LLM-written letter. Empty list = safe to send."""
    problems = []
    found = {Decimal(m.replace(",", "")).quantize(Decimal("0.01")) for m in _MONEY.findall(body)}
    extra = found - {a.quantize(Decimal("0.01")) for a in allowed_amounts}
    if extra:
        problems.append(f"letter mentions amounts not in the decision: {sorted(map(str, extra))}")
    if decision == "approve" and payout.quantize(Decimal("0.01")) not in found:
        problems.append("approval letter does not state the payout amount")
    low = body.lower()
    bad = [w for w in BANNED_WORDS if re.search(rf"\b{w}\b", low)]
    if bad:
        problems.append(f"letter uses words that must not go to customers: {bad}")
    if NAME_PLACEHOLDER not in body:
        problems.append("letter does not address the customer with the name placeholder")
    return problems


def template_letter(claim_id: str, decision: str, payout: Decimal, deductible: Decimal,
                    reason_codes: list[str], adjusted_by_reviewer: bool) -> tuple[str, str]:
    """Safe fallback used when the LLM letter fails a check or the LLM is down."""
    reasons = " ".join(plain_reasons(reason_codes))
    if decision == "approve":
        subject = f"Your claim {claim_id} has been approved"
        amount = f"We will pay {money(payout)}"
        amount += f", after your {money(deductible)} deductible." if deductible else "."
        if adjusted_by_reviewer:
            reasons = "Your claims adjuster reviewed the estimate and set the final amount."
        body = (f"Dear {NAME_PLACEHOLDER},\n\nGood news: your claim {claim_id} has been approved. {amount}\n\n"
                f"{reasons}\n\nIf you have questions, reply to this letter or call your claims adjuster.\n\n"
                "Sincerely,\nClaimPilot Mutual Claims Team")
    else:
        subject = f"Update on your claim {claim_id}"
        body = (f"Dear {NAME_PLACEHOLDER},\n\nWe have reviewed your claim {claim_id}, and we are not able to "
                f"approve it.\n\n{reasons or 'Your claims adjuster determined that this loss is not covered.'}\n\n"
                "If you have new information, such as documents we did not have, or you disagree with this "
                "decision, you can ask for a review by replying to this letter within 60 days.\n\n"
                "Sincerely,\nClaimPilot Mutual Claims Team")
    return subject, body
