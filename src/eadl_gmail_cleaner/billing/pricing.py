"""Customer price from an administrator cost catalog.

Google Cloud list prices are not hard-coded. Every GCP, network, tax, and
payment-fee input must be present in the catalog the administrator publishes.
The EADL net margin is whatever the catalog sets. The business target is
USD 1 per paying user per cycle, and the example catalog leaves that field
for the administrator to set rather than inventing a cloud price.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from decimal import Decimal, ROUND_HALF_UP

from eadl_gmail_cleaner.errors import PricingUnavailable

MONEY = Decimal("0.01")
REQUIRED_FIELDS = (
    "currency",
    "plan_name",
    "billing_period",
    "period_days",
    "storage_gb_included",
    "storage_cost_per_gb_month",
    "operation_cost",
    "egress_cost_per_gb",
    "egress_gb_estimate",
    "payment_fee_rate",
    "payment_fee_fixed",
    "tax_rate",
    "support_allocation",
    "target_net_margin",
    "catalog_version",
)


@dataclass(frozen=True)
class CostCatalog:
    currency: str
    plan_name: str
    billing_period: str
    period_days: int
    storage_gb_included: Decimal
    storage_cost_per_gb_month: Decimal
    operation_cost: Decimal
    egress_cost_per_gb: Decimal
    egress_gb_estimate: Decimal
    payment_fee_rate: Decimal
    payment_fee_fixed: Decimal
    tax_rate: Decimal
    support_allocation: Decimal
    target_net_margin: Decimal
    catalog_version: str

    @classmethod
    def from_dict(cls, data: dict) -> "CostCatalog":
        missing = [field for field in REQUIRED_FIELDS if data.get(field) is None or data.get(field) == ""]
        if missing:
            raise PricingUnavailable(
                "Pricing is unavailable until an EADL administrator publishes the current cost catalog. "
                f"Missing: {', '.join(missing)}."
            )
        try:
            return cls(
                currency=str(data["currency"]),
                plan_name=str(data["plan_name"]),
                billing_period=str(data["billing_period"]),
                period_days=int(data["period_days"]),
                storage_gb_included=_money_input(data["storage_gb_included"]),
                storage_cost_per_gb_month=_money_input(data["storage_cost_per_gb_month"]),
                operation_cost=_money_input(data["operation_cost"]),
                egress_cost_per_gb=_money_input(data["egress_cost_per_gb"]),
                egress_gb_estimate=_money_input(data["egress_gb_estimate"]),
                payment_fee_rate=_money_input(data["payment_fee_rate"]),
                payment_fee_fixed=_money_input(data["payment_fee_fixed"]),
                tax_rate=_money_input(data["tax_rate"]),
                support_allocation=_money_input(data["support_allocation"]),
                target_net_margin=_money_input(data["target_net_margin"]),
                catalog_version=str(data["catalog_version"]),
            )
        except (TypeError, ValueError, ArithmeticError) as exc:
            raise PricingUnavailable("The cost catalog contains a value that is not a number.") from exc


def _money_input(value: object) -> Decimal:
    number = Decimal(str(value))
    if number < 0:
        raise PricingUnavailable("Cost catalog values cannot be negative.")
    return number


def _cents(value: Decimal) -> Decimal:
    return value.quantize(MONEY, rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class PriceQuote:
    currency: str
    plan_name: str
    billing_period: str
    period_days: int
    storage_gb: Decimal
    gcp_storage_cost: Decimal
    operation_cost: Decimal
    egress_cost: Decimal
    support_allocation: Decimal
    net_margin: Decimal
    processing_fee: Decimal
    tax: Decimal
    total: Decimal
    additional_storage_price: Decimal | None
    catalog_version: str
    quote_id: str

    def to_dict(self) -> dict:
        raw = asdict(self)
        for key, value in list(raw.items()):
            if isinstance(value, Decimal):
                raw[key] = format(value, "f")
        return raw


def quote_price(catalog: CostCatalog, storage_gb: Decimal | None = None) -> PriceQuote:
    gb = catalog.storage_gb_included if storage_gb is None else storage_gb
    if gb < 0:
        raise PricingUnavailable("Storage capacity cannot be negative.")
    if catalog.payment_fee_rate >= 1:
        raise PricingUnavailable("The payment fee rate must be below 100%.")
    storage_cost = catalog.storage_cost_per_gb_month * gb
    egress_cost = catalog.egress_cost_per_gb * catalog.egress_gb_estimate
    base = storage_cost + catalog.operation_cost + egress_cost + catalog.support_allocation + catalog.target_net_margin
    charged_before_tax = (base + catalog.payment_fee_fixed) / (Decimal(1) - catalog.payment_fee_rate)
    fee = charged_before_tax - base
    tax = charged_before_tax * catalog.tax_rate
    total = charged_before_tax + tax
    storage_cost_q = _cents(storage_cost)
    operation_q = _cents(catalog.operation_cost)
    egress_q = _cents(egress_cost)
    support_q = _cents(catalog.support_allocation)
    margin_q = _cents(catalog.target_net_margin)
    fee_q = _cents(fee)
    tax_q = _cents(tax)
    total_q = _cents(total)
    # Put rounding residue on the processing fee so the displayed parts add up.
    parts = storage_cost_q + operation_q + egress_q + support_q + margin_q + fee_q + tax_q
    fee_q = _cents(fee_q + (total_q - parts))
    identity = {
        "v": catalog.catalog_version,
        "gb": format(gb, "f"),
        "total": format(total_q, "f"),
        "currency": catalog.currency,
    }
    quote_id = hashlib.sha256(json.dumps(identity, sort_keys=True).encode("utf-8")).hexdigest()[:24]
    return PriceQuote(
        currency=catalog.currency,
        plan_name=catalog.plan_name,
        billing_period=catalog.billing_period,
        period_days=catalog.period_days,
        storage_gb=gb,
        gcp_storage_cost=storage_cost_q,
        operation_cost=operation_q,
        egress_cost=egress_q,
        support_allocation=support_q,
        net_margin=margin_q,
        processing_fee=fee_q,
        tax=tax_q,
        total=total_q,
        additional_storage_price=None,
        catalog_version=catalog.catalog_version,
        quote_id=quote_id,
    )


def quote_with_additional_gb(catalog: CostCatalog) -> PriceQuote:
    base = quote_price(catalog, catalog.storage_gb_included)
    plus = quote_price(catalog, catalog.storage_gb_included + Decimal(1))
    additional = _cents(plus.total - base.total)
    return PriceQuote(
        currency=base.currency,
        plan_name=base.plan_name,
        billing_period=base.billing_period,
        period_days=base.period_days,
        storage_gb=base.storage_gb,
        gcp_storage_cost=base.gcp_storage_cost,
        operation_cost=base.operation_cost,
        egress_cost=base.egress_cost,
        support_allocation=base.support_allocation,
        net_margin=base.net_margin,
        processing_fee=base.processing_fee,
        tax=base.tax,
        total=base.total,
        additional_storage_price=additional,
        catalog_version=base.catalog_version,
        quote_id=base.quote_id,
    )
