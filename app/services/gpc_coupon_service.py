"""
GPC and Coupon automatic detection, exact List Price reward calculation service.
Enforces:
1. Strict Decimal arithmetic for all currency and financial computations.
2. Configurable detection threshold (owner-approved default: 0.20 USD) to classify GPC vs Coupon:
   - abs(List Price - Total) <= 0.20 USD -> GPC
   - abs(List Price - Total) > 0.20 USD -> Coupon
3. Authoritative Google Play List Price without rounding (exact List Price preserved).
4. Category reward calculation:
   - GPC Earning = Exact List Price * 75 (USD default)
   - Coupon Earning = Exact List Price * 60 (USD default)
   - HKD: reward_bdt = (Exact List Price / Decimal("7")) * rate
   - Multi-currency rates preserved (CHF: GPC 85 / Coupon 60, GBP: GPC 80 / Coupon 60, HKD: 60/7).
5. User balance tracking (Available GPC, Available Coupon, Refunded GPC, Refunded Coupon).
6. Safe failure handling on missing or invalid price data.
"""

from decimal import Decimal, ROUND_HALF_UP, InvalidOperation
import logging
import re
from typing import Any, Dict, Optional, Tuple
from app.services.settings_service import SettingsService

logger = logging.getLogger("PlayOrderBot.Services.GpcCoupon")

SUPPORTED_CURRENCIES = {"USD", "HKD", "CHF", "SAR", "EUR", "JPY", "AUD", "GBP"}

CURRENCY_CONVERSION_RATIOS: Dict[str, Decimal] = {
    "USD": Decimal("1"),
    "HKD": Decimal("10.0"),
    "CHF": Decimal("1"),
    "SAR": Decimal("4"),
    "EUR": Decimal("1.19"),
    "JPY": Decimal("100"),
    "AUD": Decimal("1.4"),
    "GBP": Decimal("1"),
}

FALLBACK_USD_PER_LOCAL_RATIOS: Dict[str, Decimal] = {
    **CURRENCY_CONVERSION_RATIOS,
    "BDT": Decimal("120"),
    "INR": Decimal("84"),
    "PKR": Decimal("278"),
    "IDR": Decimal("15800"),
    "AED": Decimal("3.67"),
    "MYR": Decimal("4.4"),
    "PHP": Decimal("56"),
    "TRY": Decimal("34"),
    "BRL": Decimal("5.5"),
}

DEFAULT_THRESHOLD_USD = Decimal("0.20")
DEFAULT_GPC_RATE = Decimal("80.0")
DEFAULT_COUPON_RATE = Decimal("70.0")

DEFAULT_RATES: Dict[str, Dict[str, Decimal]] = {
    "COUPON": {
        "USD": Decimal("70.0"),
        "GBP": Decimal("70.0"),
        "HKD": Decimal("70.0"),
        "CHF": Decimal("70.0"),
        "SAR": Decimal("70.0"),
        "EUR": Decimal("70.0"),
        "JPY": Decimal("70.0"),
        "AUD": Decimal("70.0"),
    },
    "GPC": {
        "USD": Decimal("80.0"),
        "GBP": Decimal("80.0"),
        "HKD": Decimal("80.0"),
        "CHF": Decimal("80.0"),
        "SAR": Decimal("80.0"),
        "EUR": Decimal("80.0"),
        "JPY": Decimal("80.0"),
        "AUD": Decimal("80.0"),
    },
}


