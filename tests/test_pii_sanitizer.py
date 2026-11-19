"""
Tests for Phase 2, Milestone 2.3 — Automated PII & Secret Sanitization.

Verifies:
  - Password and password-confirmation fields redaction.
  - Recovery codes, tokens, API keys, and session secrets redaction.
  - Case-insensitive, camelCase, and delimiter-insensitive key matching.
  - Recursive nested dictionary and list traversal.
  - Financial payment account masking (preserving only safe reference).
  - Sanitization of serialized JSON strings and freeform text leaks.
  - Preservation of legitimate audit metadata and minor unit amounts.
"""

import json
import unittest

from app.common.pii_sanitizer import (
    REDACTED_MARKER,
    mask_payment_account,
    sanitize_audit_data,
)


class TestPIISanitizer(unittest.TestCase):
    def test_mask_payment_account(self) -> None:
        self.assertEqual(mask_payment_account("01712345678"), "***5678")
        self.assertEqual(mask_payment_account("123456"), "***3456")
        self.assertEqual(mask_payment_account("1234"), "****")
        self.assertEqual(mask_payment_account("12"), "****")
        self.assertEqual(mask_payment_account(""), "")
        self.assertEqual(mask_payment_account(None), "")
        self.assertEqual(mask_payment_account("***7890"), "***7890")  # Already masked

    def test_password_redaction(self) -> None:
        data = {
            "password": "SuperSecretPassword123!",
            "new_password": "NewSecretPassword456!",
            "confirm_password": "NewSecretPassword456!",
            "password_hash": "$2b$12$e8F...",
            "admin_password": "AdminSecret2026!",
        }
        sanitized = sanitize_audit_data(data)
        for key in data:
            self.assertEqual(sanitized[key], REDACTED_MARKER)

    def test_token_and_secret_redaction(self) -> None:
        data = {
            "token": "raw-token-12345",
            "access_token": "bearer-abc",
            "accessToken": "bearer-def",
            "refresh_token": "refresh-xyz",
            "bot_token": "1234567890:ABCdefGHIjklMNOpqrsTUVwxyz123456789",
            "api_key": "live_key_9999",
            "session_secret": "secret-cookie-salt",
            "private_key": "-----BEGIN RSA PRIVATE KEY-----\nMIIEog...",
        }
        sanitized = sanitize_audit_data(data)
        for key in data:
            self.assertEqual(sanitized[key], REDACTED_MARKER)

    def test_recovery_code_and_otp_redaction(self) -> None:
        data = {
            "recovery_code": "849201",
            "recoveryCode": "849201",
            "recovery_token": "rec_tok_abc123",
            "otp": "123456",
            "pin": "9988",
        }
        sanitized = sanitize_audit_data(data)
        for key in data:
            self.assertEqual(sanitized[key], REDACTED_MARKER)

    def test_nested_structure_sanitization(self) -> None:
        nested = {
            "event": "ADMIN_PASSWORD_RESET",
            "admin": {
                "id": 99887766,
                "auth": {
                    "current_password": "OldPassword1!",
                    "newPassword": "NewPassword2!",
                    "session": {
                        "token": "tok-987",
                        "ip": "127.0.0.1",
                    },
                },
            },
            "audit_trail": [
                {"step": 1, "code": "654321", "recovery_code": "654321"},
                {"step": 2, "result": "verified"},
            ],
        }
        sanitized = sanitize_audit_data(nested)
        self.assertEqual(sanitized["event"], "ADMIN_PASSWORD_RESET")
        self.assertEqual(sanitized["admin"]["id"], 99887766)
        self.assertEqual(sanitized["admin"]["auth"]["current_password"], REDACTED_MARKER)
        self.assertEqual(sanitized["admin"]["auth"]["newPassword"], REDACTED_MARKER)
        self.assertEqual(sanitized["admin"]["auth"]["session"]["token"], REDACTED_MARKER)
        self.assertEqual(sanitized["admin"]["auth"]["session"]["ip"], "127.0.0.1")
        self.assertEqual(sanitized["audit_trail"][0]["recovery_code"], REDACTED_MARKER)
        self.assertEqual(sanitized["audit_trail"][1]["result"], "verified")

    def test_financial_account_masking(self) -> None:
        payload = {
            "channel": "bKash",
            "account_number": "01712345678",
            "recipient_wallet": "01987654321",
            "amount_minor": 50000,
        }
        sanitized = sanitize_audit_data(payload)
        self.assertEqual(sanitized["channel"], "bKash")
        self.assertEqual(sanitized["account_number"], "***5678")
        self.assertEqual(sanitized["recipient_wallet"], "***4321")
        self.assertEqual(sanitized["amount_minor"], 50000)

    def test_financial_account_variants_masking(self) -> None:
        """Verifies expanded financial account variants, snake_case, camelCase, and provider keys."""
        payload = {
            "bank_account_number": "12345678901234",
            "bankAccountNumber": "12345678901234",
            "BankAccountNumber": "12345678901234",
            "default_wallet_number": "01712345678",
            "defaultWalletNumber": "01712345678",
            "bkash_account": "01711223344",
            "bkashAccount": "01711223344",
            "Bkash_Account": "01711223344",
            "nagad_account": "01811223344",
            "nagadAccount": "01811223344",
            "rocket_account": "01911223344",
            "rocketAccount": "01911223344",
            "upay_account": "01611223344",
            "nested": {
                "user_bank": {
                    "bank_account_number": "987654321098",
                    "sub_wallet_number": "01799887766",
                },
                "payout_list": [
                    {"bkash_number": "01700112233", "amount_minor": 15000},
                    {"nagad_number": "01800112233", "amount_minor": 25000},
                ],
            },
        }
        sanitized = sanitize_audit_data(payload)
        self.assertEqual(sanitized["bank_account_number"], "***1234")
        self.assertEqual(sanitized["bankAccountNumber"], "***1234")
        self.assertEqual(sanitized["BankAccountNumber"], "***1234")
        self.assertEqual(sanitized["default_wallet_number"], "***5678")
        self.assertEqual(sanitized["defaultWalletNumber"], "***5678")
        self.assertEqual(sanitized["bkash_account"], "***3344")
        self.assertEqual(sanitized["bkashAccount"], "***3344")
        self.assertEqual(sanitized["Bkash_Account"], "***3344")
        self.assertEqual(sanitized["nagad_account"], "***3344")
        self.assertEqual(sanitized["nagadAccount"], "***3344")
        self.assertEqual(sanitized["rocket_account"], "***3344")
        self.assertEqual(sanitized["rocketAccount"], "***3344")
        self.assertEqual(sanitized["upay_account"], "***3344")
        self.assertEqual(sanitized["nested"]["user_bank"]["bank_account_number"], "***0988" if len("987654321098") <= 4 else "***1098")
        self.assertEqual(sanitized["nested"]["user_bank"]["sub_wallet_number"], "***7766")
        self.assertEqual(sanitized["nested"]["payout_list"][0]["bkash_number"], "***2233")
        self.assertEqual(sanitized["nested"]["payout_list"][0]["amount_minor"], 15000)
        self.assertEqual(sanitized["nested"]["payout_list"][1]["nagad_number"], "***2233")
        self.assertEqual(sanitized["nested"]["payout_list"][1]["amount_minor"], 25000)

    def test_safe_financial_metadata_preservation(self) -> None:
        """Verifies harmless fields like amount_minor, payment_method, and references are preserved."""
        metadata = {
            "amount_minor": 75000,
            "amount_bdt": "750.00",
            "fee_minor": 0,
            "reward_amount_minor": 6000,
            "payment_method": "bkash",
            "method": "Bank Transfer",
            "channel": "Nagad Personal",
            "provider": "bKash Merchant",
            "transaction_type": "PAYOUT_SETTLEMENT",
            "payment_reference": "TXN-9988776655",
            "reference": "REF-ABC-XYZ",
            "ref": "PAY-12345",
            "order_code": "ORD-55443322",
            "payout_code": "PAY-88776655",
            "currency": "BDT",
            "status": "COMPLETED",
            "financial_status": "CREDITED",
            "account_type": "savings",
            "wallet_type": "personal",
        }
        sanitized = sanitize_audit_data(metadata)
        self.assertEqual(sanitized, metadata)

    def test_audit_service_persistence_sanitization(self) -> None:
        """Verifies end-to-end PII sanitization via AuditService.log() persistence path."""
        from app.services.audit_service import AuditService
        from app.database.daos.audit_dao import AuditDAO

        mock_storage = {}
        dao = AuditDAO(mock_storage=mock_storage)
        service = AuditService(audit_dao=dao)

        raw_details = {
            "admin_password": "PlaintextPassword123!",
            "bank_account_number": "01234567890123",
            "bkash_account": "01711223344",
            "payment_reference": "TXN-AUTO-9988",
            "amount_minor": 30000,
            "token": "secret-session-token",
        }

        entry = service.log(
            actor_telegram_id=998877,
            action="PAYOUT_COMPLETED",
            entity_type="withdrawal",
            entity_id="PAY-990011",
            details=raw_details,
        )

        # Inspect in-memory log entry
        self.assertEqual(entry["actor_telegram_id"], 998877)
        self.assertEqual(entry["raw_details"]["admin_password"], REDACTED_MARKER)
        self.assertEqual(entry["raw_details"]["token"], REDACTED_MARKER)
        self.assertEqual(entry["raw_details"]["bank_account_number"], "***0123")
        self.assertEqual(entry["raw_details"]["bkash_account"], "***3344")
        self.assertEqual(entry["raw_details"]["payment_reference"], "TXN-AUTO-9988")
        self.assertEqual(entry["raw_details"]["amount_minor"], 30000)

        # Inspect persisted entry in DAO mock_storage
        persisted = list(mock_storage.values())[0]
        deserialized_details = json.loads(persisted["details"])
        self.assertEqual(deserialized_details["admin_password"], REDACTED_MARKER)
        self.assertEqual(deserialized_details["token"], REDACTED_MARKER)
        self.assertEqual(deserialized_details["bank_account_number"], "***0123")
        self.assertEqual(deserialized_details["bkash_account"], "***3344")
        self.assertEqual(deserialized_details["payment_reference"], "TXN-AUTO-9988")
        self.assertEqual(deserialized_details["amount_minor"], 30000)

    def test_serialized_json_string_sanitization(self) -> None:
        raw_json_str = json.dumps({
            "action": "LOGIN",
            "password": "SecretInJsonString!",
            "account": "01812349999",
        })
        sanitized_str = sanitize_audit_data(raw_json_str)
        self.assertNotIn("SecretInJsonString!", sanitized_str)
        self.assertIn(REDACTED_MARKER, sanitized_str)
        parsed = json.loads(sanitized_str)
        self.assertEqual(parsed["password"], REDACTED_MARKER)
        self.assertEqual(parsed["action"], "LOGIN")

    def test_embedded_token_regex_scrubbing(self) -> None:
        leak_str = "Error during request: Bearer eyJhbGciOiJIUzI1NiIsIn... failed with code 401"
        sanitized = sanitize_audit_data(leak_str)
        self.assertNotIn("eyJhbGciOiJIUzI1NiIsIn...", sanitized)
        self.assertIn("Bearer [REDACTED]", sanitized)

    def test_preservation_of_legitimate_metadata(self) -> None:
        safe_data = {
            "order_code": "ORD-ABC12345",
            "reward_amount_minor": 7500,
            "status": "APPROVED",
            "actor_id": "telegram:12345",
            "currency": "BDT",
            "reason": "Order approved manually after review",
        }
        sanitized = sanitize_audit_data(safe_data)
        self.assertEqual(sanitized, safe_data)


if __name__ == "__main__":
    unittest.main()
