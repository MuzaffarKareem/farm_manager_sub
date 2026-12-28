"""The ONE module with raw SQL: row-level security, append-only triggers, grants (SRS 3.1).

Everything here is idempotent so it can be re-run after every migrate.
"""

from __future__ import annotations

from django.db import migrations

# Tables whose rows may never be updated or deleted, even by raw SQL (rule 21).
APPEND_ONLY_TABLES: list[str] = [
    "audit_auditevent",
    "ledger_journalentry",
    "ledger_journalline",
    "cash_cashcount",
    "cash_cashcountline",
    "subscriptions_platformauditevent",
    "subscriptions_subscriptioninvoice",
    "subscriptions_subscriptionpayment",
]

# Platform tables that reference a farm but belong to the platform, not to a farm (FR-T2).
# They must stay readable with no farm set, so they have no RLS. Add to this list deliberately.
PLATFORM_TABLES_WITH_FARM_ID: list[str] = [
    "farms_farmdomain",
    "accounts_personfarm",
    "accounts_supportaccessgrant",
    "subscriptions_subscription",
    "console_announcement",
    "console_domainrequest",
    "subscriptions_farmusage",
    "subscriptions_platformauditevent",
    "subscriptions_subscriptioninvoice",
    "subscriptions_subscriptionpayment",
]

_FARM_EXPR = "(SELECT NULLIF(current_setting('app.farm_id', true), '')::bigint)"


def rls_sql(table: str) -> list[str]:
    """Enable RLS and add the single farm policy (FR-T5). Fails closed with no setting."""
    return [
        f'ALTER TABLE "{table}" ENABLE ROW LEVEL SECURITY',
        f'DROP POLICY IF EXISTS farm_isolation ON "{table}"',
        f'CREATE POLICY farm_isolation ON "{table}" '
        f"USING (farm_id = {_FARM_EXPR}) WITH CHECK (farm_id = {_FARM_EXPR})",
    ]


def rls_reverse_sql(table: str) -> list[str]:
    return [
        f'DROP POLICY IF EXISTS farm_isolation ON "{table}"',
        f'ALTER TABLE "{table}" DISABLE ROW LEVEL SECURITY',
    ]


def enable_rls(table: str) -> migrations.RunSQL:
    """A migration operation: put it in the same migration (or the next) as the table."""
    return migrations.RunSQL(rls_sql(table), rls_reverse_sql(table))  # type: ignore[arg-type]


_APPEND_ONLY_FUNCTION = """
CREATE OR REPLACE FUNCTION forbid_modification() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION '% on % is not allowed: rows are append-only', TG_OP, TG_TABLE_NAME
        USING ERRCODE = 'integrity_constraint_violation';
END;
$$ LANGUAGE plpgsql
"""


def append_only_sql(table: str) -> list[str]:
    # UPDATE/DELETE blocked by trigger for everyone (even the owner, even raw SQL).
    # TRUNCATE is only revoked from the app login in grant_app_privileges.
    return [
        _APPEND_ONLY_FUNCTION,
        f'DROP TRIGGER IF EXISTS "{table}_append_only" ON "{table}"',
        f'CREATE TRIGGER "{table}_append_only" BEFORE UPDATE OR DELETE ON "{table}" '
        "FOR EACH ROW EXECUTE FUNCTION forbid_modification()",
    ]


def append_only_reverse_sql(table: str) -> list[str]:
    return [f'DROP TRIGGER IF EXISTS "{table}_append_only" ON "{table}"']


def make_append_only(table: str) -> migrations.RunSQL:
    return migrations.RunSQL(append_only_sql(table), append_only_reverse_sql(table))  # type: ignore[arg-type]


def grant_app_privileges(cursor: object, role: str) -> None:
    """Give the restricted login its rights; strip UPDATE/DELETE on append-only tables."""
    c = cursor  # a DB-API cursor (Django or psycopg)
    c.execute(f'GRANT USAGE ON SCHEMA public TO "{role}"')  # type: ignore[attr-defined]
    c.execute(  # type: ignore[attr-defined]
        f'GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO "{role}"'
    )
    c.execute(  # type: ignore[attr-defined]
        f'GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO "{role}"'
    )
    for table in APPEND_ONLY_TABLES:
        c.execute(  # type: ignore[attr-defined]
            "SELECT 1 FROM pg_tables WHERE schemaname = 'public' AND tablename = %s", [table]
        )
        if c.fetchone():  # type: ignore[attr-defined]
            c.execute(  # type: ignore[attr-defined]
                f'REVOKE UPDATE, DELETE, TRUNCATE ON "{table}" FROM "{role}"'
            )


_MISSING_RLS_SQL = """
SELECT c.relname
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
JOIN information_schema.columns col
  ON col.table_schema = n.nspname AND col.table_name = c.relname AND col.column_name = 'farm_id'
WHERE n.nspname = 'public' AND c.relkind = 'r'
  AND c.relname <> ALL(%s)
  AND (NOT c.relrowsecurity
       OR NOT EXISTS (SELECT 1 FROM pg_policies p
                      WHERE p.schemaname = 'public' AND p.tablename = c.relname))
ORDER BY c.relname
"""

