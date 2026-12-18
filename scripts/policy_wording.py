"""Source text for the three auto policy plans. Rendered to PDF by generate_policies.py.

The wording is written to match src/claimpilot/domain/rules.py exactly, so the
Coverage Agent's RAG answers and the rules engine never disagree.
"""

COMMON_DEFINITIONS = """\
In this policy, "you" and "your" mean the named insured shown in the Declarations. "We", "us" and "our" mean ClaimPilot Mutual Insurance Company.
"Your covered auto" means the vehicle shown in the Declarations by its Vehicle Identification Number (VIN).
"Actual cash value" means the market value of your covered auto immediately before the loss, as shown in our records.
"Loss" means direct and accidental damage to, or theft of, your covered auto.
"Collision" means the impact of your covered auto with another vehicle or object, or its upset.
"Rideshare use" means use of your covered auto while logged in to a transportation network platform to carry paying passengers.
"Commercial use" means use of your covered auto to carry goods or people for a fee, including delivery work, other than rideshare use."""

LIABILITY = """\
We will pay damages for bodily injury or property damage for which you become legally responsible because of an auto accident, up to the liability limit shown in the Declarations. Liability coverage pays for damage to other people and their property. It does not pay for damage to your covered auto."""

COLLISION = """\
We will pay for loss to your covered auto caused by collision, minus the collision deductible shown in the Declarations. Collision coverage applies regardless of who is at fault."""

COMPREHENSIVE = """\
We will pay for loss to your covered auto not caused by collision, minus the comprehensive deductible shown in the Declarations. This includes theft, vandalism, fire, hail, windstorm, flood, falling objects, contact with an animal, and breakage of glass."""

GLASS_PREMIUM = """\
Under this Premium plan, no deductible applies to loss caused only by breakage of glass, such as a windshield or window repair or replacement."""

RENTAL_PREMIUM = """\
If your covered auto cannot be driven because of a covered loss, we will reimburse rental car expenses up to the daily limit shown in the Declarations, for no more than 30 days per loss. Rental reimbursement is paid only when the loss itself is covered."""

RIDESHARE_PREMIUM = """\
Under this Premium plan, the Rideshare use exclusion does not apply. Loss that occurs during rideshare use is covered in the same way as personal use. Commercial use and racing remain excluded."""

LIMIT_OF_LIABILITY = """\
Our limit of liability for loss to your covered auto is the lesser of: (a) the actual cash value of your covered auto; or (b) the amount necessary to repair it. If the cost to repair exceeds 75 percent of the actual cash value, we will treat the vehicle as a total loss and pay the actual cash value minus the applicable deductible."""

EXCLUSIONS_BASE = """\
We will not pay for loss to your covered auto:
1. While it is used for commercial use.
2. While it is used in any organized or prearranged racing, speed contest or track event.
3. That occurs before the policy effective date, after the expiration date, or on or after the date the policy is cancelled.
4. That is a duplicate of a loss already reported under this or any other claim."""

EXCLUSION_RIDESHARE = """\
5. While it is used for rideshare use."""

DUTIES = """\
After a loss you must:
1. Report the loss to us within 30 days of the date it occurred. We will not pay for a loss reported more than 30 days after it occurred.
2. In the case of theft, report the theft to the police. We will not pay for a theft loss that was not reported to the police.
3. Allow us to inspect the damaged vehicle and provide repair estimates and receipts we request.
4. Not make false statements about the loss. Any material misrepresentation voids coverage for that claim."""

NOT_COVERED_BASIC = """\
This Basic plan provides Liability coverage only. It does not include Collision coverage, Comprehensive coverage, glass coverage or rental reimbursement. Damage to your own covered auto is not covered under this plan."""

NOT_COVERED_STANDARD = """\
This Standard plan does not include rental reimbursement. Glass breakage is covered under Comprehensive and the comprehensive deductible applies."""


def plan_sections(plan_code: str) -> list[tuple[str, str]]:
    """Return ordered (section title, body) pairs for a plan."""
    sections: list[tuple[str, str]] = [("Definitions", COMMON_DEFINITIONS), ("Part A - Liability Coverage", LIABILITY)]
    if plan_code == "BASIC":
        sections.append(("Coverage Not Included", NOT_COVERED_BASIC))
    else:
        sections.append(("Part D - Collision Coverage", COLLISION))
        sections.append(("Part D - Comprehensive Coverage", COMPREHENSIVE))
        if plan_code == "PREMIUM":
            sections.append(("Part D - Full Glass Coverage", GLASS_PREMIUM))
            sections.append(("Part E - Rental Reimbursement", RENTAL_PREMIUM))
            sections.append(("Rideshare Endorsement", RIDESHARE_PREMIUM))
        else:
            sections.append(("Coverage Not Included", NOT_COVERED_STANDARD))
        sections.append(("Limit of Liability for Your Auto", LIMIT_OF_LIABILITY))
    excl = EXCLUSIONS_BASE + ("" if plan_code == "PREMIUM" else "\n" + EXCLUSION_RIDESHARE)
    sections.append(("Exclusions", excl))
    sections.append(("Duties After a Loss", DUTIES))
    return sections


PLAN_NAMES = {
    "BASIC": "Basic Auto Policy (Liability Only)",
    "STANDARD": "Standard Auto Policy",
    "PREMIUM": "Premium Auto Policy",
}
POLICY_VERSION = "2025.1"
