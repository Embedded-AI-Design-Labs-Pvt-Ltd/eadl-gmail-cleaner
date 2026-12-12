"""Link an EADL space offer to the Google One plan that matches this account.

US list prices are the ones published on Google's plans page. This app does not
sell or charge for the Google plan. EADL's own archive offer keeps a profit of
1.00 USD per user, and the discount does not reduce that profit.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal

GOOGLE_PLANS_URL = "https://one.google.com/about/plans"
EADL_PROFIT = Decimal("1.00")
EADL_LIST = Decimal("2.00")
EADL_DISCOUNT = Decimal("1.00")
EADL_PAY = Decimal("1.00")
SUBSCRIPTION_FEATURES = (
    "Google space on the next plan, paid to Google on Google's own page",
    "EADL Services discount of 1.00 USD",
    "Compressed archive kept with the subscription",
    "Restore of that compressed copy for days or months",
)


@dataclass(frozen=True)
class GooglePlan:
    plan_id: str
    name: str
    storage_gb: int
    monthly_usd: Decimal


# Checked against https://one.google.com/about/plans in December 2026.
GOOGLE_PLANS = (
    GooglePlan("free", "Google account storage", 15, Decimal("0.00")),
    GooglePlan("basic", "Google One Basic", 100, Decimal("1.99")),
    GooglePlan("plus", "Google AI Plus", 2000, Decimal("9.99")),
    GooglePlan("pro", "Google AI Pro", 5000, Decimal("19.99")),
)


def _nearest_plan(limit_bytes: int) -> GooglePlan:
    def distance(plan: GooglePlan) -> int:
        decimal = plan.storage_gb * 1_000_000_000
        binary = plan.storage_gb * 1024**3
        return min(abs(decimal - limit_bytes), abs(binary - limit_bytes))

    return min(GOOGLE_PLANS, key=distance)


def offer_for_quota(limit_bytes: int | None) -> dict:
    """Next Google One tier, plus an EADL archive offer with 1.00 USD profit."""
    current = _nearest_plan(int(limit_bytes)) if limit_bytes else GOOGLE_PLANS[0]
    later = [plan for plan in GOOGLE_PLANS if plan.storage_gb > current.storage_gb]
    nxt = later[0] if later else current
    return {
        "current_plan_id": current.plan_id,
        "current_plan_name": current.name,
        "current_storage_gb": current.storage_gb,
        "current_google_price": format(current.monthly_usd, "f"),
        "next_plan_id": nxt.plan_id,
        "next_plan_name": nxt.name,
        "next_storage_gb": nxt.storage_gb,
        "google_price": format(nxt.monthly_usd, "f"),
        "eadl_list": format(EADL_LIST, "f"),
        "eadl_discount": format(EADL_DISCOUNT, "f"),
        "eadl_pay": format(EADL_PAY, "f"),
        "eadl_profit": format(EADL_PROFIT, "f"),
        "currency": "USD",
        "plans_url": GOOGLE_PLANS_URL,
        "charged": False,
        "provider": "EADL Services",
        "subscription_features": list(SUBSCRIPTION_FEATURES),
        "detail": (
            f"Your Google quota matches {current.name} "
            f"({current.storage_gb} GB, ${current.monthly_usd}/mo). "
            f"The next Google plan is {nxt.name}: {nxt.storage_gb} GB at ${nxt.monthly_usd}/mo. "
            "Pay Google for that space on Google's page. "
            f"EADL Services lists its offer at ${EADL_LIST}, with a ${EADL_DISCOUNT} discount, "
            f"so the EADL price is ${EADL_PAY}. That ${EADL_PROFIT} is EADL's profit. "
            "This app does not take the Google payment and does not charge a card."
        ),
    }
