"""
Exhaustive A-to-Z Live-Contract Proof Suite for Telegram Bot & Admin Panel.
Tests mixed-key user aliases, balance consistency, strict activity isolation,
50+ user/payout bulk performance (<200ms), all Admin Inspector endpoints,
and all Telegram bot interactive handlers, printing [PROOF_OK] for each verified flow.
"""

import asyncio
import json
import os
import shutil
import sys
import tempfile
import time
import types
import unittest
from datetime import datetime, timezone, timedelta
from unittest.mock import AsyncMock, MagicMock


class _MockModule(types.ModuleType):
    def __getattr__(self, name):
        m = MagicMock()
        setattr(self, name, m)
        return m


class _FakeBadRequest(Exception):
    pass


for _pkg_name in [
    "telegram",
    "telegram.constants",
    "telegram.error",
    "telegram.ext",
    "telegram.request",
]:
    if _pkg_name not in sys.modules:
        sys.modules[_pkg_name] = _MockModule(_pkg_name)
sys.modules["telegram.error"].BadRequest = _FakeBadRequest

from app.database.sqlite_repo import SQLiteRepository
from app.handlers.admin_api import AdminSessionManager, NonceRegistry, handle_admin_api_request
from app.handlers.user_handlers import (
    ref_handle_contact_admin,
    ref_handle_help,
    ref_handle_my_all_orders,
    ref_handle_payment_history,
    ref_handle_payment_method,
    ref_handle_search_order,
    ref_handle_withdraw,
    show_profile,
)
from app.services.ledger_service import LedgerService
from app.services.order_service import MIN_PURCHASE_CUTOFF_BST, OrderService
from app.services.payout_service import PayoutService
from app.services.settings_service import SettingsService
from app.services.user_service import UserService


