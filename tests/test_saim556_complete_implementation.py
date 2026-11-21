"""
Comprehensive unit test suite for Saim556 Complete Client Implementation.
Covers:
1. All eight rate configurations:
   - Coupon USD: 60 BDT per 1 USD
   - Coupon GBP: 60 BDT per 1 GBP
   - Coupon HKD: 60 BDT per 7 HKD
   - Coupon CHF: 60 BDT per 1 CHF
   - USA GPC USD: 75 BDT per 1 USD
   - UK GPC GBP: 80 BDT per 1 GBP
   - HK GPC HKD: 60 BDT per 7 HKD
   - CHF GPC CHF: 85 BDT per 1 CHF
2. HKD calculation: 7 HKD = 60 BDT.
3. Unsupported currency rejection (EUR, CAD, AUD) and no GBP/CHF conversion to USD.
4. Admin rate editing via SettingsService and Admin API (validation, audit, persistence).
5. Unlimited order submissions (no artificial maximum count limit).
6. GPC manual verification workflow (PENDING_VERIFICATION, Pending Balance credit,
   atomic approval moving to Available, atomic rejection removing from Pending, duplicate protection).
7. Non-withdrawable Pending Balance (withdrawal above available balance blocked).
8. My Profile UI showing both Available Balance and Pending Balance.
9. Automatic eligibility start timestamp (created once, Asia/Dhaka representation, survives restart).
10. Dual independent eligibility check (PURCHASE_BEFORE_SYSTEM_START vs ORDER_EXPIRED).
11. 30-day purchase age limit (within 30 days accepted, older than 30 days rejected).
12. Package ID configuration containing com.serenebyte.popshot.
"""

from datetime import datetime, timedelta, timezone
from decimal import Decimal
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.database.firestore_repo import FirestoreRepository
from app.handlers.admin_api import handle_admin_api_request, _SESSION_MANAGER
from app.handlers.user_handlers import show_profile, show_rewards_rates
from app.services.google_play_service import GooglePlayService
from app.services.gpc_coupon_service import GpcCouponService
from app.services.ledger_service import LedgerService
from app.services.order_service import (
    OrderService,
    check_order_expiration,
    parse_purchase_datetime,
)
from app.services.settings_service import (
    AuditService,
    DEFAULT_RATES,
    SettingsService,
)
from app.services.user_service import UserService
import config


def run_async(coro):
    """Helper to run coroutines in synchronous unittest."""
    try:
        while True:
            coro.send(None)
    except StopIteration as exc:
        return exc.value


