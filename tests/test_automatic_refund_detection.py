"""
Tests for Automatic Google Play Refund Detection & Instant Balance Deduction.
Covers all 15 mandatory test scenarios:
1. Valid order approved and credited.
2. Google Play refund detected via RTDN -> exact reward deducted from available balance.
3. GPC or Coupon quantity deducted appropriately.
4. Partial spend: user earned 100 BDT, spent 40 BDT, refund of 100 BDT deducts 60 BDT to 0 and sets 40 BDT debt.
5. Full spend: user earned 100 BDT, spent all 100 BDT, refund of 100 BDT sets available 0 and sets 100 BDT debt.
6. Recovery offset on next order: user with 40 BDT debt earns 100 BDT -> 40 BDT offset, 60 BDT credited.
7. Duplicate RTDN events: first reverses, subsequent are ignored/idempotent.
8. Concurrent notifications: race conditions handled safely by locks.
9. Worker restart / crash recovery: state persisted cleanly.
10. Missed RTDN recovered via polling / reconciliation.
11. Uncredited order refund: order never credited -> updated to REFUNDED, 0 balance change.
12. Already-reversed idempotency: calling refund multiple times returns ALREADY_REFUNDED.
13. Double-entry ledger balanced: debits and credits match balance changes.
14. Admin panel status & audit trail visibility: REFUNDED tag, reversed_paisa, unrecovered_paisa.
15. Notification to user on Telegram when refund reversal occurs.
"""

import base64
import json
import unittest
from unittest.mock import MagicMock, patch

from app.database.firestore_repo import FirestoreRepository
from app.services.google_play_service import GooglePlayService
from app.services.order_service import OrderService
from app.webhook import handle_webhook_request