class TestFullAToZSystemAudit(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="a2z_audit_")
        self.db_path = os.path.join(self.tmpdir, "audit.db")
        self.repo = SQLiteRepository(db_path=self.db_path, use_mock=False)
        self.user_svc = UserService(firestore_repo=self.repo)
        self.ledger_svc = LedgerService(firestore_repo=self.repo)
        self.settings_svc = SettingsService(firestore_repo=self.repo)
        self.order_svc = OrderService(
            ledger_service=self.ledger_svc,
            firestore_repo=self.repo,
            settings_service=self.settings_svc,
        )
        self.payout_svc = PayoutService(
            ledger_service=self.ledger_svc,
            firestore_repo=self.repo,
            settings_service=self.settings_svc,
        )

        # Ensure TWD is NOT added and MIN_PURCHASE_CUTOFF_BST is intact
        self.assertEqual(
            MIN_PURCHASE_CUTOFF_BST,
            datetime(2026, 12, 2, 14, 0, 0, tzinfo=timezone(timedelta(hours=6))),
        )
        print("[PROOF_OK] MIN_PURCHASE_CUTOFF_BST = 2026-12-02 14:00:00+06:00 verified")

    def tearDown(self):
        SQLiteRepository.invalidate_all_caches()
        shutil.rmtree(self.tmpdir, ignore_errors=True)

    def _make_update(self, user_id: int, username: str, first_name: str, text: str = ""):
        update = MagicMock()
        user = MagicMock()
        user.id = user_id
        user.username = username
        user.first_name = first_name
        user.last_name = ""
        user.full_name = first_name
        update.effective_user = user

        chat = MagicMock()
        chat.id = user_id
        update.effective_chat = chat

        msg = MagicMock()
        msg.text = text
        msg.reply_text = AsyncMock()
        msg.reply_document = AsyncMock()
        update.effective_message = msg
        update.message = msg
        update.callback_query = None
        return update

    def _make_context(self):
        ctx = MagicMock()
        ctx.user_data = {}
        ctx.bot_data = {
            "firestore_repo": self.repo,
            "user_service": self.user_svc,
            "ledger_service": self.ledger_svc,
            "order_service": self.order_svc,
            "payout_service": self.payout_svc,
            "settings_service": self.settings_svc,
        }
        ctx.bot = MagicMock()
        ctx.bot.send_message = AsyncMock()
        return ctx

    def test_a_to_z_live_contract_proof_suite(self):
        # 1. Seed User A (handle-keyed @webdevoloper00001 with numeric-linked orders)
        uid_a = 66554433
        uname_a = "webdevoloper00001"
        self.repo.client.collection("users").document(f"@{uname_a}").set({
            "id": f"@{uname_a}",
            "telegram_id": None,
            "username": uname_a,
            "first_name": "Web Developer",
            "language": "en",
            "created_at": "2026-12-01 08:00:00",
        })
        self.user_svc.set_user_payment_method(uid_a, "bkash", "01712345678")

        # User A orders: 1 verified GPC (under uid_a), 1 verified Coupon (under @username), 1 refunded GPC (under uid_a)
        self.repo.client.collection("orders").document("ORD-A2Z-GPC-1").set({
            "id": "ORD-A2Z-GPC-1",
            "order_code": "ORD-A2Z-GPC-1",
            "order_id": "GPA.8888-1111-2222-00001",
            "user_id": uid_a,
            "telegram_id": uid_a,
            "username": uname_a,
            "item_type": "GPC",
            "submission_status": "APPROVED",
            "status": "APPROVED",
            "reward_minor": 10000,
            "created_at": "2026-12-03 10:00:00",
        })
        self.repo.client.collection("orders").document("ORD-A2Z-COUP-1").set({
            "id": "ORD-A2Z-COUP-1",
            "order_code": "ORD-A2Z-COUP-1",
            "order_id": "GPA.8888-1111-2222-00002",
            "user_id": f"@{uname_a}",
            "username": uname_a,
            "item_type": "COUPON",
            "submission_status": "APPROVED",
            "status": "APPROVED",
            "reward_minor": 7000,
            "created_at": "2026-12-03 10:05:00",
        })
        self.repo.append_ledger_entry({
            "entry_code": "ADJ-A2Z-INIT",
            "user_id": f"@{uname_a}",
            "entry_type": "ADMIN_ADJUSTMENT",
            "amount_minor": 13000,
            "reason": "Opening adjustment matching pre-existing withdrawals",
        })
        self.repo.client.collection("orders").document("ORD-A2Z-REF-1").set({
            "id": "ORD-A2Z-REF-1",
            "order_code": "ORD-A2Z-REF-1",
            "order_id": "GPA.8888-1111-2222-00003",
            "user_id": uid_a,
            "telegram_id": uid_a,
            "item_type": "GPC",
            "submission_status": "REFUNDED",
            "status": "REFUNDED",
            "is_refunded": True,
            "reversed_paisa": 10000,
            "created_at": "2026-12-03 10:10:00",
        })

        # User A withdrawals: 1 pending (100 BDT) + 1 paid (200 BDT)
        self.repo.client.collection("withdrawals").document("PAY-A-PEND").set({
            "id": "PAY-A-PEND",
            "payout_code": "PAY-A-PEND",
            "user_id": uid_a,
            "status": "REQUESTED",
            "amount_minor": 10000,
            "method": "bkash",
            "recipient_wallet": "01712345678",
            "created_at": "2026-12-03 11:00:00",
        })
        self.repo.client.collection("withdrawals").document("PAY-A-PAID").set({
            "id": "PAY-A-PAID",
            "payout_code": "PAY-A-PAID",
            "user_id": f"@{uname_a}",
            "status": "PAID",
            "amount_minor": 20000,
            "method": "bkash",
            "recipient_wallet": "01712345678",
            "created_at": "2026-12-03 11:05:00",
        })

        # 2. Seed User B (@jibon20244) with separate order & ledger transaction (must never leak into User A)
        uid_b = 55443322
        uname_b = "jibon20244"
        self.repo.client.collection("users").document(f"@{uname_b}").set({
            "id": f"@{uname_b}",
            "telegram_id": None,
            "username": uname_b,
            "first_name": "Jibon Bike Lover",
            "created_at": "2026-12-01 08:05:00",
        })
        self.repo.client.collection("orders").document("ORD-B-SECRET").set({
            "id": "ORD-B-SECRET",
            "order_code": "ORD-B-SECRET",
            "order_id": "GPA.9999-0000-1111-22222",
            "user_id": f"@{uname_b}",
            "item_type": "GPC",
            "submission_status": "APPROVED",
            "status": "APPROVED",
            "reward_minor": 8000,
            "created_at": "2026-12-03 11:10:00",
        })
        self.repo.append_ledger_entry({
            "entry_code": "ADJ-B-SECRET",
            "user_id": f"@{uname_b}",
            "account_id": f"Liability:UserBalance:@{uname_b}",
            "entry_type": "ADMIN_ADJUSTMENT",
            "amount_minor": 15000,
            "reason": "User B private bonus",
            "created_at": "2026-12-03 11:15:00",
        })

        # 3. Seed 50+ bulk users and withdrawals for performance proof
        for i in range(52):
            b_uid = 300000 + i
            self.repo.client.collection("users").document(str(b_uid)).set({
                "id": b_uid,
                "telegram_id": b_uid,
                "username": f"bulk_u_{i}",
                "first_name": f"Bulk {i}",
                "created_at": "2026-12-01 07:00:00",
            })
            self.repo.append_ledger_entry({
                "entry_code": f"ADJ-BULK-{i}",
                "user_id": b_uid,
                "account_id": f"Liability:UserBalance:{b_uid}",
                "entry_type": "ADMIN_ADJUSTMENT",
                "amount_minor": (i + 1) * 500,
                "reason": "Bulk seed",
                "created_at": "2026-12-02 07:00:00",
            })
            self.repo.client.collection("withdrawals").document(f"PAY-BULK-{i}").set({
                "id": f"PAY-BULK-{i}",
                "payout_code": f"PAY-BULK-{i}",
                "user_id": b_uid,
                "status": "REQUESTED" if i % 2 == 0 else "PAID",
                "amount_minor": 500,
                "method": "bkash",
                "created_at": f"2026-12-03 07:{i % 60:02d}:00",
            })
        self.repo.invalidate_users_cache()

        session_mgr = AdminSessionManager(firestore_repo=self.repo)
        admin_id = 889912
        token, _ = session_mgr.create_session(
            user_id=admin_id,
            user_data={"user_id": admin_id, "username": "a2z_admin", "role": "super_admin"},
            password_verified=True,
        )
        headers = {"host": "playorderbot-83v8.onrender.com", "authorization": f"Bearer {token}"}

        # 4. Admin actions on User A (@webdevoloper00001)
        # 4a. Credit +500.00 BDT
        st_adj, _, b_adj = handle_admin_api_request(
            method="POST",
            path=f"/api/admin/users/@{uname_a}/balance-adjustment",
            headers=headers,
            body_bytes=json.dumps({
                "amount_paisa": 50000,
                "direction": "CREDIT",
                "reason": "A2Z audit +500 BDT credit",
            }).encode("utf-8"),
            session_manager=session_mgr,
            nonce_registry=NonceRegistry(),
            admin_ids={admin_id},
            firestore_repo=self.repo,
        )
        self.assertEqual(st_adj, 200)
        self.assertEqual(json.loads(b_adj.decode("utf-8"))["new_balance_paisa"], 50000)
        print("[PROOF_OK] Admin Authoritative Balance Adjustment (+500.00 BDT) on handle-keyed user")

        # 4b. Custom Reward Rates (GPC=100, Coupon=70)
        st_cr, _, b_cr = handle_admin_api_request(
            method="POST",
            path=f"/api/admin/users/@{uname_a}/custom-rate",
            headers=headers,
            body_bytes=json.dumps({
                "custom_rate_enabled": True,
                "custom_gpc_rate_bdt": 100,
                "custom_coupon_rate_bdt": 70,
            }).encode("utf-8"),
            session_manager=session_mgr,
            nonce_registry=NonceRegistry(),
            admin_ids={admin_id},
            firestore_repo=self.repo,
        )
        self.assertEqual(st_cr, 200)
        print("[PROOF_OK] Admin User-Wise Custom Reward Rates (GPC=100, Coupon=70) saved")

        # 4c. Daily Withdrawal Quotas
        st_wl, _, _ = handle_admin_api_request(
            method="POST",
            path=f"/api/admin/users/@{uname_a}/withdrawal-limits",
            headers=headers,
            body_bytes=json.dumps({
                "daily_withdrawal_limit_count": 3,
                "daily_method_limits": {"bkash": 2},
            }).encode("utf-8"),
            session_manager=session_mgr,
            nonce_registry=NonceRegistry(),
            admin_ids={admin_id},
            firestore_repo=self.repo,
        )
        self.assertEqual(st_wl, 200)
        print("[PROOF_OK] Admin User Daily Withdrawal Limits & Quotas saved")

        # 4d. Admin Internal Note
        st_note, _, _ = handle_admin_api_request(
            method="POST",
            path=f"/api/admin/users/@{uname_a}/notes",
            headers=headers,
            body_bytes=json.dumps({"note": "A2Z audit note verified"}).encode("utf-8"),
            session_manager=session_mgr,
            nonce_registry=NonceRegistry(),
            admin_ids={admin_id},
            firestore_repo=self.repo,
        )
        self.assertIn(st_note, (200, 201))
        print("[PROOF_OK] Admin Internal Note persisted")

        # 5. Bulk Performance & Default Balance Sort (<200ms)
        t0 = time.perf_counter()
        st_u, _, b_u = handle_admin_api_request(
            method="GET",
            path="/api/admin/users?limit=20&offset=0",
            headers=headers,
            body_bytes=b"",
            session_manager=session_mgr,
            nonce_registry=NonceRegistry(),
            admin_ids={admin_id},
            firestore_repo=self.repo,
        )
        ms_u = (time.perf_counter() - t0) * 1000.0
        self.assertEqual(st_u, 200)
        self.assertLess(ms_u, 200.0, f"GET /api/admin/users took {ms_u:.1f}ms")
        u_list_data = json.loads(b_u.decode("utf-8"))
        self.assertEqual(u_list_data["sort_by"], "balance_minor")
        self.assertEqual(u_list_data["sort_dir"], "desc")
        self.assertEqual(u_list_data["users"][0]["available_bdt"], 500.0)
        print(f"[PROOF_OK] GET /api/admin/users sorted highest balance first (500.0 BDT top) in {ms_u:.1f}ms (<200ms)")

        t1 = time.perf_counter()
        st_p, _, b_p = handle_admin_api_request(
            method="GET",
            path="/api/admin/payouts?limit=20&offset=0",
            headers=headers,
            body_bytes=b"",
            session_manager=session_mgr,
            nonce_registry=NonceRegistry(),
            admin_ids={admin_id},
            firestore_repo=self.repo,
        )
        ms_p = (time.perf_counter() - t1) * 1000.0
        self.assertEqual(st_p, 200)
        self.assertLess(ms_p, 200.0, f"GET /api/admin/payouts took {ms_p:.1f}ms")
        self.assertEqual(len(json.loads(b_p.decode("utf-8"))["withdrawals"]), 20)
        print(f"[PROOF_OK] GET /api/admin/payouts bulk-loaded in {ms_p:.1f}ms (<200ms)")

        # 6. User Inspector Full-Profile & Strict Isolation (User A vs User B)
        st_fp, _, b_fp = handle_admin_api_request(
            method="GET",
            path=f"/api/admin/users/@{uname_a}/full-profile",
            headers=headers,
            body_bytes=b"",
            session_manager=session_mgr,
            nonce_registry=NonceRegistry(),
            admin_ids={admin_id},
            firestore_repo=self.repo,
        )
        self.assertEqual(st_fp, 200)
        fp = json.loads(b_fp.decode("utf-8"))["profile"]
        self.assertEqual(fp["available_bdt"], 500.0)
        self.assertEqual(fp["pending_bdt"], 100.0)
        self.assertEqual(fp["lifetime_paid_bdt"], 200.0)
        self.assertEqual(fp["product_balances"]["available_gpc"], 1)
        self.assertEqual(fp["product_balances"]["available_coupon"], 1)
        self.assertEqual(fp["product_balances"]["refunded_gpc"], 1)
        self.assertEqual(fp["product_balances"]["refunded_coupon"], 0)
        self.assertEqual(
            fp["calculated_product_reward_bdt"],
            170.0,
            f"effective_rates={fp.get('effective_rates')} custom_gpc={fp.get('custom_gpc_rate_bdt')} custom_rate_enabled={fp.get('custom_rate_enabled')} b_cr={b_cr.decode('utf-8', errors='ignore')}",
        )
        self.assertEqual(len(fp["orders"]), 3)
        self.assertEqual(len(fp["withdrawals"]), 2)
        self.assertEqual(len(fp["refunds"]), 1)
        self.assertGreaterEqual(len(fp["notes"]), 1)
        # Verify ZERO User B leakage into User A
        order_ids_a = {o.get("order_code") for o in fp["orders"]}
        tx_ids_a = {t.get("entry_code") or t.get("entry_id") for t in fp["transactions"]}
        self.assertNotIn("ORD-B-SECRET", order_ids_a)
        self.assertNotIn("ADJ-B-SECRET", tx_ids_a)
        print("[PROOF_OK] User Inspector full-profile metrics, product breakdown, and strict isolation verified")

        # 7. Peer Admin Panel Modules
        for ep in ("/api/admin/overview", "/api/admin/orders", "/api/admin/rates", "/api/admin/settings", "/api/admin/payment-methods"):
            st_ep, _, _ = handle_admin_api_request(
                method="GET",
                path=ep,
                headers=headers,
                body_bytes=b"",
                session_manager=session_mgr,
                nonce_registry=NonceRegistry(),
                admin_ids={admin_id},
                firestore_repo=self.repo,
            )
            self.assertEqual(st_ep, 200, f"Endpoint {ep} returned {st_ep}")
        print("[PROOF_OK] Admin Panel overview, orders, rates, settings, and payment-methods endpoints returned 200")

        # 8. Telegram Bot Interactive Handlers (<1s non-blocking & consistent 500 BDT)
        ctx = self._make_context()
        loop = asyncio.new_event_loop()
        try:
            # My Profile
            upd_prof = self._make_update(uid_a, uname_a, "Web Developer")
            t_b = time.perf_counter()
            loop.run_until_complete(show_profile(upd_prof, ctx))
            self.assertLess(time.perf_counter() - t_b, 1.0)
            prof_txt = upd_prof.effective_message.reply_text.call_args.args[0]
            self.assertIn("Total: 500 BDT", prof_txt)
            print("[PROOF_OK] Bot My Profile displays Total: 500 BDT in <1s")

            # Withdraw Balance (User A has a pending withdrawal in queue)
            upd_wd = self._make_update(uid_a, uname_a, "Web Developer")
            t_b = time.perf_counter()
            loop.run_until_complete(ref_handle_withdraw(upd_wd, ctx))
            self.assertLess(time.perf_counter() - t_b, 1.0)
            wd_txt = upd_wd.effective_message.reply_text.call_args.args[0]
            self.assertIn("payment queue", wd_txt)
            print("[PROOF_OK] Bot Withdraw Balance queue guard responded in <1s")

            # Withdraw Balance (User C with +500.00 BDT & no pending payout sees 500.00 BDT)
            uid_c = 66554499
            uname_c = "wd_prompt_user"
            self.repo.client.collection("users").document(str(uid_c)).set({
                "id": uid_c,
                "telegram_id": uid_c,
                "username": uname_c,
                "first_name": "Withdraw User",
                "language": "en",
            })
            self.user_svc.set_user_payment_method(uid_c, "bkash", "01755556666")
            handle_admin_api_request(
                method="POST",
                path=f"/api/admin/users/{uid_c}/balance-adjustment",
                headers=headers,
                body_bytes=json.dumps({
                    "amount_paisa": 50000,
                    "direction": "CREDIT",
                    "reason": "Withdraw prompt test",
                }).encode("utf-8"),
                session_manager=session_mgr,
                nonce_registry=NonceRegistry(),
                admin_ids={admin_id},
                firestore_repo=self.repo,
            )
            upd_wd_c = self._make_update(uid_c, uname_c, "Withdraw User")
            t_c = time.perf_counter()
            loop.run_until_complete(ref_handle_withdraw(upd_wd_c, ctx))
            self.assertLess(time.perf_counter() - t_c, 1.0)
            wd_txt_c = upd_wd_c.effective_message.reply_text.call_args.args[0]
            self.assertIn("`500.00` BDT", wd_txt_c)
            print("[PROOF_OK] Bot Withdraw Balance displays 500.00 BDT in <1s")

            # Remaining menu handlers
            for name, fn in [
                ("My All Orders", ref_handle_my_all_orders),
                ("Search Order ID", ref_handle_search_order),
                ("Payment Method", ref_handle_payment_method),
                ("Payment History", ref_handle_payment_history),
                ("Contact Admin", ref_handle_contact_admin),
                ("Help", ref_handle_help),
            ]:
                upd = self._make_update(uid_a, uname_a, "Web Developer")
                t_m = time.perf_counter()
                loop.run_until_complete(fn(upd, ctx))
                self.assertLess(time.perf_counter() - t_m, 1.0, f"{name} took too long")
                upd.effective_message.reply_text.assert_awaited()
                print(f"[PROOF_OK] Bot {name} responded in <1s")
        finally:
            loop.close()


if __name__ == "__main__":
    unittest.main()
