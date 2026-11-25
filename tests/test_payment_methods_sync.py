import unittest
from decimal import Decimal
from app.database.daos.payment_method_dao import PaymentMethodDAO
from app.services.payment_method_service import PaymentMethodService
from app.services.payout_service import PayoutService


class TestPaymentMethodsSync(unittest.TestCase):
    def setUp(self):
        self.mock_storage = {}
        self.dao = PaymentMethodDAO(mock_storage=self.mock_storage)
        self.dao.seed_initial_defaults()
        self.svc = PaymentMethodService(dao=self.dao)

    def test_dao_seed_defaults_and_aliases(self):
        methods = self.dao.list_payment_methods(include_inactive=True)
        self.assertGreaterEqual(len(methods), 4)

        m = self.dao.get_payment_method("bkash_personal")
        self.assertIsNotNone(m)
        self.assertEqual(m["name"], "bKash Personal Payout")

    def test_soft_delete_preserves_zero_data_deletion(self):
        # Soft delete bkash_personal
        deleted = self.svc.delete_method("bkash_personal", actor_id="admin_123", reason="Test soft delete")
        self.assertTrue(deleted[0])

        # Verify not returned in active listing
        active_list = self.svc.list_methods(active_only=True)
        self.assertFalse(any(m["id"] == "bkash_personal" for m in active_list))

        # Verify the record still exists in storage with is_deleted=True
        raw_record = self.mock_storage.get("bkash_personal")
        self.assertIsNotNone(raw_record)
        self.assertTrue(raw_record.get("is_deleted"))
        self.assertEqual(raw_record.get("status"), "disabled")

    def test_rail_normalization_and_lookup(self):
        self.assertEqual(self.svc.resolve_rail_key("bKash Personal Payout"), "bkash")
        self.assertEqual(self.svc.resolve_rail_key("pay_method:nagad"), "nagad")
        self.assertEqual(self.svc.resolve_rail_key("Cellfin (IBBL)"), "cellfin")
        self.assertEqual(self.svc.resolve_rail_key("Binance Pay / USDT"), "binance")

        bkash_cfg = self.svc.get_method_for_rail("bkash")
        self.assertIsNotNone(bkash_cfg)
        self.assertEqual(bkash_cfg["id"], "bkash_personal")

        binance_cfg = self.svc.get_method_for_rail("binance")
        self.assertIsNotNone(binance_cfg)
        self.assertEqual(binance_cfg["id"], "binance_usdt")

    def test_payout_service_enforces_active_rail(self):
        payout_svc = PayoutService(payment_method_service=self.svc)

        # Update bkash_personal status to disabled
        self.svc.update_method("bkash_personal", {"status": "disabled"}, actor_id="admin_1")
        self.assertFalse(self.svc.is_rail_active("bkash"))

        # Request payout via bKash should fail with PAYMENT_METHOD_DISABLED
        ok, msg, _ = payout_svc.request_payout(
            user_id=999,
            amount_paisa=50000,
            payment_method="bKash",
            recipient_wallet="01711223344",
        )
        self.assertFalse(ok)
        self.assertIn("PAYMENT_METHOD_DISABLED", msg)

    def test_payout_service_enforces_rail_min_amount(self):
        # Update bkash_personal min_amount_paisa to 30000 (300 BDT)
        self.svc.update_method("bkash_personal", {"status": "active", "min_amount_paisa": 30000}, actor_id="admin_1")
        payout_svc = PayoutService(payment_method_service=self.svc)

        # Requesting below 30000 paisa (e.g. 10000 paisa / 100 BDT) fails
        ok, msg, _ = payout_svc.request_payout(
            user_id=999,
            amount_paisa=10000,
            payment_method="bKash",
            recipient_wallet="01711223344",
        )
        self.assertFalse(ok)
        self.assertIn("MIN_PAYOUT_ERROR", msg)

    def test_integer_paisa_fee_calculation(self):
        # 1.0% fee on 1000 BDT (100000 paisa) = 1000 paisa (10 BDT)
        amount_paisa = 100000
        fee_pct = Decimal("1.0")
        fee_paisa = int((Decimal(amount_paisa) * fee_pct / Decimal("100")).quantize(Decimal("1")))
        self.assertEqual(fee_paisa, 1000)
        self.assertEqual(amount_paisa - fee_paisa, 99000)

    def test_in_memory_cache_and_bank_rail_isolation(self):
        # Initial call populates cache
        methods = self.svc.list_methods()
        self.assertIsNotNone(self.svc._cached_methods)
        self.assertEqual(len(methods), len(self.svc._cached_methods))

        # Bank rail should resolve to Bank Transfer, NOT Cellfin/Islami Bank
        bank_cfg = self.svc.get_rail_config("bank")
        self.assertEqual(bank_cfg.get("id"), "bank_transfer")
        self.assertNotIn("cellfin", bank_cfg.get("id"))

        # Mutating a method clears cache automatically
        self.svc.update_method("bkash_personal", {"name": "Updated bKash"}, actor_id="admin_1")
        self.assertIsNone(self.svc._cached_methods)

    def test_unseeded_update_bootstraps_and_persists(self):
        """Verifies that updating a rail on a completely empty/unseeded DAO automatically bootstraps and persists."""
        empty_storage = {}
        empty_dao = PaymentMethodDAO(mock_storage=empty_storage)
        svc = PaymentMethodService(dao=empty_dao)

        # Storage starts completely empty
        self.assertEqual(len(empty_storage), 0)

        # Update nagad_personal on empty storage
        ok, msg, updated = svc.update_method(
            "nagad_personal",
            {
                "name": "Nagad VIP Payout",
                "fee_pct": 1.5,
                "min_amount_paisa": 10000,
                "max_amount_paisa": 5000000,
                "instructions": "VIP Fast Payout within 2 hours",
            },
            actor_id="admin_super",
            reason="Configure nagad VIP",
        )
        self.assertTrue(ok, msg)
        self.assertIsNotNone(updated)
        self.assertEqual(updated["name"], "Nagad VIP Payout")
        self.assertEqual(updated["fee_pct"], 1.5)
        self.assertEqual(updated["min_amount_paisa"], 10000)
        self.assertEqual(updated["max_amount_paisa"], 5000000)
        self.assertNotEqual(updated.get("updated_at"), "2026-01-01 00:00:00")

        # Verify it persisted to storage
        in_storage = empty_storage.get("nagad_personal")
        self.assertIsNotNone(in_storage)
        self.assertEqual(in_storage["name"], "Nagad VIP Payout")
        self.assertEqual(in_storage["fee_pct"], 1.5)

        # Verify get_method immediately sees the updated config
        fetched = svc.get_method("nagad_personal")
        self.assertIsNotNone(fetched)
        self.assertEqual(fetched["name"], "Nagad VIP Payout")
        self.assertEqual(fetched["fee_pct"], 1.5)


if __name__ == "__main__":
    unittest.main()

