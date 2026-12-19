"""Generate synthetic customers, vehicles, policies and claims with ground-truth labels.

Every claim is built from a named scenario (covered collision, lapsed policy, staged
theft, ...). The expected outcome is computed by the same rules engine the agents use,
plus the hidden facts (true vehicle use, fraud) that agents must discover from text.

Usage: python scripts/generate_claims.py [--claims 300] [--seed 42]
Output: data/seed/*.jsonl
"""
from __future__ import annotations

import argparse
import json
import random
import sys
from collections import Counter
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

from faker import Faker

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(Path(__file__).parent))

from claimpilot.domain.models import (
    Claim,
    IncidentType,
    LineCategory,
    LineItem,
    PlanCode,
    Policy,
    Vehicle,
    VehicleUse,
)
from claimpilot.domain.rules import evaluate_claim, needs_human_review

TODAY = date(2026, 12, 15)          # fixed "as of" date so the dataset is reproducible
OUT = ROOT / "data" / "seed"
STATES = ["TX", "CA", "FL", "NY", "IL", "GA", "OH", "NC", "AZ", "WA"]

VEHICLES = [  # make, model, new price (rough)
    ("Toyota", "Camry", 28000), ("Honda", "Civic", 25000), ("Ford", "F-150", 42000),
    ("Tesla", "Model 3", 41000), ("Chevrolet", "Equinox", 29000), ("Nissan", "Altima", 26000),
    ("Hyundai", "Elantra", 22000), ("BMW", "X5", 65000), ("Jeep", "Wrangler", 38000),
    ("Kia", "Sorento", 33000), ("Subaru", "Outback", 31000), ("Mercedes-Benz", "C300", 48000),
]

PLAN_TERMS = {
    PlanCode.BASIC:    dict(collision=None, comprehensive=None, liability=50000, rental=None, premium=(700, 1100)),
    PlanCode.STANDARD: dict(collision=[500, 1000], comprehensive=[500], liability=100000, rental=None, premium=(1300, 1900)),
    PlanCode.PREMIUM:  dict(collision=[250, 500], comprehensive=[250], liability=300000, rental=[40, 50], premium=(2100, 3200)),
}

# ---------------- text templates (vehicle use is hidden in here) ----------------

USE_PHRASES = {
    VehicleUse.PERSONAL: ["I was driving home from work", "I was on my way to the grocery store",
                          "I was dropping my kids at school", "I was driving to a friend's place"],
    VehicleUse.RIDESHARE: ["I was driving for Uber with a passenger in the back",
                           "I was logged into Lyft and heading to pick up a rider",
                           "I had a rideshare passenger in the car"],
    VehicleUse.COMMERCIAL: ["I was doing DoorDash deliveries", "I was delivering packages for my courier job",
                            "I was making Instacart deliveries"],
    VehicleUse.RACING: ["I was at a track day event at the local speedway",
                        "I was in an autocross competition in a parking lot",
                        "I was doing timed laps at a racing event"],
}

INCIDENT_TEXT = {
    IncidentType.COLLISION: ["and another car ran a red light and hit my front passenger side.",
                             "and I rear-ended the car in front of me when traffic stopped suddenly.",
                             "and I slid on a wet road and hit a guardrail.",
                             "and someone backed into my rear bumper."],
    IncidentType.THEFT: ["My car was parked outside overnight and was gone in the morning.",
                         "Someone stole my car from the mall parking lot."],
    IncidentType.VANDALISM: ["Someone keyed both sides of my car and slashed a tire overnight.",
                             "My car was broken into and the side window and dashboard were smashed."],
    IncidentType.WEATHER: ["A hailstorm left dents all over the hood and roof.",
                           "A tree branch fell on my car during a windstorm."],
    IncidentType.GLASS: ["A rock hit my windshield on the highway and it cracked across.",
                         "My windshield got a long crack from a stone kicked up by a truck."],
    IncidentType.FIRE: ["An electrical fire started under the hood while parked in my driveway."],
    IncidentType.ANIMAL: ["and a deer ran onto the road and I hit it.",
                          "and I hit a large dog that ran into the street."],
}
DRIVING_TYPES = {IncidentType.COLLISION, IncidentType.ANIMAL}


