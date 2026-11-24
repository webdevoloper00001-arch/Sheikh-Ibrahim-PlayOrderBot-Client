"""
Unit Tests for Approved Financial Policy — Option A: Negative Balance Recovery.

Mandatory Rules:
1. Deduct the full original reward amount.
2. If the available balance is insufficient, allow the balance to become negative.
3. Record the full reversal in the double-entry ledger.
4. Preserve the original reward transaction permanently.
5. Automatically recover the negative balance from the user's future eligible earnings.
6. New earnings must first offset the outstanding negative balance.
7. Only the remaining amount, if any, becomes available balance.
8. Prevent duplicate refund deductions through idempotency.
9. Never deduct the same refund reward twice.
10. Preserve complete financial audit history.

Example Flow:
- Original balance: ৳20 (2000 paisa)
- Refunded order reward: ৳100 (10000 paisa)
- New balance: -৳80 (-8000 paisa)
- Next eligible earning: ৳50 (5000 paisa) -> New balance: -৳30 (-3000 paisa)
- Next eligible earning: ৳50 (5000 paisa) -> New balance: ৳20 (2000 paisa)
"""

import unittest
from app.database.firestore_repo import FirestoreRepository
from app.services.order_service import OrderService
from app.services.user_service import UserService
from app.services.payout_service import PayoutService