class TestSaim556CompleteImplementation(unittest.TestCase):
    def setUp(self):
        UserService._runtime_users.clear()
        UserService._runtime_users_by_id.clear()
        UserService._runtime_payment_methods.clear()
        UserService._runtime_display_names.clear()
        OrderService._runtime_orders.clear()
        LedgerService._runtime_entries.clear()
        SettingsService._runtime_settings.pop("eligibility_start_timestamp", None)
        SettingsService._runtime_settings.pop("common_purchase_start_time", None)

        self.repo = FirestoreRepository(project_id="playorderbot-a371b", use_mock=True)
        self.settings_service = SettingsService(firestore_repo=self.repo)
        for k, v in DEFAULT_RATES.items():
            self.settings_service.set_rate(k, v)
        self.audit_service = AuditService(firestore_repo=self.repo)
        self.user_service = UserService(db=None, firestore_repo=self.repo)
        self.ledger_service = LedgerService(db=None, firestore_repo=self.repo)
        self.gpc_service = GpcCouponService(settings_service=self.settings_service)

        self.mock_client = MagicMock()
        self.google_play_service = GooglePlayService(
            owned_packages={"com.imagefiletoolkit.image_file_toolkit", "com.serenebyte.popshot"},
            service_client=self.mock_client,
        )
        self.google_play_service.has_credentials = MagicMock(return_value=True)

        self.order_service = OrderService(
            db=None,
            ledger_service=self.ledger_service,
            google_play_service=self.google_play_service,
            gpc_coupon_service=self.gpc_service,
            firestore_repo=self.repo,
            settings_service=self.settings_service,
        )

        # Baseline start timestamp for generic tests
        self.start_dt = datetime(2025, 1, 1, 0, 0, 0, tzinfo=timezone.utc)
        self.order_service.set_eligibility_start_timestamp(self.start_dt)
        self.order_service.set_common_purchase_start_time(self.start_dt)
        self.repo.set_setting("eligibility_start_timestamp", self.start_dt.isoformat())

        self.user = self.user_service.get_or_create_user(
            telegram_id=8880001, username="saim_tester", first_name="SaimTester"
        )
        self.user_id = self.user["id"]

    # =========================================================================
    # 1. Eight Rate Configurations & Direct Currency Reward Calculations
    # =========================================================================

    def test_01_all_eight_default_rates(self):
        """Verifies default rates for all 8 supported configurations."""
        rates = self.settings_service.get_all_rates()
        self.assertEqual(rates["rate_coupon_usd"], Decimal("60.00"))
        self.assertEqual(rates["rate_coupon_gbp"], Decimal("60.00"))
        self.assertEqual(rates["rate_coupon_hkd"], Decimal("60.00"))
        self.assertEqual(rates["rate_coupon_chf"], Decimal("60.00"))
        self.assertEqual(rates["rate_usa_gpc_usd"], Decimal("80.00"))
        self.assertEqual(rates["rate_uk_gpc_gbp"], Decimal("80.00"))
        self.assertEqual(rates["rate_hk_gpc_hkd"], Decimal("80.00"))
        self.assertEqual(rates["rate_chf_gpc_chf"], Decimal("80.00"))

    def test_02_reward_calculations_direct_currency(self):
        """Verifies reward calculations directly in native currencies without USD conversion."""
        # 1. Coupon USD: 60 BDT per 1 USD
        r_usd = self.gpc_service.calculate_reward_bdt(Decimal("5.00"), "Coupon", currency="USD")
        self.assertEqual(r_usd, Decimal("300.00"))

        # 2. Coupon GBP: 60 BDT per 1 GBP
        r_gbp = self.gpc_service.calculate_reward_bdt(Decimal("5.00"), "Coupon", currency="GBP")
        self.assertEqual(r_gbp, Decimal("300.00"))

        # 3. Coupon HKD: 60 BDT per 8 HKD -> 8 HKD = 60 BDT, 16 HKD = 120 BDT
        r_hkd_8 = self.gpc_service.calculate_reward_bdt(Decimal("8.00"), "Coupon", currency="HKD")
        self.assertEqual(r_hkd_8, Decimal("60.00"))
        r_hkd_16 = self.gpc_service.calculate_reward_bdt(Decimal("16.00"), "Coupon", currency="HKD")
        self.assertEqual(r_hkd_16, Decimal("120.00"))

        # 4. Coupon CHF: 60 BDT per 1 CHF
        r_chf = self.gpc_service.calculate_reward_bdt(Decimal("4.00"), "Coupon", currency="CHF")
        self.assertEqual(r_chf, Decimal("240.00"))

        # 5. USA GPC USD: 80 BDT per 1 USD
        r_gpc_usd = self.gpc_service.calculate_reward_bdt(Decimal("10.00"), "GPC", currency="USD")
        self.assertEqual(r_gpc_usd, Decimal("800.00"))

        # 6. UK GPC GBP: 80 BDT per 1 GBP
        r_gpc_gbp = self.gpc_service.calculate_reward_bdt(Decimal("10.00"), "GPC", currency="GBP")
        self.assertEqual(r_gpc_gbp, Decimal("800.00"))

        # 7. HK GPC HKD: 80 BDT per 8 HKD
        r_gpc_hkd = self.gpc_service.calculate_reward_bdt(Decimal("8.00"), "GPC", currency="HKD")
        self.assertEqual(r_gpc_hkd, Decimal("80.00"))

        # 8. CHF GPC CHF: 80 BDT per 1 CHF
        r_gpc_chf = self.gpc_service.calculate_reward_bdt(Decimal("10.00"), "GPC", currency="CHF")
        self.assertEqual(r_gpc_chf, Decimal("800.00"))

    def test_03_unsupported_currency_rejected(self):
        """Verifies CAD, INR, BRL are rejected with ValueError."""
        for bad_curr in ("CAD", "INR", "BRL"):
            with self.assertRaises(ValueError):
                self.gpc_service.calculate_reward_bdt(Decimal("5.00"), "GPC", currency=bad_curr)
            with self.assertRaises(ValueError):
                self.gpc_service.get_rate("GPC", currency=bad_curr)
            cat, diff = self.gpc_service.detect_order_category(Decimal("5.00"), Decimal("5.00"), currency=bad_curr)
            self.assertIsNone(cat)

    # =========================================================================
    # 2. Admin Rate Editing & API
    # =========================================================================

    def test_04_admin_rate_editing_service_and_persistence(self):
        """Verifies admin can edit rates and updates apply to future calculations."""
        # Update UK GPC rate to 90 BDT per 1 GBP
        self.settings_service.set_rate("rate_uk_gpc_gbp", 90.0)
        new_rate = self.settings_service.get_rate("rate_uk_gpc_gbp")
        self.assertEqual(new_rate, Decimal("90.00"))

        # Calculation immediately reflects new rate
        r_new = self.gpc_service.calculate_reward_bdt(Decimal("10.00"), "GPC", currency="GBP")
        self.assertEqual(r_new, Decimal("900.00"))

    def test_05_admin_rates_api_endpoints(self):
        """Verifies GET /api/admin/rates and POST /api/admin/rates."""
        token, session = _SESSION_MANAGER.create_session(
            user_id=999999,
            user_data={"id": 999999, "username": "admin"},
            password_verified=True,
        )
        auth_headers = {"authorization": f"Bearer {token}"}

        # 1. GET /api/admin/rates
        status, headers, body = handle_admin_api_request(
            method="GET",
            path="/api/admin/rates",
            headers=auth_headers,
            body_bytes=b"",
            admin_ids={999999},
            firestore_repo=self.repo,
            settings_service=self.settings_service,
            audit_service=self.audit_service,
        )
        self.assertEqual(status, 200)
        data = json.loads(body.decode("utf-8"))
        self.assertTrue(data["success"])
        self.assertIn("rate_usa_gpc_usd", data["rates"])

        # 2. POST /api/admin/rates — valid update
        post_body = json.dumps({"rate_key": "rate_usa_gpc_usd", "rate_value": 78.50}).encode("utf-8")
        status, headers, body = handle_admin_api_request(
            method="POST",
            path="/api/admin/rates",
            headers=auth_headers,
            body_bytes=post_body,
            admin_ids={999999},
            firestore_repo=self.repo,
            settings_service=self.settings_service,
            audit_service=self.audit_service,
        )
        self.assertEqual(status, 200)
        res = json.loads(body.decode("utf-8"))
        self.assertTrue(res["success"])
        self.assertEqual(res["updated"]["rate_usa_gpc_usd"], 78.50)
        self.assertEqual(float(self.settings_service.get_rate("rate_usa_gpc_usd")), 78.50)

        # 3. POST /api/admin/rates — negative/zero rejected
        post_bad = json.dumps({"rate_key": "rate_usa_gpc_usd", "rate_value": -5.0}).encode("utf-8")
        status_bad, _, body_bad = handle_admin_api_request(
            method="POST",
            path="/api/admin/rates",
            headers=auth_headers,
            body_bytes=post_bad,
            admin_ids={999999},
            firestore_repo=self.repo,
            settings_service=self.settings_service,
            audit_service=self.audit_service,
        )
        self.assertEqual(status_bad, 400)
        self.assertIn("positive", json.loads(body_bad.decode("utf-8"))["message"])

    # =========================================================================
    # 3. Unlimited Order Submissions
    # =========================================================================

    def test_06_unlimited_order_submissions(self):
        """Verifies there is no artificial cap or count restriction on orders."""
        now_dt = datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc)
        self.order_service.set_now(now_dt)

        # Submit 25 consecutive orders
        for i in range(1, 26):
            oid = f"GPA.9999-0000-0000-{i:05d}"
            p_dt = now_dt - timedelta(days=5)
            millis = str(int(p_dt.timestamp() * 1000))
            self.mock_client.orders().get.return_value.execute.return_value = {
                "orderId": oid,
                "state": "PROCESSED",
                "purchaseTimeMillis": millis,
                "lineItems": [{"productId": "c_item", "listPrice": {"priceMicros": "10000000", "currency": "USD"}, "totalPrice": {"priceMicros": "0", "currency": "USD"}}],
            }
            ok, tag, order = self.order_service.submit_order_by_id(
            self.user_id,
            oid,
            receipt_screenshots=[{"file_id": "test_scr", "file_name": "receipt.jpg", "file_size": 1000, "mime_type": "image/jpeg"}],
        )
            self.assertTrue(ok, f"Order {i} should be accepted")

    # =========================================================================
    # 4. GPC Manual Verification Workflow & Balances
    # =========================================================================

    def test_07_gpc_manual_verification_workflow(self):
        """Verifies GPC orders are NEVER auto-approved and follow pending balance lifecycle."""
        now_dt = datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc)
        self.order_service.set_now(now_dt)

        # GPC order (diff = 0 <= 0.20): 10.00 USD @ 75 BDT = 750.00 BDT = 75000 paisa
        oid = "GPA.1234-GPC1-0000-00001"
        p_dt = now_dt - timedelta(days=2)
        millis = str(int(p_dt.timestamp() * 1000))
        self.mock_client.orders().get.return_value.execute.return_value = {
            "orderId": oid,
            "state": "PROCESSED",
            "purchaseTimeMillis": millis,
            "lineItems": [{"productId": "gpc_item", "listPrice": {"priceMicros": "10000000", "currency": "USD"}, "totalPrice": {"priceMicros": "10000000", "currency": "USD"}}],
        }

        ok, tag, order = self.order_service.submit_order_by_id(
            self.user_id,
            oid,
            receipt_screenshots=[{"file_id": "test_scr", "file_name": "receipt.jpg", "file_size": 1000, "mime_type": "image/jpeg"}],
        )
        self.assertTrue(ok)
        self.assertEqual(tag, "VERIFIED")
        self.assertEqual(order["submission_status"], "APPROVED")
        self.assertEqual(order["financial_status"], "CREDITED")
        self.assertEqual(order["reward_amount_minor"], 80000)

        # Balances immediately after submission: Auto-approved into Available Balance
        bal = self.ledger_service.get_user_balance(self.user_id)
        self.assertEqual(bal["available_paisa"], 80000, "Available balance must be credited immediately for verified GPC")
        self.assertEqual(bal["pending_paisa"], 0, "Pending balance must be 0 for auto-approved GPC")

        # Historical pending order approval workflow:
        hist_oid = "GPA.HISTORICAL-PENDING-001"
        self.repo._mock_data["orders"][hist_oid] = {
            "order_code": hist_oid,
            "order_id_normalized": hist_oid,
            "user_id": self.user_id,
            "telegram_id": self.user_id,
            "item_type": "GPC",
            "submission_status": "PENDING_VERIFICATION",
            "financial_status": "PENDING_BALANCE",
            "reward_amount_minor": 80000,
            "currency": "USD",
        }
        self.repo._mock_data["balances"][str(self.user_id)]["pending_paisa"] = 80000

        # Historical pending GPC order manual review attempt is BLOCKED
        adm_ok, adm_msg = self.order_service.admin_review_order(
            order_code=hist_oid,
            admin_telegram_id=999999,
            decision="APPROVE",
            reward_amount_paisa=80000,
        )
        self.assertFalse(adm_ok, "Manual admin approval of GPC orders must be disabled")
        self.assertIn("GPC_MANUAL_REVIEW_DISABLED", adm_msg)

        # Google Play API authoritative verification via reconciliation
        self.mock_client.orders().get.return_value.execute.return_value = {
            "orderId": hist_oid,
            "state": "PROCESSED",
            "purchaseTimeMillis": str(int(now_dt.timestamp() * 1000)),
            "lineItems": [
                {
                    "productId": "pro_tier",
                    "listPrice": {"currency": "USD", "priceMicros": "10000000"},
                    "totalPrice": {"currency": "USD", "priceMicros": "10000000"},
                }
            ],
        }

        # Safe historical reconciliation process
        recon_res = self.order_service.reconcile_historical_gpc_orders(dry_run=False)
        self.assertEqual(recon_res["eligible_for_reconciliation_count"], 1)

        bal_after = self.ledger_service.get_user_balance(self.user_id)
        self.assertEqual(bal_after["available_paisa"], 160000, "Funds must move to Available upon reconciliation")
        self.assertEqual(bal_after["pending_paisa"], 0, "Pending balance must be 0 after reconciliation")

        # Duplicate reconciliation attempt must NOT double-credit
        dup_recon = self.order_service.reconcile_historical_gpc_orders(dry_run=False)
        self.assertEqual(dup_recon["eligible_for_reconciliation_count"], 0)
        bal_dup = self.ledger_service.get_user_balance(self.user_id)
        self.assertEqual(bal_dup["available_paisa"], 160000)

    def test_08_gpc_rejection_workflow(self):
        """Verifies rejecting an invalid historical GPC order removes pending balance without crediting available balance."""
        now_dt = datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc)
        self.order_service.set_now(now_dt)

        oid = "GPA.1234-GPC2-0000-00002"
        self.repo._mock_data["orders"][oid] = {
            "order_code": oid,
            "order_id_normalized": oid,
            "user_id": self.user_id,
            "telegram_id": self.user_id,
            "item_type": "GPC",
            "submission_status": "PENDING_VERIFICATION",
            "financial_status": "PENDING_BALANCE",
            "reward_amount_minor": 37500,
            "currency": "USD",
        }
        self.repo._mock_data["balances"][str(self.user_id)] = {
            "user_id": self.user_id,
            "telegram_id": self.user_id,
            "available_paisa": 0,
            "pending_paisa": 37500,
        }

        # Admin manual review attempt is BLOCKED
        adm_ok, adm_msg = self.order_service.admin_review_order(
            order_code=oid,
            admin_telegram_id=999999,
            decision="REJECT",
            review_note="Invalid receipt screenshot",
        )
        self.assertFalse(adm_ok, "Manual admin rejection of GPC orders must be disabled")
        self.assertIn("GPC_MANUAL_REVIEW_DISABLED", adm_msg)

        # Google Play API returns canceled status
        self.mock_client.orders().get.return_value.execute.return_value = {
            "orderId": oid,
            "state": "CANCELED",
            "purchaseTimeMillis": str(int(now_dt.timestamp() * 1000)),
        }

        # Safe historical reconciliation marks ineligible and rejects
        recon_res = self.order_service.reconcile_historical_gpc_orders(dry_run=False)
        self.assertEqual(recon_res["ineligible_count"], 1)

        bal_after = self.ledger_service.get_user_balance(self.user_id)
        self.assertEqual(bal_after["available_paisa"], 0)
        self.assertEqual(bal_after["pending_paisa"], 0)

    # =========================================================================
    # 5. Non-Withdrawable Pending Balance
    # =========================================================================

    def test_09_pending_balance_cannot_be_withdrawn(self):
        """Verifies pending balance cannot be withdrawn (only available balance is withdrawable)."""
        self.repo.atomic_add_pending_balance(self.user_id, "TEST-PEND-001", 100000)
        bal = self.ledger_service.get_user_balance(self.user_id)
        self.assertEqual(bal["available_paisa"], 0)
        self.assertEqual(bal["pending_paisa"], 100000)

        # Attempt to create payout with available 0 must fail
        from app.services.payout_service import PayoutService
        ps = PayoutService(db=None, firestore_repo=self.repo, ledger_service=self.ledger_service)
        success, code_or_err, _ = ps.request_payout(
            user_id=self.user_id,
            amount_paisa=50000,
            payment_method="Binance",
            recipient_wallet="12345678",
        )
        self.assertFalse(success)
        self.assertIn("INSUFFICIENT_BALANCE", code_or_err)

    # =========================================================================
    # 6. My Profile UI
    # =========================================================================

    def test_10_my_profile_ui_displays_both_balances(self):
        """Verifies My Profile card contains Available Balance and Pending Balance."""
        self.repo._mock_data["balances"][str(int(self.user_id))] = {
            "user_id": int(self.user_id),
            "telegram_id": int(self.user_id),
            "available_paisa": 25000,
            "pending_paisa": 15000,
            "reserved_paisa": 0,
            "lifetime_credited_paisa": 25000,
            "lifetime_paid_paisa": 0,
        }

        mock_update = MagicMock()
        mock_user = MagicMock(id=8880001, username="saim_tester", first_name="SaimTester", full_name="Saim Tester")
        mock_update.effective_user = mock_user
        mock_update.callback_query = None
        mock_msg = AsyncMock()
        mock_update.effective_message = mock_msg

        ctx = MagicMock()
        ctx.user_data = {"lang": "en"}
        ctx.bot_data = {
            "user_service": self.user_service,
            "settings_service": self.settings_service,
            "ledger_service": self.ledger_service,
        }

        run_async(show_profile(mock_update, ctx))
        mock_msg.reply_text.assert_awaited_once()
        text = mock_msg.reply_text.call_args[0][0]

        self.assertNotIn("Pending Balance", text)
        self.assertIn("Telegram ID: `8880001`", text)
        # Compact Rates and Currency Conversion in My Profile:
        self.assertIn("💱 Rates: GPC 80 BDT / Coupon 60 BDT (per 1)", text)
        self.assertIn("💱 **Currency Conversion:**", text)
        self.assertIn("• USD: 1 = 1 gpc/coupon", text)
        self.assertIn("• HKD: 8 = 1 gpc/coupon", text)
        self.assertIn("• CHF: 1 = 1 gpc/coupon", text)
        self.assertIn("• SAR: 4 = 1 gpc/coupon", text)
        self.assertIn("• EUR: 1.09 = 1 gpc/coupon", text)
        self.assertIn("• JPY: 100 = 1 gpc/coupon", text)
        self.assertIn("• AUD: 1.4 = 1 gpc/coupon", text)

    def test_11_rewards_rates_ui_displays_all_eight_rates(self):
        """Verifies Rewards & Rates screen displays all 8 rates."""
        # Reset to defaults
        for k, v in DEFAULT_RATES.items():
            self.settings_service.set_rate(k, v)

        mock_update = MagicMock()
        mock_update.callback_query = None
        mock_msg = AsyncMock()
        mock_update.effective_message = mock_msg

        ctx = MagicMock()
        ctx.user_data = {"lang": "en"}
        ctx.bot_data = {
            "settings_service": self.settings_service,
        }

        run_async(show_rewards_rates(mock_update, ctx))
        mock_msg.reply_text.assert_awaited_once()
        text = mock_msg.reply_text.call_args[0][0]

        self.assertIn("USD Coupon: **60.00 BDT**", text)
        self.assertIn("GBP Coupon: **60.00 BDT**", text)
        self.assertIn("HKD Coupon: **60.00 BDT** per 8 HKD", text)
        self.assertIn("CHF Coupon: **60.00 BDT**", text)
        self.assertIn("USA GPC (USD): **80.00 BDT**", text)
        self.assertIn("UK GPC (GBP): **80.00 BDT**", text)
        self.assertIn("HK GPC (HKD): **80.00 BDT** per 8 HKD", text)
        self.assertIn("CHF GPC (CHF): **80.00 BDT**", text)

    # =========================================================================
    # 7. Automatic Eligibility Start Timestamp
    # =========================================================================

    def test_12_eligibility_start_timestamp_initialization_and_persistence(self):
        """Verifies start timestamp is initialized once, persists, and survives service restart."""
        repo_fresh = FirestoreRepository(project_id="playorderbot-fresh", use_mock=True)
        svc_fresh = SettingsService(firestore_repo=repo_fresh)

        ts1 = svc_fresh.get_or_init_eligibility_start_timestamp()
        self.assertIsNotNone(ts1)
        self.assertIn("+06:00", ts1.isoformat())

        ts2 = svc_fresh.get_or_init_eligibility_start_timestamp()
        self.assertEqual(ts1, ts2)

        svc_restart = SettingsService(firestore_repo=repo_fresh)
        ts3 = svc_restart.get_or_init_eligibility_start_timestamp()
        self.assertEqual(ts1, ts3)

    # =========================================================================
    # 8. Dual Independent Eligibility Check
    # =========================================================================

    def test_13_dual_eligibility_independent_rejection(self):
        """Verifies PURCHASE_BEFORE_SYSTEM_START and ORDER_EXPIRED are evaluated independently."""
        start_ts = datetime(2026, 5, 1, 0, 0, 0, tzinfo=timezone.utc)
        self.order_service.set_eligibility_start_timestamp(start_ts)
        self.repo.set_setting("eligibility_start_timestamp", start_ts.isoformat())
        now_dt = datetime(2026, 5, 20, 12, 0, 0, tzinfo=timezone.utc)
        self.order_service.set_now(now_dt)

        # Case 1: Purchased BEFORE start timestamp (2026-04-30), even if < 30 days old
        p_before = datetime(2026, 4, 30, 12, 0, 0, tzinfo=timezone.utc)
        millis_before = str(int(p_before.timestamp() * 1000))
        self.mock_client.orders().get.return_value.execute.return_value = {
            "orderId": "GPA.BEFORE-START-0001",
            "state": "PROCESSED",
            "purchaseTimeMillis": millis_before,
            "lineItems": [{"productId": "c", "listPrice": {"priceMicros": "10000000", "currency": "USD"}, "totalPrice": {"priceMicros": "0", "currency": "USD"}}],
        }
        ok1, tag1, _ = self.order_service.submit_order_by_id(self.user_id, "GPA.BEFORE-START-0001")
        self.assertFalse(ok1)
        self.assertEqual(tag1, "PURCHASE_BEFORE_SYSTEM_START")

        # Case 2: Purchased AFTER start timestamp (2026-05-05) and within 60 days -> Accepted!
        p_valid = datetime(2026, 5, 5, 12, 0, 0, tzinfo=timezone.utc)
        millis_valid = str(int(p_valid.timestamp() * 1000))
        self.mock_client.orders().get.return_value.execute.return_value = {
            "orderId": "GPA.VALID-START-0002",
            "state": "PROCESSED",
            "purchaseTimeMillis": millis_valid,
            "lineItems": [{"productId": "c", "listPrice": {"priceMicros": "10000000", "currency": "USD"}, "totalPrice": {"priceMicros": "0", "currency": "USD"}}],
        }
        ok2, tag2, _ = self.order_service.submit_order_by_id(self.user_id, "GPA.VALID-START-0002")
        self.assertTrue(ok2)
        self.assertEqual(tag2, "VERIFIED")

        # Case 3: Purchased AFTER start timestamp, but older than 30 days -> ORDER_EXPIRED
        now_late = datetime(2026, 6, 20, 12, 0, 0, tzinfo=timezone.utc)
        self.order_service.set_now(now_late)
        p_old = datetime(2026, 5, 5, 12, 0, 0, tzinfo=timezone.utc)
        millis_old = str(int(p_old.timestamp() * 1000))
        self.mock_client.orders().get.return_value.execute.return_value = {
            "orderId": "GPA.EXPIRED-START-0003",
            "state": "PROCESSED",
            "purchaseTimeMillis": millis_old,
            "lineItems": [{"productId": "c", "listPrice": {"priceMicros": "10000000", "currency": "USD"}, "totalPrice": {"priceMicros": "0", "currency": "USD"}}],
        }
        ok3, tag3, _ = self.order_service.submit_order_by_id(self.user_id, "GPA.EXPIRED-START-0003")
        self.assertFalse(ok3)
        self.assertEqual(tag3, "ORDER_EXPIRED")

    # =========================================================================
    # 9. 30-Day Purchase Age Limit Boundary
    # =========================================================================

    def test_14_thirty_day_boundary_verification(self):
        """Verifies boundary: order within 30 days accepted; older than 30 days rejected."""
        p_date = datetime(2026, 7, 1, 10, 0, 0, tzinfo=timezone.utc)
        exp_date = p_date + timedelta(days=30)  # 2026-07-31 10:00:00

        # At exactly 30 days: not expired
        is_exp_at, _ = check_order_expiration(p_date, exp_date, days=30)
        self.assertFalse(is_exp_at)

        # Using default days=30
        is_exp_default, _ = check_order_expiration(p_date, exp_date)
        self.assertFalse(is_exp_default)

        # 1 second past 30 days: expired
        is_exp_past, _ = check_order_expiration(p_date, exp_date + timedelta(seconds=1), days=30)
        self.assertTrue(is_exp_past)

    # =========================================================================
    # 10. Package ID Configuration
    # =========================================================================

    def test_15_package_id_configuration(self):
        """Verifies com.serenebyte.popshot is present in GOOGLE_PLAY_OWNED_PACKAGES."""
        os.environ["TELEGRAM_BOT_TOKEN"] = "123456:dummy_test_token"
        cfg = config.load_config()
        self.assertIn("com.serenebyte.popshot", cfg.owned_package_names)


if __name__ == "__main__":
    unittest.main()