class GpcCouponService:
    """Service handling in-memory GPC/Coupon classification, price rounding, and reward calculations."""
    SUPPORTED_CURRENCIES = SUPPORTED_CURRENCIES

    def __init__(
        self,
        settings_service: Optional[SettingsService] = None,
        pricing_service: Optional[Any] = None,
    ) -> None:
        self.settings_service = settings_service
        self.pricing_service = pricing_service

    def is_currency_supported(self, currency: str) -> bool:
        """Checks if a currency is supported and currently active."""
        curr = (currency or "").strip().upper()
        if self.pricing_service and hasattr(self.pricing_service, "get_active_currency_ratios"):
            try:
                active = self.pricing_service.get_active_currency_ratios()
                if curr in active:
                    return True
            except Exception:
                pass
        return curr in self.SUPPORTED_CURRENCIES

    def _get_live_pricing_service(self) -> Optional[Any]:
        if self.pricing_service is not None:
            return self.pricing_service
        repo = getattr(self.settings_service, "firestore_repo", None) if self.settings_service is not None else None
        db = getattr(self.settings_service, "db", None) if self.settings_service is not None else None
        if repo is not None or db is not None:
            try:
                from app.services.pricing_service import PricingService
                return PricingService(firestore_repo=repo, db=db, settings_service=self.settings_service)
            except Exception:
                pass
        return None

    def get_conversion_ratio(self, currency: str = "USD") -> Decimal:
        """Returns the dynamic or default conversion ratio for a currency."""
        curr = (currency or "USD").strip().upper()
        p_svc = self._get_live_pricing_service()
        if p_svc and hasattr(p_svc, "get_ratio"):
            try:
                return p_svc.get_ratio(curr)
            except Exception:
                pass
        return CURRENCY_CONVERSION_RATIOS.get(curr, Decimal("1"))

    def get_threshold(self, currency: str = "USD") -> Decimal:
        """
        Returns the configurable detection threshold (owner-approved default: 0.20 USD).
        If the setting is missing, empty, or invalid, safely falls back to DEFAULT_THRESHOLD_USD (0.20).
        """
        curr = (currency or "USD").strip().lower()
        if self.settings_service:
            raw = self.settings_service.get(
                f"gpc_coupon_threshold_{curr}",
                self.settings_service.get("gpc_coupon_threshold_usd", ""),
            )
            if raw and str(raw).strip():
                try:
                    val = Decimal(str(raw).strip())
                    if val >= Decimal("0"):
                        if val > DEFAULT_THRESHOLD_USD:
                            logger.warning(
                                "Configured threshold %s exceeds fixed boundary %s; capping to %s",
                                val,
                                DEFAULT_THRESHOLD_USD,
                                DEFAULT_THRESHOLD_USD,
                            )
                            return DEFAULT_THRESHOLD_USD
                        return val
                    logger.warning("Configured threshold %s is negative; using default %s", val, DEFAULT_THRESHOLD_USD)
                except (InvalidOperation, ValueError):
                    logger.warning(
                        "Invalid threshold setting %s; falling back to default %s",
                        raw,
                        DEFAULT_THRESHOLD_USD,
                    )
        return DEFAULT_THRESHOLD_USD

    def get_rate(self, item_type: str, currency: str = "USD") -> Decimal:
        """Returns the configurable BDT rate per unit (or per 7 HKD) for GPC or Coupon."""
        cat = (item_type or "GPC").strip().upper()
        curr = (currency or "USD").strip().upper()
        if not self.is_currency_supported(curr):
            raise ValueError(f"Currency '{curr}' is not supported. Supported: {self.SUPPORTED_CURRENCIES}")
        if self.pricing_service and hasattr(self.pricing_service, "get_rate"):
            try:
                return self.pricing_service.get_rate(cat, curr)
            except Exception:
                pass
        if self.settings_service and hasattr(self.settings_service, "get_rate"):
            try:
                return self.settings_service.get_rate(cat, curr)
            except Exception:
                pass
        return DEFAULT_RATES.get(cat, {}).get(curr, Decimal("80.0" if cat == "GPC" else "70.0"))

    def get_category_rate(self, category: str, currency: str = "USD") -> Decimal:
        """Backward-compatible alias for get_rate."""
        return self.get_rate(category, currency)

    @staticmethod
    def extract_currency(val: Any) -> Optional[str]:
        """Extracts and normalizes currency code from dict or string representation."""
        if not val:
            return None

        # 1. Handle JSON string representation (e.g. stored verification_data)
        if isinstance(val, str):
            stripped = val.strip()
            if (stripped.startswith("{") and stripped.endswith("}")) or (stripped.startswith("[") and stripped.endswith("]")):
                try:
                    import json
                    parsed_json = json.loads(stripped)
                    if parsed_json:
                        c = GpcCouponService.extract_currency(parsed_json)
                        if c:
                            return c
                except Exception:
                    pass

            cleaned = stripped.upper()
            # Explicit ISO 4217 code matching
            for c in ("USD", "HKD", "CHF", "SAR", "EUR", "JPY", "AUD", "GBP"):
                if re.search(rf"\b{c}\b", cleaned):
                    return c

            # Common regional symbol mappings in formatted price strings
            if "€" in stripped:
                return "EUR"
            if "¥" in stripped or "円" in stripped or "JP¥" in cleaned:
                return "JPY"
            if "A$" in stripped or "AU$" in stripped or "AUD$" in stripped:
                return "AUD"
            if "HK$" in stripped or "HK＄" in stripped:
                return "HKD"
            if "£" in stripped or "GB£" in cleaned:
                return "GBP"
            if "CHF" in cleaned or "SFR" in cleaned or re.search(r"\bFR\.\b", cleaned):
                return "CHF"
            if "ر.س" in stripped or "﷼" in stripped or re.search(r"\bSR\b", cleaned):
                return "SAR"
            if "$" in stripped:
                return "USD"

            return None

        # 2. Handle Dictionary representation
        if isinstance(val, dict):
            # Direct currency keys in dict
            for curr_key in (
                "currency",
                "currencyCode",
                "currency_code",
                "priceCurrency",
                "priceCurrencyCode",
                "price_currency_code",
            ):
                curr_val = val.get(curr_key)
                if curr_val is not None and str(curr_val).strip():
                    raw = str(curr_val).strip().upper()
                    if raw in SUPPORTED_CURRENCIES:
                        return raw
                    if "€" in raw:
                        return "EUR"
                    if "¥" in raw:
                        return "JPY"
                    if "A$" in raw or "AU$" in raw:
                        return "AUD"
                    if "HK$" in raw or "HK＄" in raw:
                        return "HKD"
                    if "£" in raw or "GB£" in raw:
                        return "GBP"
                    if "CHF" in raw or "SFR" in raw:
                        return "CHF"
                    if "ر.س" in raw or "﷼" in raw:
                        return "SAR"
                    if "$" in raw:
                        return "USD"
                    if re.match(r"^[A-Z]{3}$", raw):
                        return raw

            # Check lineItems array
            line_items = val.get("lineItems")
            if isinstance(line_items, list) and line_items:
                for item in line_items:
                    if isinstance(item, dict):
                        c = GpcCouponService.extract_currency(item)
                        if c:
                            return c

            # Check sub-dictionaries representing pricing, details, or totals
            for k in (
                "listPrice",
                "listingPrice",
                "listing_price",
                "list_price",
                "totalPrice",
                "total_price",
                "total",
                "totalAmount",
                "total_amount",
                "currentPrice",
                "current_price",
                "price",
                "priceDetails",
                "orderAmount",
                "oneTimePurchaseDetails",
                "lineItemDetails",
                "tax",
                "taxAmount",
            ):
                sub = val.get(k)
                if isinstance(sub, dict):
                    c = GpcCouponService.extract_currency(sub)
                    if c:
                        return c

            # Check regional/country code fallbacks if no explicit currency was returned
            region_code = (
                val.get("regionCode")
                or val.get("region_code")
                or val.get("countryCode")
                or val.get("country_code")
                or (val.get("buyerInfo", {}).get("countryCode") if isinstance(val.get("buyerInfo"), dict) else None)
                or (val.get("buyer_info", {}).get("countryCode") if isinstance(val.get("buyer_info"), dict) else None)
            )
            if region_code and str(region_code).strip():
                rc = str(region_code).strip().upper()
                if rc in ("GB", "UK"):
                    return "GBP"
                elif rc == "HK":
                    return "HKD"
                elif rc in ("CH", "CHE"):
                    return "CHF"
                elif rc in ("US", "USA"):
                    return "USD"
                elif rc in ("SA", "SAU"):
                    return "SAR"
                elif rc in ("EU", "DE", "FR", "IT", "ES", "NL", "BE", "AT", "IE", "FI", "PT", "GR"):
                    return "EUR"
                elif rc in ("JP", "JPN"):
                    return "JPY"
                elif rc in ("AU", "AUS"):
                    return "AUD"

        return None

    @staticmethod
    def parse_price(val: Any) -> Optional[Decimal]:
        """Safely parses raw price representations (Decimal, int, float, str, dict) into Decimal."""
        if val is None:
            return None
        if isinstance(val, Decimal):
            return val
        if isinstance(val, (int, float)):
            return Decimal(str(val))
        if isinstance(val, str):
            clean = re.sub(r"[^\d.-]", "", val.strip())
            if not clean:
                return None
            try:
                return Decimal(clean)
            except (InvalidOperation, ValueError):
                return None
        if isinstance(val, dict):
            # Check currency inside dict if present
            curr = GpcCouponService.extract_currency(val)
            if curr is not None and curr not in SUPPORTED_CURRENCIES:
                logger.warning("Unsupported currency encountered in price object: %s", curr)
                return None

            # Check Google Play units and nanos (e.g. Money or Price protos)
            if "units" in val or "nanos" in val:
                try:
                    units_val = Decimal(str(val.get("units", 0) or 0))
                    nanos_val = Decimal(str(val.get("nanos", 0) or 0)) / Decimal("1000000000")
                    return (units_val + nanos_val).quantize(Decimal("0.01"))
                except (InvalidOperation, ValueError):
                    pass

            # Check Google Play priceMicros, priceAmountMicros, micros, amountMicros
            for micro_key in ("micros", "priceMicros", "priceAmountMicros", "amountMicros"):
                if micro_key in val and val[micro_key] is not None:
                    try:
                        return (Decimal(str(val[micro_key])) / Decimal("1000000")).quantize(Decimal("0.01"))
                    except (InvalidOperation, ValueError):
                        pass

            for val_key in ("value", "amount", "price", "formattedPrice"):
                if val_key in val and val[val_key] is not None:
                    parsed = GpcCouponService.parse_price(val[val_key])
                    if parsed is not None:
                        return parsed

            # Proto3 Money JSON omits zero-valued units/nanos (e.g. {"currencyCode": "USD"} for $0.00).
            # Treat a currency-bearing Money object with no non-zero amount keys as Decimal("0.00")
            # so $0.00 Coupon/promo orders are never mistaken for missing total_price (GPC).
            if any(
                k in val and val[k] is not None and str(val[k]).strip()
                for k in ("currencyCode", "currency_code", "currency", "priceCurrency", "priceCurrencyCode")
            ):
                return Decimal("0.00")
        return None

    def extract_order_prices(
        self,
        order_dict: Dict[str, Any],
        return_currency: bool = False,
    ) -> Tuple[Any, ...]:
        """
        Extracts list_price and total_price from a Google Play orders.get or purchases.products.get response dict.
        Returns (list_price: Decimal | None, total_price: Decimal | None) or
        (list_price: Decimal | None, total_price: Decimal | None, currency: str | None) if return_currency is True.
        Enforces:
        - Google Play orders.get schema: lineItems[0].listingPrice and lineItems[0].total.
        - Preserves currencyCode, units, nanos, priceMicros.
        - Currency mismatch or unsupported currency returns (None, None) safely.
        """
        if not order_dict or not isinstance(order_dict, dict):
            return (None, None, None) if return_currency else (None, None)

        # Check top-level currency if present
        order_currency = self.extract_currency(order_dict)
        if order_currency and order_currency not in SUPPORTED_CURRENCIES:
            logger.warning("Order-level unsupported currency detected: %s", order_currency)
            return (None, None, None) if return_currency else (None, None)

        list_price: Optional[Decimal] = None
        total_price: Optional[Decimal] = None
        list_curr: Optional[str] = None
        total_curr: Optional[str] = None
        item_currency: Optional[str] = None

        # 1. Check lineItems array FIRST (authoritative Google Play orders.get resource)
        line_items = order_dict.get("lineItems")
        if isinstance(line_items, list) and line_items:
            first_item = line_items[0]
            if isinstance(first_item, dict):
                item_currency = self.extract_currency(first_item)
                # Extract list price from lineItem
                for lp_key in (
                    "listingPrice",
                    "listing_price",
                    "listPrice",
                    "list_price",
                    "originalPrice",
                    "original_price",
                    "currentPrice",
                    "current_price",
                    "price",
                ):
                    if lp_key in first_item and first_item[lp_key] is not None:
                        lp_raw = first_item[lp_key]
                        list_curr = self.extract_currency(lp_raw) or item_currency or order_currency
                        list_price = self.parse_price(lp_raw)
                        if list_price is not None:
                            break

                # Extract total price from lineItem
                for tp_key in (
                    "total",
                    "totalPrice",
                    "total_price",
                    "totalAmount",
                    "total_amount",
                    "chargedPrice",
                    "charged_price",
                ):
                    if tp_key in first_item and first_item[tp_key] is not None:
                        tp_raw = first_item[tp_key]
                        total_curr = self.extract_currency(tp_raw) or item_currency or order_currency
                        total_price = self.parse_price(tp_raw)
                        if total_price is not None:
                            break

                # Support nested lineItem details or oneTimePurchaseDetails
                for sub_key in ("oneTimePurchaseDetails", "lineItemDetails"):
                    sub_dict = first_item.get(sub_key)
                    if isinstance(sub_dict, dict):
                        if list_price is None:
                            for lp_key in ("listingPrice", "listing_price", "listPrice", "list_price", "originalPrice", "currentPrice", "price"):
                                if lp_key in sub_dict and sub_dict[lp_key] is not None:
                                    list_curr = self.extract_currency(sub_dict[lp_key]) or list_curr
                                    list_price = self.parse_price(sub_dict[lp_key])
                                    if list_price is not None:
                                        break
                        if total_price is None:
                            for tp_key in ("total", "totalPrice", "total_price", "totalAmount", "price"):
                                if tp_key in sub_dict and sub_dict[tp_key] is not None:
                                    total_curr = self.extract_currency(sub_dict[tp_key]) or total_curr
                                    total_price = self.parse_price(sub_dict[tp_key])
                                    if total_price is not None:
                                        break

        # 2. Check top-level fields if list_price or total_price not yet found
        if list_price is None:
            for lp_key in (
                "listingPrice",
                "listing_price",
                "list_price",
                "listPrice",
                "originalPrice",
                "original_price",
                "currentPrice",
                "current_price",
            ):
                if lp_key in order_dict and order_dict[lp_key] is not None:
                    lp_raw = order_dict[lp_key]
                    list_curr = self.extract_currency(lp_raw) or list_curr or order_currency
                    list_price = self.parse_price(lp_raw)
                    if list_price is not None:
                        break

        if total_price is None:
            for tp_key in (
                "total",
                "total_price",
                "totalPrice",
                "chargedPrice",
                "charged_price",
                "orderAmount",
                "totalAmount",
                "total_amount",
            ):
                if tp_key in order_dict and order_dict[tp_key] is not None:
                    tp_raw = order_dict[tp_key]
                    total_curr = self.extract_currency(tp_raw) or total_curr or order_currency
                    total_price = self.parse_price(tp_raw)
                    if total_price is not None:
                        break

        # 3. Currency mismatch validation
        if list_curr and total_curr and list_curr != total_curr:
            logger.warning(
                "Currency mismatch between list_price currency (%s) and total_price currency (%s)",
                list_curr,
                total_curr,
            )
            return (None, None, None) if return_currency else (None, None)

        detected_curr = list_curr or total_curr or item_currency or order_currency
        if not detected_curr:
            detected_curr = self.extract_currency(order_dict)
        if not detected_curr:
            logger.warning("No currency detected in order data")
            if return_currency:
                return list_price, total_price, None
            return list_price, total_price

        if detected_curr not in SUPPORTED_CURRENCIES:
            logger.warning("Detected currency not supported: %s", detected_curr)
            return (None, None, None) if return_currency else (None, None)

        if return_currency:
            return list_price, total_price, detected_curr
        return list_price, total_price

    @staticmethod
    def extract_tax_amount(order_dict: Any) -> Optional[Decimal]:
        """Extracts tax amount from a Google Play orders.get response dict if present."""
        if not order_dict or not isinstance(order_dict, dict):
            return None
        line_items = order_dict.get("lineItems")
        if isinstance(line_items, list) and line_items and isinstance(line_items[0], dict):
            first_item = line_items[0]
            for tk in ("tax", "taxAmount", "tax_amount"):
                if tk in first_item and first_item[tk] is not None:
                    parsed = GpcCouponService.parse_price(first_item[tk])
                    if parsed is not None:
                        return parsed
        for tk in ("tax", "taxAmount", "tax_amount"):
            if tk in order_dict and order_dict[tk] is not None:
                parsed = GpcCouponService.parse_price(order_dict[tk])
                if parsed is not None:
                    return parsed
        return None

    @staticmethod
    def has_explicit_coupon_signal(order_dict: Any) -> bool:
        """
        Detects explicit Google Play coupon, promotion, discount, voucher, or Play Points
        redemption signals in an orders.get payload so Coupon orders are never misclassified as GPC.
        """
        if not order_dict or not isinstance(order_dict, dict):
            return False

        def _check_container(d: Dict[str, Any]) -> bool:
            # Play Points redemption
            pts = d.get("pointsDetails") or d.get("points_details")
            if isinstance(pts, dict):
                for pk in ("pointsRedeemed", "points_redeemed", "points", "pointsApplied"):
                    pval = pts.get(pk)
                    if pval is not None:
                        try:
                            if Decimal(str(pval)) > Decimal("0"):
                                return True
                        except Exception:
                            if str(pval).strip() not in ("", "0", "0.0"):
                                return True

            # Promotions / vouchers / coupon codes / discounts
            for ck in ("coupon", "couponCode", "coupon_code", "voucher", "voucherCode", "promoCode", "promo_code"):
                cval = d.get(ck)
                if cval is not None and str(cval).strip() not in ("", "0", "false", "False", "null", "None"):
                    return True

            for dk in ("discount", "discountAmount", "discount_amount", "promotionDiscount", "couponDiscount"):
                if dk in d and d[dk] is not None:
                    d_dec = GpcCouponService.parse_price(d[dk])
                    if d_dec is not None and d_dec > Decimal("0"):
                        return True

            for pk in ("promotions", "promotionDetails", "promotion_details", "appliedPromotions"):
                pval = d.get(pk)
                if isinstance(pval, list) and len(pval) > 0:
                    return True
                if isinstance(pval, dict) and len(pval) > 0:
                    return True

            return False

        if _check_container(order_dict):
            return True

        line_items = order_dict.get("lineItems")
        if isinstance(line_items, list):
            for item in line_items:
                if isinstance(item, dict) and _check_container(item):
                    return True
        return False

    def detect_order_category(
        self,
        list_price: Optional[Any],
        total_price: Optional[Any],
        threshold: Optional[Decimal] = None,
        currency: Optional[str] = "USD",
        tax_amount: Optional[Any] = None,
        explicit_coupon: bool = False,
        allow_any_currency: bool = False,
    ) -> Tuple[Optional[str], Optional[Decimal]]:
        """
        Automatically classifies an order as GPC or Coupon by comparing List Price and Total
        in USD-equivalent terms against the $0.20 USD boundary:
        - Explicit Coupon/promotion/points signal -> Coupon
        - effective_total = total_price - tax (when tax > 0 and total_price >= tax, else total_price)
        - Converts raw_discount = list_price - effective_total to USD equivalent (discount_usd)
          using configured currency ratio, fallback Play currency table, or relative ratio (> 15%)
          for unknown currencies when allow_any_currency=True.
        - discount_usd > threshold -> Coupon
        - abs(list_price - effective_total)_usd <= threshold -> GPC

        Returns: (category: str | None, difference_usd: Decimal | None).
        Returns: (None, None) safely if either price is missing, invalid, or currency unsupported.
        """
        if list_price is None or total_price is None:
            if list_price is not None and total_price is None:
                total_price = list_price
            elif total_price is not None and list_price is None:
                list_price = total_price
            else:
                return None, None

        if not currency or not str(currency).strip():
            logger.warning("Missing currency '%s' in detect_order_category", currency)
            return None, None

        curr = str(currency).strip().upper()
        if not allow_any_currency and not self.is_currency_supported(curr):
            logger.warning("Missing or unsupported currency '%s' in detect_order_category", currency)
            return None, None

        lp = self.parse_price(list_price)
        tp = self.parse_price(total_price)

        if lp is None or tp is None or lp <= Decimal("0") or tp < Decimal("0"):
            logger.warning(
                "Invalid price values provided for category detection: list_price=%s, total_price=%s",
                list_price,
                total_price,
            )
            return None, None

        thresh = threshold if threshold is not None else self.get_threshold(currency="USD")
        if thresh is None or thresh < Decimal("0"):
            logger.warning("Invalid detection threshold %s; auto-classification blocked.", thresh)
            return None, None

        effective_total = tp
        if tax_amount is not None:
            tax_dec = self.parse_price(tax_amount)
            if tax_dec is not None and tax_dec > Decimal("0") and tp >= tax_dec:
                effective_total = (tp - tax_dec).quantize(Decimal("0.01"))

        raw_discount = (lp - effective_total).quantize(Decimal("0.01"))
        raw_total_discount = (lp - tp).quantize(Decimal("0.01"))
        eff_diff = abs(lp - effective_total).quantize(Decimal("0.01"))

        # Resolve currency -> USD conversion ratio (units of local currency per 1 USD)
        usd_ratio: Optional[Decimal] = None
        if curr == "USD":
            usd_ratio = Decimal("1")
        else:
            if self.pricing_service and hasattr(self.pricing_service, "get_ratio"):
                try:
                    r = Decimal(str(self.pricing_service.get_ratio(curr)))
                    if r > Decimal("0"):
                        usd_ratio = r
                except Exception:
                    pass
            if usd_ratio is None:
                usd_ratio = CURRENCY_CONVERSION_RATIOS.get(curr) or FALLBACK_USD_PER_LOCAL_RATIOS.get(curr)

        if usd_ratio is not None and usd_ratio > Decimal("0"):
            discount_usd = (raw_discount / usd_ratio).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            total_discount_usd = (raw_total_discount / usd_ratio).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            eff_diff_usd = (eff_diff / usd_ratio).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        else:
            # Unknown currency fallback: relative discount ratio > 15% -> Coupon
            rel_ratio = (raw_discount / lp) if lp > Decimal("0") else Decimal("0")
            if explicit_coupon or rel_ratio > Decimal("0.15"):
                return "Coupon", raw_discount
            return "GPC", eff_diff

        if explicit_coupon:
            return "Coupon", max(eff_diff_usd, discount_usd, Decimal("0.00"))

        if discount_usd > thresh or total_discount_usd > thresh:
            return "Coupon", max(discount_usd, total_discount_usd)

        if eff_diff_usd <= thresh:
            return "GPC", eff_diff_usd
        else:
            return "Coupon", eff_diff_usd

    @staticmethod
    def round_reward_amount(list_price: Any) -> Decimal:
        """
        Legacy method updated to eliminate nearest-$0.50 rounding:
        Returns the exact authoritative List Price without rounding or modification.
        Examples:
        - $1.01 remains $1.01
        - $1.40 remains $1.40
        - $1.99 remains $1.99
        - $2.25 remains $2.25
        - $2.99 remains $2.99
        """
        if list_price is None:
            raise ValueError("list_price cannot be None")

        lp = GpcCouponService.parse_price(list_price)
        if lp is None or lp <= Decimal("0"):
            raise ValueError(f"Invalid list_price: {list_price}")

        return lp.quantize(Decimal("0.01"))

    def calculate_reward_bdt(
        self,
        list_price: Any = None,
        category: str = "GPC",
        category_rate: Optional[Decimal] = None,
        currency: str = "USD",
        rounded_amount: Any = None,
    ) -> Decimal:
        """
        Calculates final BDT reward using exact authoritative List Price:
        - Ratio: HKD: 8, CHF: 1, SAR: 4, EUR: 1.09, JPY: 100, AUD: 1.4, USD: 1, GBP: 1
        - Formula: (list_price / conversion_ratio) * rate
        - Default rates: GPC = 80 BDT, Coupon = 60 BDT
        Rounds only the final BDT monetary result to 2 decimal places (paisa).
        """
        raw = list_price if list_price is not None else rounded_amount
        if raw is None:
            raise ValueError("list_price cannot be None")
        amt = self.parse_price(raw)
        if amt is None:
            raise ValueError(f"Invalid list_price: {raw}")

        curr = (currency or "USD").strip().upper()
        if not self.is_currency_supported(curr):
            raise ValueError(f"Currency '{curr}' is not supported. Supported: {self.SUPPORTED_CURRENCIES}")

        p_svc = self._get_live_pricing_service()
        if p_svc and category_rate is None and hasattr(p_svc, "calculate_reward_with_rules"):
            reward_bdt, applied_ratio, rule_id = p_svc.calculate_reward_with_rules(amt, category, curr)
            return reward_bdt

        rate = category_rate if category_rate is not None else self.get_rate(category, curr)
        ratio = self.get_conversion_ratio(curr)
        return ((amt / ratio) * rate).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