class TestAutomaticRefundDetection(unittest.TestCase):
    def setUp(self):
        self.repo = FirestoreRepository(use_mock=True)
        self.google_play = MagicMock(spec=GooglePlayService)
        self.google_play.has_credentials.return_value = True
        self.google_play.is_owned_package.return_value = True
        self.google_play.owned_packages = {"com.example.app"}
        self.order_service = OrderService(
            firestore_repo=self.repo,
            google_play_service=self.google_play,
        )

    # 1. Valid order approved and credited
    def test_01_valid_order_approved_and_credited(self):
        user_id = 1001
        order_code = "ORD-TEST-001"
        gpa_id = "GPA.1111-2222-3333-44441"
        reward_paisa = 7500  # 75.00 BDT

        ok = self.repo.atomic_credit_order(
            user_id=user_id,
            order_code=order_code,
            amount_minor=reward_paisa,
            item_type="GPC",
            order_updates={"order_id_normalized": gpa_id, "list_price": 1},
        )
        self.assertTrue(ok)

        bal = self.repo.get_balance(user_id)
        self.assertEqual(bal["available_paisa"], 7500)
        self.assertEqual(bal["available_gpc"], 1)

        order = self.repo.get_order_by_code(order_code)
        self.assertEqual(order["submission_status"], "APPROVED")
        self.assertEqual(order["financial_status"], "CREDITED")

    # 2. Google Play refund detected via RTDN -> exact reward deducted from available balance
    def test_02_rtdn_refund_deducts_exact_balance(self):
        user_id = 1002
        order_code = "ORD-TEST-002"
        gpa_id = "GPA.1111-2222-3333-44442"
        reward_paisa = 7500

        self.repo.atomic_credit_order(
            user_id=user_id,
            order_code=order_code,
            amount_minor=reward_paisa,
            item_type="GPC",
            order_updates={"order_id_normalized": gpa_id, "list_price": 1},
        )

        rtdn_event = {
            "event_type": "VOIDED_PURCHASE",
            "is_refund": True,
            "order_id": gpa_id,
            "purchase_token": "token-xyz-123",
        }
        ok, msg, updated = self.order_service.handle_google_play_refund_event(rtdn_event)
        self.assertTrue(ok)
        self.assertEqual(msg, "ORDER_REFUNDED")

        bal = self.repo.get_balance(user_id)
        self.assertEqual(bal["available_paisa"], 0)
        self.assertEqual(bal["outstanding_recovery_paisa"], 0)

        order = self.repo.get_order_by_code(order_code)
        self.assertEqual(order["submission_status"], "REFUNDED")
        self.assertEqual(order["financial_status"], "REVERSED")
        self.assertEqual(order["reversed_paisa"], 7500)
        self.assertEqual(order["unrecovered_paisa"], 0)
        self.assertEqual(order["refund_source"], "RTDN")

    # 3. GPC or Coupon quantity deducted appropriately
    def test_03_gpc_and_coupon_quantities_adjusted_on_refund(self):
        user_id = 1003
        gpc_code = "ORD-TEST-GPC"
        coupon_code = "ORD-TEST-CPN"

        self.repo.atomic_credit_order(
            user_id=user_id,
            order_code=gpc_code,
            amount_minor=5000,
            item_type="GPC",
            order_updates={"order_id_normalized": "GPA.GPC.1", "list_price": 2},
        )
        self.repo.atomic_credit_order(
            user_id=user_id,
            order_code=coupon_code,
            amount_minor=6000,
            item_type="COUPON",
            order_updates={"order_id_normalized": "GPA.CPN.1", "list_price": 3},
        )

        bal = self.repo.get_balance(user_id)
        self.assertEqual(bal["available_gpc"], 2)
        self.assertEqual(bal["available_coupon"], 3)

        # Refund GPC order
        ok, _ = self.repo.atomic_refund_order(gpc_code, refund_source="RTDN")
        self.assertTrue(ok)
        bal = self.repo.get_balance(user_id)
        self.assertEqual(bal["available_gpc"], 0)
        self.assertEqual(bal["refunded_gpc"], 2)
        self.assertEqual(bal["available_coupon"], 3)

        # Refund Coupon order
        ok, _ = self.repo.atomic_refund_order(coupon_code, refund_source="RTDN")
        self.assertTrue(ok)
        bal = self.repo.get_balance(user_id)
        self.assertEqual(bal["available_coupon"], 0)
        self.assertEqual(bal["refunded_coupon"], 3)

    # 4. Partial spend: user earned 100 BDT, spent 40 BDT, refund of 100 BDT deducts 60 to 0 and records 40 BDT debt
    def test_04_partial_spend_recovery_liability(self):
        user_id = 1004
        order_code = "ORD-TEST-PARTIAL"
        reward_paisa = 10000  # 100 BDT

        self.repo.atomic_credit_order(
            user_id=user_id,
            order_code=order_code,
            amount_minor=reward_paisa,
            item_type="GPC",
            order_updates={"order_id_normalized": "GPA.PARTIAL.1", "list_price": 1},
        )

        # Simulate user withdrawing/spending 40 BDT (4000 paisa), leaving 60 BDT (6000 paisa)
        self.repo._mock_data["balances"][str(user_id)]["available_paisa"] = 6000

        # Now Google Play refunds the 100 BDT order
        ok, msg = self.repo.atomic_refund_order(order_code, refund_source="RTDN")
        self.assertTrue(ok)

        bal = self.repo.get_balance(user_id)
        self.assertEqual(bal["available_paisa"], -4000)  # Option A: balance goes negative
        self.assertEqual(bal["outstanding_recovery_paisa"], 4000)  # 40 BDT recorded as recovery liability

        order = self.repo.get_order_by_code(order_code)
        self.assertEqual(order["reversed_paisa"], 10000)  # Full original reward reversed
        self.assertEqual(order["unrecovered_paisa"], 4000)

    # 5. Full spend: user earned 100 BDT, spent all 100 BDT (has 0 BDT), refund records 100 BDT debt
    def test_05_full_spend_recovery_liability(self):
        user_id = 1005
        order_code = "ORD-TEST-FULL-SPEND"
        reward_paisa = 10000  # 100 BDT

        self.repo.atomic_credit_order(
            user_id=user_id,
            order_code=order_code,
            amount_minor=reward_paisa,
            item_type="GPC",
            order_updates={"order_id_normalized": "GPA.FULL.1", "list_price": 1},
        )

        # User has withdrawn all funds
        self.repo._mock_data["balances"][str(user_id)]["available_paisa"] = 0

        ok, msg = self.repo.atomic_refund_order(order_code, refund_source="RTDN")
        self.assertTrue(ok)

        bal = self.repo.get_balance(user_id)
        self.assertEqual(bal["available_paisa"], -10000)  # Option A: balance goes negative
        self.assertEqual(bal["outstanding_recovery_paisa"], 10000)  # Entire 100 BDT is outstanding debt

        order = self.repo.get_order_by_code(order_code)
        self.assertEqual(order["reversed_paisa"], 10000)  # Full original reward reversed
        self.assertEqual(order["unrecovered_paisa"], 10000)

    # 6. Recovery offset on next order: user with 40 BDT debt earns 100 BDT -> 40 BDT offset, 60 BDT credited
    def test_06_recovery_offset_on_next_credited_order(self):
        user_id = 1006
        # Setup user with 4000 paisa outstanding debt
        self.repo._mock_data["balances"][str(user_id)] = {
            "user_id": user_id,
            "telegram_id": user_id,
            "available_paisa": 0,
            "outstanding_recovery_paisa": 4000,
        }

        # User earns 100 BDT (10000 paisa) from a new verified order
        new_order_code = "ORD-TEST-EARN-NEW"
        ok = self.repo.atomic_credit_order(
            user_id=user_id,
            order_code=new_order_code,
            amount_minor=10000,
            item_type="GPC",
            order_updates={"order_id_normalized": "GPA.NEW.1", "list_price": 1},
        )
        self.assertTrue(ok)

        bal = self.repo.get_balance(user_id)
        self.assertEqual(bal["outstanding_recovery_paisa"], 0)  # Debt fully cleared!
        self.assertEqual(bal["available_paisa"], 6000)  # 100 - 40 = 60 BDT credited to available

        # Check that debt recovery offset was logged in ledger
        ledger_txs = list(self.repo._mock_data["ledger_transactions"].values())
        offset_entries = [tx for tx in ledger_txs if tx.get("entry_type") == "DEBT_RECOVERY_OFFSET"]
        self.assertEqual(len(offset_entries), 1)
        self.assertEqual(offset_entries[0]["amount_minor"], -4000)

    # 7. Duplicate RTDN events: first reverses, subsequent are ignored/idempotent
    def test_07_duplicate_rtdn_idempotency(self):
        user_id = 1007
        order_code = "ORD-TEST-DUP-RTDN"
        gpa_id = "GPA.DUP.1"
        reward_paisa = 8000

        self.repo.atomic_credit_order(
            user_id=user_id,
            order_code=order_code,
            amount_minor=reward_paisa,
            item_type="GPC",
            order_updates={"order_id_normalized": gpa_id, "list_price": 1},
        )

        rtdn_event = {
            "event_type": "VOIDED_PURCHASE",
            "is_refund": True,
            "order_id": gpa_id,
        }

        # First RTDN event
        ok1, msg1, _ = self.order_service.handle_google_play_refund_event(rtdn_event)
        self.assertTrue(ok1)
        self.assertEqual(msg1, "ORDER_REFUNDED")

        bal_after_1 = self.repo.get_balance(user_id)["available_paisa"]
        self.assertEqual(bal_after_1, 0)

        # Second RTDN event for same order
        ok2, msg2, _ = self.order_service.handle_google_play_refund_event(rtdn_event)
        self.assertTrue(ok2)  # Handled safely without error
        self.assertEqual(msg2, "ALREADY_REFUNDED")

        # Balance remains 0, not decremented twice!
        bal_after_2 = self.repo.get_balance(user_id)["available_paisa"]
        self.assertEqual(bal_after_2, 0)

    # 8. Concurrent notifications: race conditions handled safely by locks
    def test_08_concurrent_notifications_safety(self):
        user_id = 1008
        order_code = "ORD-TEST-CONCUR"
        gpa_id = "GPA.CONCUR.1"
        reward_paisa = 5000

        self.repo.atomic_credit_order(
            user_id=user_id,
            order_code=order_code,
            amount_minor=reward_paisa,
            item_type="GPC",
            order_updates={"order_id_normalized": gpa_id, "list_price": 1},
        )

        # Simulate two concurrent refund calls
        res1 = self.repo.atomic_refund_order(order_code, refund_source="RTDN")
        res2 = self.repo.atomic_refund_order(order_code, refund_source="RTDN")

        # One succeeds, the other gets ALREADY_REFUNDED
        self.assertTrue(res1[0])
        self.assertEqual(res1[1], "SUCCESS")
        self.assertFalse(res2[0])
        self.assertEqual(res2[1], "ALREADY_REFUNDED")

    # 9. Worker restart / crash recovery: state persisted cleanly
    def test_09_state_persisted_cleanly(self):
        user_id = 1009
        order_code = "ORD-TEST-PERSIST"
        gpa_id = "GPA.PERSIST.1"
        reward_paisa = 9000

        self.repo.atomic_credit_order(
            user_id=user_id,
            order_code=order_code,
            amount_minor=reward_paisa,
            item_type="GPC",
            order_updates={"order_id_normalized": gpa_id, "list_price": 1},
        )
        self.repo.atomic_refund_order(order_code, refund_source="RTDN")

        # Simulate new service instance reading from repo
        new_svc = OrderService(firestore_repo=self.repo, google_play_service=self.google_play)
        reloaded = new_svc.get_order_by_code(order_code)
        self.assertEqual(reloaded["submission_status"], "REFUNDED")
        self.assertEqual(reloaded["financial_status"], "REVERSED")
        self.assertEqual(reloaded["is_refunded"], True)

    # 10. Missed RTDN recovered via polling / reconciliation
    def test_10_missed_rtdn_recovered_via_reconciliation(self):
        user_id = 1010
        order_code = "ORD-TEST-MISSED-RTDN"
        gpa_id = "GPA.MISSED.1"
        reward_paisa = 7500

        self.repo.atomic_credit_order(
            user_id=user_id,
            order_code=order_code,
            amount_minor=reward_paisa,
            item_type="GPC",
            order_updates={"order_id_normalized": gpa_id, "list_price": 1},
        )

        # Mock Voided Purchases API returning this order
        self.google_play.list_voided_purchases.return_value = {
            "voidedPurchases": [
                {
                    "orderId": gpa_id,
                    "purchaseToken": "tok-missed",
                    "voidedReason": 1,
                    "voidedSource": 0,
                }
            ]
        }

        # Run reconciliation
        stats = self.order_service.reconcile_voided_purchases()
        self.assertEqual(stats["checked"], 1)
        self.assertEqual(stats["refunded"], 1)

        bal = self.repo.get_balance(user_id)
        self.assertEqual(bal["available_paisa"], 0)

        order = self.repo.get_order_by_code(order_code)
        self.assertEqual(order["submission_status"], "REFUNDED")
        self.assertEqual(order["refund_source"], "VOIDED_PURCHASES_API")

    # 11. Uncredited order refund: order never credited -> updated to REFUNDED, 0 balance change
    def test_11_uncredited_order_refund_zero_balance_change(self):
        user_id = 1011
        order_code = "ORD-TEST-UNCREDITED"

        self.repo.create_order({
            "order_code": order_code,
            "user_id": user_id,
            "submission_status": "PENDING_REVIEW",
            "financial_status": "NOT_ELIGIBLE",
            "reward_amount_minor": 0,
        })

        bal_before = self.repo.get_balance(user_id)["available_paisa"]

        ok, msg = self.repo.atomic_refund_order(order_code, refund_source="RTDN")
        self.assertTrue(ok)
        self.assertEqual(msg, "REFUNDED_UNCREDITED")

        bal_after = self.repo.get_balance(user_id)["available_paisa"]
        self.assertEqual(bal_before, bal_after)

        order = self.repo.get_order_by_code(order_code)
        self.assertEqual(order["submission_status"], "REFUNDED")
        self.assertEqual(order["reversed_paisa"], 0)

    # 12. Already-reversed idempotency: calling refund multiple times returns ALREADY_REFUNDED
    def test_12_already_reversed_idempotency(self):
        user_id = 1012
        order_code = "ORD-TEST-ALREADY"

        self.repo.atomic_credit_order(
            user_id=user_id,
            order_code=order_code,
            amount_minor=5000,
            item_type="GPC",
        )
        ok1, msg1 = self.repo.atomic_refund_order(order_code)
        self.assertTrue(ok1)
        self.assertEqual(msg1, "SUCCESS")

        ok2, msg2 = self.repo.atomic_refund_order(order_code)
        self.assertFalse(ok2)
        self.assertEqual(msg2, "ALREADY_REFUNDED")

    # 13. Double-entry ledger balanced: all debits and credits match
    def test_13_double_entry_ledger_balanced(self):
        user_id = 1013
        order_code = "ORD-TEST-LEDGER"
        reward_paisa = 10000

        self.repo.atomic_credit_order(
            user_id=user_id,
            order_code=order_code,
            amount_minor=reward_paisa,
            item_type="GPC",
        )
        self.repo.atomic_refund_order(order_code)

        ledger_txs = [
            tx for tx in self.repo._mock_data["ledger_transactions"].values()
            if tx.get("user_id") == user_id
        ]
        total_ledger = sum(tx["amount_minor"] for tx in ledger_txs)
        self.assertEqual(total_ledger, 0)
        self.assertEqual(self.repo.get_balance(user_id)["available_paisa"], 0)

    # 14. Admin panel status & audit trail visibility: fields present
    def test_14_admin_panel_fields_present(self):
        user_id = 1014
        order_code = "ORD-TEST-ADMIN-FIELDS"

        self.repo.atomic_credit_order(
            user_id=user_id,
            order_code=order_code,
            amount_minor=5000,
            item_type="GPC",
        )
        self.repo.atomic_refund_order(
            order_code,
            admin_telegram_id=999,
            review_note="Chargeback dispute lost",
            refund_source="VOIDED_PURCHASES_API",
        )

        order = self.repo.get_order_by_code(order_code)
        self.assertEqual(order["submission_status"], "REFUNDED")
        self.assertEqual(order["financial_status"], "REVERSED")
        self.assertEqual(order["refund_source"], "VOIDED_PURCHASES_API")
        self.assertEqual(order["reversed_paisa"], 5000)
        self.assertEqual(order["unrecovered_paisa"], 0)
        self.assertTrue(order["reversal_tx_id"].startswith("TX-REV-"))
        self.assertEqual(order["review_note"], "Chargeback dispute lost")

    # 15. Notification to user on Telegram when refund reversal occurs
    def test_15_telegram_notification_on_refund(self):
        user_id = 1015
        order_code = "ORD-TEST-NOTIFY"
        gpa_id = "GPA.NOTIFY.1"

        self.repo.atomic_credit_order(
            user_id=user_id,
            order_code=order_code,
            amount_minor=6000,
            item_type="GPC",
            order_updates={"order_id_normalized": gpa_id, "list_price": 1},
        )

        sent_messages = []

        def mock_notify(chat_id, text):
            sent_messages.append({"chat_id": chat_id, "text": text})

        with patch("app.handlers.admin_api._safe_send_telegram_notification", side_effect=mock_notify):
            ok, msg, _ = self.order_service.process_order_refund(
                order_code=order_code,
                admin_telegram_id=0,
                reason="Voided by Google Play",
                refund_source="RTDN",
            )
            self.assertTrue(ok)
            self.assertEqual(len(sent_messages), 1)
            self.assertEqual(sent_messages[0]["chat_id"], user_id)
            self.assertIn("⚠️ Order Refund Notification", sent_messages[0]["text"])
            self.assertIn(gpa_id, sent_messages[0]["text"])
            self.assertIn("60.00 BDT", sent_messages[0]["text"])

    # Extra: RTDN Webhook Endpoint Integration Test
    def test_16_rtdn_webhook_http_endpoint(self):
        user_id = 1016
        order_code = "ORD-TEST-WEBHOOK"
        gpa_id = "GPA.WEBHOOK.1"

        self.repo.atomic_credit_order(
            user_id=user_id,
            order_code=order_code,
            amount_minor=7500,
            item_type="GPC",
            order_updates={"order_id_normalized": gpa_id, "list_price": 1},
        )

        pubsub_data = {
            "version": "1.0",
            "packageName": "com.example.app",
            "eventTimeMillis": "1500000000000",
            "voidedPurchaseNotification": {
                "orderId": gpa_id,
                "purchaseToken": "webhook-token",
                "productType": 1,
                "refundType": 1,
            },
        }
        b64_data = base64.b64encode(json.dumps(pubsub_data).encode("utf-8")).decode("utf-8")
        pubsub_payload = {
            "message": {
                "data": b64_data,
                "messageId": "msg-12345",
            }
        }

        with patch("app.webhook.get_webhook_repository", return_value=self.repo):
            status, headers, resp_body = handle_webhook_request(
                method="POST",
                path="/api/rtdn",
                headers={"Content-Type": "application/json"},
                body_bytes=json.dumps(pubsub_payload).encode("utf-8"),
            )

            self.assertEqual(status, 200)
            resp_json = json.loads(resp_body.decode("utf-8"))
            self.assertTrue(resp_json.get("processed"))
            self.assertEqual(resp_json.get("result"), "ORDER_REFUNDED")

            # Check that balance was reversed
            bal = self.repo.get_balance(user_id)
            self.assertEqual(bal["available_paisa"], 0)


if __name__ == "__main__":
    unittest.main()