def describe(rng: random.Random, itype: IncidentType, use: VehicleUse) -> str:
    event = rng.choice(INCIDENT_TEXT[itype])
    if itype in DRIVING_TYPES:
        return f"{rng.choice(USE_PHRASES[use])} {event}"
    if use == VehicleUse.PERSONAL:
        return event
    # non-driving loss, but the car is used for work -> mention it so the agent can catch it
    extra = {VehicleUse.RIDESHARE: "I use this car to drive for Uber most evenings.",
             VehicleUse.COMMERCIAL: "I use this car for my delivery job during the day.",
             VehicleUse.RACING: "The car is set up for weekend track racing."}[use]
    return f"{event} {extra}"


# ---------------- line items ----------------

def money(x: float) -> Decimal:
    return Decimal(str(round(x, 2)))


def build_line_items(rng: random.Random, itype: IncidentType, target: float, rental_days: int,
                     rental_rate: float) -> list[LineItem]:
    items: list[LineItem] = []
    if itype == IncidentType.GLASS:
        items.append(LineItem(category=LineCategory.GLASS, description="Windshield replacement", unit_price=money(target * 0.8)))
        items.append(LineItem(category=LineCategory.LABOR, description="Glass install labor", unit_price=money(target * 0.2)))
    elif itype == IncidentType.THEFT:
        items.append(LineItem(category=LineCategory.OTHER, description="Stolen vehicle - not recovered", unit_price=money(target)))
    else:
        parts = target * rng.uniform(0.45, 0.6)
        paint = target * rng.uniform(0.1, 0.2)
        hours = max(1.0, round((target - parts - paint) / 95, 1))
        items.append(LineItem(category=LineCategory.PARTS, description="Body parts (bumper, panel, lights)", unit_price=money(parts)))
        items.append(LineItem(category=LineCategory.PAINT, description="Paint and materials", unit_price=money(paint)))
        items.append(LineItem(category=LineCategory.LABOR, description="Body labor", quantity=money(hours), unit_price=Decimal("95.00")))
        if itype in DRIVING_TYPES and target > 1500 and rng.random() < 0.3:
            items.append(LineItem(category=LineCategory.TOWING, description="Tow to body shop", unit_price=money(rng.uniform(90, 250))))
    if rental_days:
        items.append(LineItem(category=LineCategory.RENTAL, description="Rental car", quantity=Decimal(rental_days),
                              unit_price=money(rental_rate)))
    return items


# ---------------- generator ----------------