_FARM_TABLES_SQL = """
SELECT table_name FROM information_schema.columns
WHERE table_schema = 'public' AND column_name = 'farm_id' AND table_name <> ALL(%s)
ORDER BY table_name
"""


def tables_missing_rls(cursor: object) -> list[str]:
    """Every table with a farm_id column must have RLS on and a policy (FR-T20)."""
    cursor.execute(_MISSING_RLS_SQL, [PLATFORM_TABLES_WITH_FARM_ID])  # type: ignore[attr-defined]
    return [row[0] for row in cursor.fetchall()]  # type: ignore[attr-defined]


def farm_tables(cursor: object) -> list[str]:
    cursor.execute(_FARM_TABLES_SQL, [PLATFORM_TABLES_WITH_FARM_ID])  # type: ignore[attr-defined]
    return [row[0] for row in cursor.fetchall()]  # type: ignore[attr-defined]


def role_problems(cursor: object, app_role: str) -> list[str]:
    """Precondition of FR-T5: the app login is not superuser, no BYPASSRLS, owns nothing."""
    c = cursor
    problems: list[str] = []
    c.execute(  # type: ignore[attr-defined]
        "SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = %s", [app_role]
    )
    row = c.fetchone()  # type: ignore[attr-defined]
    if row is None:
        return [f"role {app_role} does not exist"]
    if row[0]:
        problems.append(f"{app_role} is a superuser")
    if row[1]:
        problems.append(f"{app_role} has BYPASSRLS")
    c.execute(  # type: ignore[attr-defined]
        "SELECT tablename FROM pg_tables WHERE schemaname = 'public' AND tableowner = %s",
        [app_role],
    )
    owned = [r[0] for r in c.fetchall()]  # type: ignore[attr-defined]
    if owned:
        problems.append(f"{app_role} owns tables: {', '.join(owned)}")
    return problems


# --- Layer 3: links between rows stay inside one farm (FR-T6) ---------------------------------


def unique_farm_id(table: str) -> migrations.RunSQL:
    """UNIQUE (farm_id, id): the target of composite foreign keys."""
    name = f"{table}_farm_id_id_uniq"
    return migrations.RunSQL(
        f'ALTER TABLE "{table}" ADD CONSTRAINT "{name}" UNIQUE (farm_id, id)',
        f'ALTER TABLE "{table}" DROP CONSTRAINT "{name}"',
    )


def composite_fk(table: str, column: str, ref_table: str) -> migrations.RunSQL:
    """FOREIGN KEY (farm_id, column) REFERENCES ref_table (farm_id, id). NULL column is skipped."""
    name = f"{table}_{column}_same_farm_fk"
    return migrations.RunSQL(
        f'ALTER TABLE "{table}" ADD CONSTRAINT "{name}" '
        f'FOREIGN KEY (farm_id, {column}) REFERENCES "{ref_table}" (farm_id, id)',
        f'ALTER TABLE "{table}" DROP CONSTRAINT "{name}"',
    )


_LINKS_WITHOUT_COMPOSITE_SQL = """
SELECT c.conrelid::regclass::text, a.attname, c.confrelid::regclass::text
FROM pg_constraint c
JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = c.conkey[1]
WHERE c.contype = 'f' AND array_length(c.conkey, 1) = 1
  AND c.connamespace = 'public'::regnamespace
  AND EXISTS (SELECT 1 FROM pg_attribute x WHERE x.attrelid = c.conrelid
              AND x.attname = 'farm_id' AND NOT x.attisdropped)
  AND EXISTS (SELECT 1 FROM pg_attribute y WHERE y.attrelid = c.confrelid
              AND y.attname = 'farm_id' AND NOT y.attisdropped)
  AND c.conrelid::regclass::text <> ALL(%s)
  AND c.confrelid::regclass::text <> ALL(%s)
  AND NOT EXISTS (
      SELECT 1 FROM pg_constraint c2
      WHERE c2.contype = 'f' AND c2.conrelid = c.conrelid AND c2.confrelid = c.confrelid
        AND array_length(c2.conkey, 1) = 2 AND c2.conkey[2] = c.conkey[1]
        AND (SELECT attname FROM pg_attribute WHERE attrelid = c2.conrelid
             AND attnum = c2.conkey[1]) = 'farm_id')
ORDER BY 1, 2
"""


def links_without_composite_fk(cursor: object) -> list[str]:
    """FR-T6: every link from one farm table to another must also be a (farm_id, column) key,
    so a row can never point into another farm. Returns 'table.column -> table' strings."""
    cursor.execute(  # type: ignore[attr-defined]
        _LINKS_WITHOUT_COMPOSITE_SQL, [PLATFORM_TABLES_WITH_FARM_ID, PLATFORM_TABLES_WITH_FARM_ID]
    )
    return [f"{t}.{col} -> {ref}" for t, col, ref in cursor.fetchall()]  # type: ignore[attr-defined]
