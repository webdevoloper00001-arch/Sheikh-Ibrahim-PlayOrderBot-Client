"""
PlayOrderBot — Chart of Accounts (COA) Specification & Registry.

Formalizes the standard 5-category accounting hierarchy (ASSET, LIABILITY, EQUITY, REVENUE, EXPENSE)
enabling institutional double-entry financial accounting.

Core Architecture Principle:
    BUILD ONCE, CONFIGURE ANYWHERE.
    - Decoupled from platform-specific identifiers.
    - Accounts map user balances to standard liability subaccounts.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Dict, List, Optional, Union


class AccountCategory(str, Enum):
    """Standard accounting account categories."""
    ASSET = "ASSET"
    LIABILITY = "LIABILITY"
    EQUITY = "EQUITY"
    REVENUE = "REVENUE"
    EXPENSE = "EXPENSE"


class NormalBalance(str, Enum):
    """Normal balance direction for financial ledger accounts."""
    DEBIT = "DEBIT"    # Increased by Debit (+), Decreased by Credit (-)
    CREDIT = "CREDIT"  # Increased by Credit (+), Decreased by Debit (-)


@dataclass(frozen=True)
class AccountDefinition:
    """Formal definition of a Chart of Accounts entry."""
    code: str
    name: str
    category: AccountCategory
    normal_balance: NormalBalance
    description: str
    is_user_subaccount: bool = False


# =============================================================================
# STANDARD CHART OF ACCOUNTS DEFINITIONS
# =============================================================================

STANDARD_ACCOUNTS: Dict[str, AccountDefinition] = {
    # -------------------------------------------------------------------------
    # 1000s: ASSETS (Normal Balance: DEBIT)
    # -------------------------------------------------------------------------
    "Asset:MerchantPool:bKash": AccountDefinition(
        code="1110",
        name="Asset:MerchantPool:bKash",
        category=AccountCategory.ASSET,
        normal_balance=NormalBalance.DEBIT,
        description="bKash merchant disbursement pool holding platform operational funds.",
    ),
    "Asset:Cash:bKash": AccountDefinition(
        code="1110",
        name="Asset:Cash:bKash",
        category=AccountCategory.ASSET,
        normal_balance=NormalBalance.DEBIT,
        description="bKash merchant cash pool alias.",
    ),
    "Asset:MerchantPool:Nagad": AccountDefinition(
        code="1120",
        name="Asset:MerchantPool:Nagad",
        category=AccountCategory.ASSET,
        normal_balance=NormalBalance.DEBIT,
        description="Nagad merchant disbursement pool holding platform operational funds.",
    ),
    "Asset:Cash:Nagad": AccountDefinition(
        code="1120",
        name="Asset:Cash:Nagad",
        category=AccountCategory.ASSET,
        normal_balance=NormalBalance.DEBIT,
        description="Nagad merchant cash pool alias.",
    ),
    "Asset:MerchantPool:Rocket": AccountDefinition(
        code="1130",
        name="Asset:MerchantPool:Rocket",
        category=AccountCategory.ASSET,
        normal_balance=NormalBalance.DEBIT,
        description="Rocket merchant disbursement pool holding platform operational funds.",
    ),
    "Asset:Cash:Rocket": AccountDefinition(
        code="1130",
        name="Asset:Cash:Rocket",
        category=AccountCategory.ASSET,
        normal_balance=NormalBalance.DEBIT,
        description="Rocket merchant cash pool alias.",
    ),
    "Asset:MerchantPool:Upay": AccountDefinition(
        code="1135",
        name="Asset:MerchantPool:Upay",
        category=AccountCategory.ASSET,
        normal_balance=NormalBalance.DEBIT,
        description="Upay merchant disbursement pool holding platform operational funds.",
    ),
    "Asset:Cash:Upay": AccountDefinition(
        code="1135",
        name="Asset:Cash:Upay",
        category=AccountCategory.ASSET,
        normal_balance=NormalBalance.DEBIT,
        description="Upay merchant cash pool alias.",
    ),
    "Asset:MerchantPool:Cellfin": AccountDefinition(
        code="1138",
        name="Asset:MerchantPool:Cellfin",
        category=AccountCategory.ASSET,
        normal_balance=NormalBalance.DEBIT,
        description="Cellfin (IBBL) merchant disbursement pool holding platform operational funds.",
    ),
    "Asset:Cash:Cellfin": AccountDefinition(
        code="1138",
        name="Asset:Cash:Cellfin",
        category=AccountCategory.ASSET,
        normal_balance=NormalBalance.DEBIT,
        description="Cellfin (IBBL) merchant cash pool alias.",
    ),
    "Asset:MerchantPool:Bank": AccountDefinition(
        code="1140",
        name="Asset:MerchantPool:Bank",
        category=AccountCategory.ASSET,
        normal_balance=NormalBalance.DEBIT,
        description="Commercial bank account for manual withdrawal settlement.",
    ),
    "Asset:Cash:Bank": AccountDefinition(
        code="1140",
        name="Asset:Cash:Bank",
        category=AccountCategory.ASSET,
        normal_balance=NormalBalance.DEBIT,
        description="Commercial bank cash pool alias.",
    ),
    "Asset:MerchantPool:Binance": AccountDefinition(
        code="1150",
        name="Asset:MerchantPool:Binance",
        category=AccountCategory.ASSET,
        normal_balance=NormalBalance.DEBIT,
        description="Binance Pay crypto wallet holding platform USDT/crypto assets.",
    ),
    "Asset:Cash:Binance": AccountDefinition(
        code="1150",
        name="Asset:Cash:Binance",
        category=AccountCategory.ASSET,
        normal_balance=NormalBalance.DEBIT,
        description="Binance Pay cash pool alias.",
    ),
    "Asset:Receivables:GooglePlay": AccountDefinition(
        code="1200",
        name="Asset:Receivables:GooglePlay",
        category=AccountCategory.ASSET,
        normal_balance=NormalBalance.DEBIT,
        description="Receivables due from verified Google Play orders pending settlement.",
    ),

    # -------------------------------------------------------------------------
    # 2000s: LIABILITIES (Normal Balance: CREDIT)
    # -------------------------------------------------------------------------
    "Liability:UserBalance": AccountDefinition(
        code="2100",
        name="Liability:UserBalance",
        category=AccountCategory.LIABILITY,
        normal_balance=NormalBalance.CREDIT,
        description="Customer payable balance available for immediate withdrawal or rewards.",
        is_user_subaccount=True,
    ),
    "Liability:PendingPayouts": AccountDefinition(
        code="2200",
        name="Liability:PendingPayouts",
        category=AccountCategory.LIABILITY,
        normal_balance=NormalBalance.CREDIT,
        description="Customer funds reserved in requested payouts awaiting administrative review/disbursement.",
        is_user_subaccount=True,
    ),

    # -------------------------------------------------------------------------
    # 3000s: EQUITY (Normal Balance: CREDIT)
    # -------------------------------------------------------------------------
    "Equity:PlatformCapital": AccountDefinition(
        code="3000",
        name="Equity:PlatformCapital",
        category=AccountCategory.EQUITY,
        normal_balance=NormalBalance.CREDIT,
        description="Platform initial capital, retained operating earnings, and liquidity reserve.",
    ),

    # -------------------------------------------------------------------------
    # 4000s: REVENUE (Normal Balance: CREDIT)
    # -------------------------------------------------------------------------
    "Revenue:OrderCommissions": AccountDefinition(
        code="4100",
        name="Revenue:OrderCommissions",
        category=AccountCategory.REVENUE,
        normal_balance=NormalBalance.CREDIT,
        description="Platform margin and commission fees earned on order verification.",
    ),

    # -------------------------------------------------------------------------
    # 5000s: EXPENSES (Normal Balance: DEBIT)
    # -------------------------------------------------------------------------
    "Expense:OrderRewards": AccountDefinition(
        code="5100",
        name="Expense:OrderRewards",
        category=AccountCategory.EXPENSE,
        normal_balance=NormalBalance.DEBIT,
        description="Direct cost of user rewards credited for verified Google Play orders.",
    ),
    "Expense:ReferralBonuses": AccountDefinition(
        code="5200",
        name="Expense:ReferralBonuses",
        category=AccountCategory.EXPENSE,
        normal_balance=NormalBalance.DEBIT,
        description="Cost of referral bonus rewards distributed to recruiting users.",
    ),
    "Expense:AdminDiscretionary": AccountDefinition(
        code="5300",
        name="Expense:AdminDiscretionary",
        category=AccountCategory.EXPENSE,
        normal_balance=NormalBalance.DEBIT,
        description="Administrative manual balance credits and customer appeasements.",
    ),
}


# =============================================================================
# HELPER FUNCTIONS & CANONICAL MAPPING
# =============================================================================

def normalize_account_id(account: Union[str, int]) -> str:
    """Normalizes an account identifier string or integer into canonical format."""
    s = str(account).strip()
    if s.isdigit():
        return f"telegram:{s}"
    return s


def get_user_balance_account(account_id: Union[str, int]) -> str:
    """Constructs the canonical user balance liability account."""
    canon = normalize_account_id(account_id)
    return f"Liability:UserBalance:{canon}"


def get_pending_payouts_account(account_id: Union[str, int]) -> str:
    """Constructs the canonical user pending payout liability account."""
    canon = normalize_account_id(account_id)
    return f"Liability:PendingPayouts:{canon}"


def get_merchant_pool_account(channel: str) -> str:
    """Resolves merchant payment channel to asset account name."""
    norm = str(channel or "").strip().lower()
    mapping = {
        "bkash": "Asset:MerchantPool:bKash",
        "nagad": "Asset:MerchantPool:Nagad",
        "rocket": "Asset:MerchantPool:Rocket",
        "upay": "Asset:MerchantPool:Upay",
        "cellfin": "Asset:MerchantPool:Cellfin",
        "cellfin (ibbl)": "Asset:MerchantPool:Cellfin",
        "ibbl": "Asset:MerchantPool:Cellfin",
        "bank": "Asset:MerchantPool:Bank",
        "binance": "Asset:MerchantPool:Binance",
        "binance_pay": "Asset:MerchantPool:Binance",
        "usdt": "Asset:MerchantPool:Binance",
    }
    if norm in mapping:
        return mapping[norm]
    if "bkash" in norm:
        return "Asset:MerchantPool:bKash"
    if "nagad" in norm:
        return "Asset:MerchantPool:Nagad"
    if "rocket" in norm:
        return "Asset:MerchantPool:Rocket"
    if "upay" in norm:
        return "Asset:MerchantPool:Upay"
    if "cellfin" in norm or "ibbl" in norm:
        return "Asset:MerchantPool:Cellfin"
    if "binance" in norm or "usdt" in norm:
        return "Asset:MerchantPool:Binance"
    if "bank" in norm:
        return "Asset:MerchantPool:Bank"
    return "Asset:MerchantPool:bKash"


def get_account_definition(account_name: str) -> Optional[AccountDefinition]:
    """
    Resolves an account name, numeric code, or parameterized user account to its AccountDefinition.
    Supports subaccounts such as `Liability:UserBalance:telegram:12345` and codes like `1110`.
    """
    if not account_name or not str(account_name).strip():
        return None
    name = str(account_name).strip()

    # Exact standard account match
    if name in STANDARD_ACCOUNTS:
        return STANDARD_ACCOUNTS[name]

    # Numeric code or parameterized subaccount matching
    for base_name, defn in STANDARD_ACCOUNTS.items():
        if defn.code == name:
            return defn
        if defn.is_user_subaccount and name.startswith(f"{base_name}:"):
            return defn

    return None


def is_valid_account(account_name: str) -> bool:
    """Validates if an account name belongs to the authorized Chart of Accounts."""
    return get_account_definition(account_name) is not None


def get_all_standard_accounts() -> Dict[str, AccountDefinition]:
    """Returns all authorized base accounts in the Chart of Accounts."""
    return dict(STANDARD_ACCOUNTS)