class TestOptionANegativeBalanceRecovery(unittest.TestCase):
    def setUp(self):
        self.repo = FirestoreRepository(use_mock=True)
        self.user_service = UserService(firestore_repo=self.repo)
        self.order_service = OrderService(firestore_repo=self.repo)
        self.payout_service = PayoutService(db=None, firestore_repo=self.repo, ledger_service=None)

    def test_option_a_core_lifecycle_example(self):
        """
        Verify the exact business logic example:
        20 BDT initial -> 100 BDT refund -> -80 BDT -> +50 BDT -> -30 BDT -> +50 BDT -> +20 BDT.
        """
        user_id = 9001

        # 1. Setup user with initial order providing ৳20 (2000 paisa)
        init_order_code = "ORD-INIT-20BDT"
        ok_init = self.repo.atomic_credit_order(
            user_id=user_id,
            order_code=init_order_code,
            amount_minor=2000,
            item_type="GPC",
            order_updates={"order_id_normalized": "GPA.INIT.20", "list_price": 1},
        )
        self.assertTrue(ok_init)
        bal = self.repo.get_balance(user_id)
        self.assertEqual(bal["available_paisa"], 2000)

        # 2. Add an order that gave ৳100 (10000 paisa), which user subsequently spent/withdrew
        # Leaving user with ৳20 currently available
        refund_target_code = "ORD-REFUND-100BDT"
        gpa_id = "GPA.TARGET.100"
        ok_target = self.repo.atomic_credit_order(
            user_id=user_id,
            order_code=refund_target_code,
            amount_minor=10000,
            item_type="GPC",
            order_updates={"order_id_normalized": gpa_id, "list_price": 1},
        )
        self.assertTrue(ok_target)

        # User previously withdrew ৳100 (10000 paisa), returning balance to ৳20 (2000 paisa)
        self.repo._mock_data["balances"][str(user_id)]["available_paisa"] = 2000

        bal_before = self.repo.get_balance(user_id)
        self.assertEqual(bal_before["available_paisa"], 2000)
        self.assertEqual(bal_before["outstanding_recovery_paisa"], 0)

        # 3. Google Play refunds the ৳100 order
        # Rule 1: Deduct the full original reward amount (10000 paisa).
        # Rule 2: If available balance is insufficient, allow balance to become negative (-8000 paisa).
        ok_refund, msg = self.repo.atomic_refund_order(refund_target_code, refund_source="RTDN")
        self.assertTrue(ok_refund)
        self.assertEqual(msg, "SUCCESS")

        bal_after_refund = self.repo.get_balance(user_id)
        # New balance: -৳80 (-8000 paisa)
        self.assertEqual(bal_after_refund["available_paisa"], -8000)
        self.assertEqual(bal_after_refund["outstanding_recovery_paisa"], 8000)

        order_record = self.repo.get_order_by_code(refund_target_code)
        self.assertEqual(order_record["submission_status"], "REFUNDED")
        self.assertEqual(order_record["financial_status"], "REVERSED")
        self.assertEqual(order_record["reversed_paisa"], 10000)
        self.assertEqual(order_record["unrecovered_paisa"], 8000)

        # Rule 3: Record full reversal in double-entry ledger.
        ledger_txs = list(self.repo._mock_data["ledger_transactions"].values())
        reversal_txs = [tx for tx in ledger_txs if tx.get("entry_type") == "REVERSAL" and tx.get("related_order_id") == refund_target_code]
        self.assertEqual(len(reversal_txs), 1)
        self.assertEqual(reversal_txs[0]["amount_minor"], -10000)

        # Rule 4: Preserve the original reward transaction permanently.
        credit_txs = [tx for tx in ledger_txs if tx.get("entry_type") == "ORDER_CREDIT" and tx.get("related_order_id") == refund_target_code]
        self.assertEqual(len(credit_txs), 1)
        self.assertEqual(credit_txs[0]["amount_minor"], 10000)

        # 4. First eligible earning: ৳50 (5000 paisa)
        # Rule 5 & 6: Automatically recover negative balance from future earnings, offsetting outstanding negative balance.
        earning_1_code = "ORD-EARNING-50BDT-1"
        ok_earn_1 = self.repo.atomic_credit_order(
            user_id=user_id,
            order_code=earning_1_code,
            amount_minor=5000,
            item_type="GPC",
            order_updates={"order_id_normalized": "GPA.EARN.1", "list_price": 1},
        )
        self.assertTrue(ok_earn_1)

        bal_after_earn_1 = self.repo.get_balance(user_id)
        # New balance: -৳30 (-3000 paisa)
        self.assertEqual(bal_after_earn_1["available_paisa"], -3000)
        self.assertEqual(bal_after_earn_1["outstanding_recovery_paisa"], 3000)

        # 5. Second eligible earning: ৳50 (5000 paisa)
        # Rule 7: Only the remaining amount becomes available balance (-3000 + 5000 = +2000 paisa / ৳20).
        earning_2_code = "ORD-EARNING-50BDT-2"
        ok_earn_2 = self.repo.atomic_credit_order(
            user_id=user_id,
            order_code=earning_2_code,
            amount_minor=5000,
            item_type="GPC",
            order_updates={"order_id_normalized": "GPA.EARN.2", "list_price": 1},
        )
        self.assertTrue(ok_earn_2)

        bal_after_earn_2 = self.repo.get_balance(user_id)
        # New balance: ৳20 (2000 paisa)
        self.assertEqual(bal_after_earn_2["available_paisa"], 2000)
        self.assertEqual(bal_after_earn_2["outstanding_recovery_paisa"], 0)

    def test_rules_8_and_9_idempotency_prevents_duplicate_deduction(self):
        """
        Rules 8 & 9: Prevent duplicate refund deductions through idempotency.
        Never deduct the same refund reward twice.
        """
        user_id = 9002
        order_code = "ORD-IDEMPOTENT-TEST"
        self.repo.atomic_credit_order(
            user_id=user_id,
            order_code=order_code,
            amount_minor=5000,
            item_type="GPC",
            order_updates={"order_id_normalized": "GPA.IDEMP.1", "list_price": 1},
        )

        bal_start = self.repo.get_balance(user_id)
        self.assertEqual(bal_start["available_paisa"], 5000)

        # First refund attempt
        ok1, msg1 = self.repo.atomic_refund_order(order_code, refund_source="ADMIN")
        self.assertTrue(ok1)
        self.assertEqual(msg1, "SUCCESS")

        bal_after_1 = self.repo.get_balance(user_id)
        self.assertEqual(bal_after_1["available_paisa"], 0)

        # Second refund attempt with same order
        ok2, msg2 = self.repo.atomic_refund_order(order_code, refund_source="RTDN")
        self.assertFalse(ok2)
        self.assertEqual(msg2, "ALREADY_REFUNDED")

        # Balance remains unchanged at 0, no duplicate deduction occurred
        bal_after_2 = self.repo.get_balance(user_id)
        self.assertEqual(bal_after_2["available_paisa"], 0)
        self.assertEqual(bal_after_2["outstanding_recovery_paisa"], 0)

    def test_negative_balance_blocks_withdrawal(self):
        """
        Verify that a user with a negative balance cannot withdraw funds.
        """
        user_id = 9003
        order_code = "ORD-WITHDRAW-BLOCK"
        self.repo.atomic_credit_order(
            user_id=user_id,
            order_code=order_code,
            amount_minor=5000,
            item_type="GPC",
            order_updates={"order_id_normalized": "GPA.BLOCK.1", "list_price": 1},
        )

        # User withdraws all 5000 paisa, balance goes to 0
        self.repo._mock_data["balances"][str(user_id)]["available_paisa"] = 0

        # Refund 5000 paisa order -> balance becomes -5000 paisa
        self.repo.atomic_refund_order(order_code, refund_source="RTDN")
        bal = self.repo.get_balance(user_id)
        self.assertEqual(bal["available_paisa"], -5000)

        # User tries to initiate withdrawal
        # PayoutService validates available_paisa >= min_payout_paisa (e.g. 5000 paisa)
        # With -5000 paisa, it must fail validation with INSUFFICIENT_BALANCE
        ok_payout, err_msg, _ = self.payout_service.request_payout(
            user_id=user_id,
            amount_paisa=5000,
            payment_method="bKash",
            recipient_wallet="01712345678",
            min_payout_paisa=5000,
        )
        self.assertFalse(ok_payout)
        self.assertTrue("INSUFFICIENT_BALANCE" in err_msg)

    def test_uncredited_order_refund_does_not_deduct_balance(self):
        """
        If an order was never credited (e.g. status PENDING or REJECTED),
        refunding it transitions status to REFUNDED but deducts 0 paisa.
        """
        user_id = 9004
        order_code = "ORD-UNCREDITED-TEST"
        self.repo.create_order({
            "order_code": order_code,
            "user_id": user_id,
            "order_id_normalized": "GPA.UNCREDITED.1",
            "reward_amount_minor": 10000,
            "submission_status": "PENDING_VERIFICATION",
            "financial_status": "PENDING",
            "is_refunded": False,
        })
        self.repo._mock_data["balances"][str(user_id)] = {
            "user_id": user_id,
            "telegram_id": user_id,
            "available_paisa": 5000,
            "outstanding_recovery_paisa": 0,
        }

        ok, msg = self.repo.atomic_refund_order(order_code, refund_source="RTDN")
        self.assertTrue(ok)

        bal = self.repo.get_balance(user_id)
        # Balance must remain exactly 5000 paisa because order was never credited
        self.assertEqual(bal["available_paisa"], 5000)
        self.assertEqual(bal["outstanding_recovery_paisa"], 0)

        order = self.repo.get_order_by_code(order_code)
        self.assertEqual(order["submission_status"], "REFUNDED")
        self.assertEqual(order["financial_status"], "NOT_ELIGIBLE")
        self.assertEqual(order["reversed_paisa"], 0)


if __name__ == "__main__":
    unittest.main()