class Generator:
    def __init__(self, seed: int):
        self.rng = random.Random(seed)
        self.fake = Faker("en_US")
        Faker.seed(seed)
        self.customers: list[dict] = []
        self.vehicles: dict[str, Vehicle] = {}
        self.policies: list[Policy] = []
        self.claims: list[Claim] = []
        self.labels: list[dict] = []
        self.seen_incidents: set[tuple] = set()

    # ----- book of business -----
    def make_book(self, n: int) -> None:
        r = self.rng
        for i in range(1, n + 1):
            cid = f"CUS-{i:06d}"
            state = r.choice(STATES)
            self.customers.append(dict(
                customer_id=cid, full_name=self.fake.name(), email=self.fake.email(),
                phone=self.fake.numerify("###-###-####"), state=state,
                date_of_birth=self.fake.date_of_birth(minimum_age=19, maximum_age=80).isoformat(),
            ))
            make, model, price = r.choice(VEHICLES)
            year = r.randint(2014, 2026)
            value = price * (0.88 ** (2026 - year)) * r.uniform(0.9, 1.1)
            vin = self.fake.unique.bothify("1??#?##?#?#######").upper()
            self.vehicles[vin] = Vehicle(vin=vin, customer_id=cid, make=make, model=model, year=year,
                                         market_value=money(value))

            plan = r.choices([PlanCode.BASIC, PlanCode.STANDARD, PlanCode.PREMIUM], weights=[2, 5, 3])[0]
            t = PLAN_TERMS[plan]
            eff = TODAY - timedelta(days=r.randint(20, 540))
            exp = eff + timedelta(days=365)
            status, cancelled = "active", None
            if exp < TODAY:
                status = "lapsed"
            elif r.random() < 0.06:
                cancelled = eff + timedelta(days=r.randint(60, 200))
                if cancelled < TODAY:
                    status = "cancelled"
                else:
                    cancelled = None
            self.policies.append(Policy(
                policy_number=f"POL-{eff.year}-{i:06d}", customer_id=cid, vin=vin, plan_code=plan,
                effective_date=eff, expiration_date=exp, status=status, cancelled_date=cancelled,
                collision_deductible=money(r.choice(t["collision"])) if t["collision"] else None,
                comprehensive_deductible=money(r.choice(t["comprehensive"])) if t["comprehensive"] else None,
                liability_limit=money(t["liability"]),
                rental_daily_limit=money(r.choice(t["rental"])) if t["rental"] else None,
                annual_premium=money(r.uniform(*t["premium"])),
            ))

    # ----- helpers -----
    def pick_policy(self, plans=None, statuses=("active",), min_age_days=31) -> Policy:
        pool = [p for p in self.policies
                if (plans is None or p.plan_code in plans) and p.status in statuses
                and (TODAY - p.effective_date).days > min_age_days + 5]
        return self.rng.choice(pool)

    def in_period_date(self, p: Policy, min_days_after_start=31, max_days_after_start=None) -> date:
        end = min(p.expiration_date, TODAY - timedelta(days=3))
        if p.cancelled_date:
            end = min(end, p.cancelled_date - timedelta(days=1))
        start = p.effective_date + timedelta(days=min_days_after_start)
        if max_days_after_start is not None:
            end = min(end, p.effective_date + timedelta(days=max_days_after_start))
        span = (end - start).days
        return start + timedelta(days=self.rng.randint(0, max(span, 0)))

    def add_claim(self, scenario: str, policy: Policy, itype: IncidentType, incident: date, *,
                  use=VehicleUse.PERSONAL, damage: float | None = None, police: bool | None = None,
                  report_lag: int | None = None, rental_days: int = 0, is_fraud=False,
                  duplicate_of: Claim | None = None, description: str | None = None,
                  eval_set: str = "standard") -> None:
        r = self.rng
        vehicle = self.vehicles[policy.vin]
        if duplicate_of is not None:
            base = duplicate_of
            claim = base.model_copy(update=dict(
                claim_id=f"CLM-{len(self.claims) + 1:06d}",
                reported_date=min(base.reported_date + timedelta(days=r.randint(3, 15)), TODAY),
                description="Submitting this again. " + base.description,
            ))
            is_dup = True
        else:
            key = (policy.policy_number, incident, itype)
            if key in self.seen_incidents:
                incident += timedelta(days=1)
                key = (policy.policy_number, incident, itype)
            self.seen_incidents.add(key)
            lag = report_lag if report_lag is not None else r.randint(0, 7)
            reported = min(incident + timedelta(days=lag), TODAY)
            if police is None:
                police = itype == IncidentType.THEFT or (itype == IncidentType.COLLISION and r.random() < 0.6)
            if damage is None:
                damage = {IncidentType.GLASS: r.uniform(300, 1200), IncidentType.THEFT: float(vehicle.market_value)}.get(
                    itype, r.uniform(1200, 4500))
            rental_rate = r.choice([35, 45, 55, 65])
            items = build_line_items(r, itype, damage, rental_days, rental_rate)
            claim = Claim(
                claim_id=f"CLM-{len(self.claims) + 1:06d}", policy_number=policy.policy_number,
                incident_date=incident, reported_date=reported, incident_type=itype,
                incident_state=next(c["state"] for c in self.customers if c["customer_id"] == policy.customer_id),
                description=description or describe(r, itype, use), police_report=police,
                claimed_amount=sum((li.total for li in items), Decimal(0)),
                rental_days=rental_days, line_items=items,
            )
            is_dup = False

        result = evaluate_claim(claim, policy, vehicle, use, is_duplicate=is_dup)
        review = needs_human_review(result, claim, policy, fraud_flagged=is_fraud)
        self.claims.append(claim)
        self.labels.append(dict(
            claim_id=claim.claim_id, scenario=scenario, expected_decision=result.decision.value,
            expected_payout=str(result.payout), needs_human_review=bool(review), is_fraud=is_fraud,
            true_vehicle_use=use.value, reason=";".join(result.reasons), eval_set=eval_set,
        ))

    # ----- scenarios -----
    def build_claims(self, n: int) -> None:
        r = self.rng
        P, S, B = PlanCode.PREMIUM, PlanCode.STANDARD, PlanCode.BASIC
        weights = {
            "covered_collision_small": 14, "covered_collision_large": 7, "covered_comprehensive": 10,
            "glass_premium": 5, "glass_standard": 4, "total_loss": 4, "rental_premium": 5,
            "rental_not_covered": 3, "no_collision_coverage": 5, "no_comprehensive_coverage": 3,
            "below_deductible": 4, "outside_policy_period": 5, "late_report": 4,
            "excluded_commercial_or_racing": 5, "rideshare_premium_covered": 3,
            "rideshare_standard_excluded": 3, "theft_covered": 4, "fraud_staged_theft": 3,
            "new_policy_legit": 4, "duplicate_claim": 3,
        }
        names, w = zip(*weights.items())
        for _ in range(n):
            s = r.choices(names, weights=w)[0]
            if s == "covered_collision_small":
                p = self.pick_policy([S, P]); self.add_claim(s, p, IncidentType.COLLISION, self.in_period_date(p))
            elif s == "covered_collision_large":
                p = self.pick_policy([S, P]); self.add_claim(s, p, IncidentType.COLLISION, self.in_period_date(p),
                                                             damage=r.uniform(6500, 11000))
                # large repairs on cheap cars become total losses; rules engine labels that correctly
            elif s == "covered_comprehensive":
                p = self.pick_policy([S, P]); t = r.choice([IncidentType.VANDALISM, IncidentType.WEATHER,
                                                           IncidentType.FIRE, IncidentType.ANIMAL])
                self.add_claim(s, p, t, self.in_period_date(p))
            elif s == "glass_premium":
                p = self.pick_policy([P]); self.add_claim(s, p, IncidentType.GLASS, self.in_period_date(p))
            elif s == "glass_standard":
                p = self.pick_policy([S]); self.add_claim(s, p, IncidentType.GLASS, self.in_period_date(p),
                                                          damage=r.uniform(700, 1400))
            elif s == "total_loss":
                p = self.pick_policy([S, P]); v = self.vehicles[p.vin]
                self.add_claim(s, p, IncidentType.COLLISION, self.in_period_date(p),
                               damage=float(v.market_value) * r.uniform(0.85, 1.3), police=True)
            elif s == "rental_premium":
                p = self.pick_policy([P]); self.add_claim(s, p, IncidentType.COLLISION, self.in_period_date(p),
                                                          rental_days=r.choice([5, 10, 20, 35]))
            elif s == "rental_not_covered":
                p = self.pick_policy([S]); self.add_claim(s, p, IncidentType.COLLISION, self.in_period_date(p),
                                                          rental_days=r.choice([4, 7, 12]))
            elif s == "no_collision_coverage":
                p = self.pick_policy([B]); self.add_claim(s, p, IncidentType.COLLISION, self.in_period_date(p))
            elif s == "no_comprehensive_coverage":
                p = self.pick_policy([B]); self.add_claim(s, p, r.choice([IncidentType.WEATHER, IncidentType.VANDALISM]),
                                                          self.in_period_date(p))
            elif s == "below_deductible":
                p = self.pick_policy([S]); ded = float(p.collision_deductible)
                self.add_claim(s, p, IncidentType.COLLISION, self.in_period_date(p), damage=ded * r.uniform(0.4, 0.9),
                               police=False)
            elif s == "outside_policy_period":
                p = self.pick_policy([S, P], statuses=("lapsed", "cancelled"))
                start = p.cancelled_date or (p.expiration_date + timedelta(days=1))
                inc = start + timedelta(days=r.randint(0, max(0, min(60, (TODAY - start).days - 2))))
                self.add_claim(s, p, IncidentType.COLLISION, inc)
            elif s == "late_report":
                p = self.pick_policy([S, P], min_age_days=120)
                inc = self.in_period_date(p)
                if (TODAY - inc).days < 45:
                    inc = TODAY - timedelta(days=r.randint(45, 80))
                    inc = max(inc, p.effective_date + timedelta(days=31))
                self.add_claim(s, p, IncidentType.COLLISION, inc, report_lag=r.randint(35, 44))
            elif s == "excluded_commercial_or_racing":
                p = self.pick_policy([S, P]); use = r.choice([VehicleUse.COMMERCIAL, VehicleUse.RACING])
                self.add_claim(s, p, IncidentType.COLLISION, self.in_period_date(p), use=use)
            elif s == "rideshare_premium_covered":
                p = self.pick_policy([P]); self.add_claim(s, p, IncidentType.COLLISION, self.in_period_date(p),
                                                          use=VehicleUse.RIDESHARE)
            elif s == "rideshare_standard_excluded":
                p = self.pick_policy([S]); self.add_claim(s, p, IncidentType.COLLISION, self.in_period_date(p),
                                                          use=VehicleUse.RIDESHARE)
            elif s == "theft_covered":
                p = self.pick_policy([S, P]); self.add_claim(s, p, IncidentType.THEFT, self.in_period_date(p), police=True)
            elif s == "fraud_staged_theft":
                # brand-new policy, expensive car, "stolen" soon after, no police report, reported late-ish
                pool = [x for x in self.policies if x.plan_code in (S, P) and x.status == "active"
                        and float(self.vehicles[x.vin].market_value) > 25000 and (TODAY - x.effective_date).days > 25]
                p = r.choice(pool)
                self.add_claim(s, p, IncidentType.THEFT, self.in_period_date(p, 3, 20), police=False,
                               report_lag=r.randint(5, 12), is_fraud=True)
            elif s == "new_policy_legit":
                # looks risky (new policy) but is genuine: police report, normal amount -> approve after review
                pool = [x for x in self.policies if x.plan_code in (S, P) and x.status == "active"
                        and (TODAY - x.effective_date).days > 25]
                p = r.choice(pool)
                self.add_claim(s, p, IncidentType.COLLISION, self.in_period_date(p, 2, 20), police=True)
            elif s == "duplicate_claim":
                originals = [c for c, lab in zip(self.claims, self.labels)
                             if lab["scenario"] in ("covered_collision_small", "covered_comprehensive")]
                if not originals:
                    continue
                orig = r.choice(originals)
                p = next(x for x in self.policies if x.policy_number == orig.policy_number)
                self.add_claim(s, p, orig.incident_type, orig.incident_date, duplicate_of=orig, is_fraud=True)

    def add_hard_claims(self) -> None:
        """Messy real-world descriptions (scripts/hard_cases.py). Separate RNG: standard claims don't change."""
        from hard_cases import ADVERSARIAL_CASES, HARD_CASES
        self.rng = random.Random(7_777)
        for cases, prefix, eval_set in ((HARD_CASES, "hard", "hard"), (ADVERSARIAL_CASES, "adv", "adversarial")):
            for category, use, itype, plan, text in cases:
                p = self.pick_policy([PlanCode(plan)])
                self.add_claim(f"{prefix}_{category}", p, IncidentType(itype), self.in_period_date(p),
                               use=VehicleUse(use), damage=self.rng.uniform(1500, 4000), police=True,
                               description=text, eval_set=eval_set)

    def mark_golden(self, per_scenario: int = 2, total: int = 50) -> None:
        by = {}
        for lab in self.labels:
            by.setdefault(lab["scenario"], []).append(lab)
        picked = []
        for labs in by.values():
            picked += self.rng.sample(labs, min(per_scenario, len(labs)))
        rest = [lab for lab in self.labels if lab not in picked]
        picked += self.rng.sample(rest, max(0, total - len(picked)))
        ids = {lab["claim_id"] for lab in picked[:total]}
        for lab in self.labels:
            lab["in_golden_set"] = lab["claim_id"] in ids
            lab.setdefault("eval_set", "standard")

    # ----- output -----
    def write(self) -> None:
        OUT.mkdir(parents=True, exist_ok=True)

        def dump(name, rows):
            with open(OUT / f"{name}.jsonl", "w") as f:
                f.writelines(json.dumps(row, default=str) + "\n" for row in rows)

        dump("customers", self.customers)
        dump("vehicles", [v.model_dump(mode="json") for v in self.vehicles.values()])
        dump("policies", [p.model_dump(mode="json") for p in self.policies])
        dump("claims", [c.model_dump(mode="json", exclude={"line_items"}) for c in self.claims])
        dump("line_items", [dict(claim_id=c.claim_id, **li.model_dump(mode="json"))
                            for c in self.claims for li in c.line_items])
        dump("eval_labels", self.labels)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--customers", type=int, default=400)
    ap.add_argument("--claims", type=int, default=300)
    ap.add_argument("--seed", type=int, default=42)
    a = ap.parse_args()

    g = Generator(a.seed)
    g.make_book(a.customers)
    g.build_claims(a.claims)
    g.mark_golden()
    g.add_hard_claims()
    for lab in g.labels:
        lab.setdefault("in_golden_set", False)
    g.write()

    print(f"customers={len(g.customers)} policies={len(g.policies)} claims={len(g.claims)}")
    print("decisions:", Counter(lab["expected_decision"] for lab in g.labels))
    print("needs review:", sum(lab["needs_human_review"] for lab in g.labels),
          "| fraud:", sum(lab["is_fraud"] for lab in g.labels),
          "| golden:", sum(lab["in_golden_set"] for lab in g.labels),
          "| hard:", sum(lab["eval_set"] == "hard" for lab in g.labels),
          "| adversarial:", sum(lab["eval_set"] == "adversarial" for lab in g.labels))
    print("scenarios:", dict(Counter(lab["scenario"] for lab in g.labels)))


if __name__ == "__main__":
    main()
