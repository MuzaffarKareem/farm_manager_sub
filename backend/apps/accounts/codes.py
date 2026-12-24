"""Permission codes (SRS Appendix A) and who holds them (FR-U-13, FR-U-14).

Owner holds every code. Admin holds every *grantable* code, which is exactly today's staff rights.
A custom role holds the codes the Owner ticks, never an Owner-only one (refused in the service and
by a database check against ``OWNER_ONLY``).
"""

from __future__ import annotations

# (module label, view code, create/change code or None)
MODULES: list[tuple[str, str, str | None]] = [
    ("Sales invoices", "sales.view", "sales.create"),
    ("Customer payments and refunds", "payments.view", "payments.create"),
    ("Sales returns", "returns.view", "returns.create"),
    ("Purchases", "purchases.view", "purchases.create"),
    ("Cash and bank", "cash.view", "cash.create"),
    ("Expenses, reimbursements, money in", "expenses.view", "expenses.create"),
    ("Partners and withdrawals", "partners.view", "partners.create"),
    ("Lists (customers, items, heads, accounts)", "masters.view", "masters.change"),
    ("Reports and day summary", "reports.view", None),
    ("Ledger", "ledger.view", None),
    ("Audit log", "audit.view", None),
]

# Never grantable to a custom role (Appendix A). The Owner always holds them.
OWNER_ONLY: tuple[str, ...] = (
    "approvals.decide",
    "partners.allocate_profit",
    "reports.carry_over_edit",
    "users.manage",
    "subscription.manage",
    "settings.branding",
)

# Grantable on the Owner's decision; Admin does not hold it by default (17.4: Owner only).
OPTIONAL: tuple[str, ...] = ("data.export",)

# What the users list needs: Admin may list people, only the Owner changes them (17.4).
USERS_VIEW = "users.view"

GRANTABLE: tuple[str, ...] = tuple(
    code for _label, view, create in MODULES for code in (view, create) if code
) + (USERS_VIEW,)

# Admin holds every grantable code except the optional export (17.4: export is Owner only).
ADMIN_CODES: frozenset[str] = frozenset(GRANTABLE)
ALL_CODES: frozenset[str] = frozenset(GRANTABLE) | frozenset(OWNER_ONLY) | frozenset(OPTIONAL)
# A custom role may hold a grantable code or the optional export.
ASSIGNABLE: frozenset[str] = frozenset(GRANTABLE) | frozenset(OPTIONAL)


VIEW_CODES: tuple[str, ...] = tuple(view for _label, view, _create in MODULES)

# Which code lets a person see a pending document of this type in the approval queue (decision 4).
DOC_TYPE_VIEW_CODE: dict[str, str] = {
    "INV": "sales.view",
    "OB": "sales.view",
    "PAY": "payments.view",
    "RFD": "payments.view",
    "RET": "returns.view",
    "VOB": "purchases.view",
    "BILL": "purchases.view",
    "VPAY": "purchases.view",
    "VCN": "purchases.view",
    "COB": "cash.view",
    "TRF": "cash.view",
    "ADJ": "cash.view",
    "EXP": "expenses.view",
    "RMB": "expenses.view",
    "MIN": "expenses.view",
    "PRF": "partners.view",
    "WDR": "partners.view",
}


def codes_for_role(role: str, custom_codes: frozenset[str] = frozenset()) -> frozenset[str]:
    """Codes of a built-in role; ``custom_codes`` are the ticked codes of a custom role."""
    if role == "owner":
        return ALL_CODES
    if role == "admin":
        return ADMIN_CODES
    return custom_codes & ASSIGNABLE
