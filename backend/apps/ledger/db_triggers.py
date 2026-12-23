"""Raw SQL for the ledger (SRS 3.1: raw SQL lives in db_constraints-style modules only)."""

from django.db import migrations

# SECURITY DEFINER: the function reads lines as its owner, so it does not depend on the
# transaction's app.farm_id still being set when the deferred trigger fires at COMMIT.
BALANCED_FORWARD = [
    """
    CREATE OR REPLACE FUNCTION ledger_check_entry_balanced() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
    DECLARE eid bigint; d numeric; c numeric; n integer;
    BEGIN
        IF TG_TABLE_NAME = 'ledger_journalentry' THEN
            eid := NEW.id;
        ELSE
            eid := NEW.entry_id;
        END IF;
        SELECT COALESCE(SUM(debit), 0), COALESCE(SUM(credit), 0), COUNT(*)
          INTO d, c, n FROM ledger_journalline WHERE entry_id = eid;
        IF n = 0 THEN
            RAISE EXCEPTION 'journal entry % has no lines', eid
                USING ERRCODE = 'integrity_constraint_violation';
        END IF;
        IF d <> c THEN
            RAISE EXCEPTION 'journal entry % is not balanced (debit %, credit %)', eid, d, c
                USING ERRCODE = 'integrity_constraint_violation';
        END IF;
        RETURN NULL;
    END $$
    """,
    """CREATE CONSTRAINT TRIGGER ledger_journalentry_balanced
       AFTER INSERT ON ledger_journalentry DEFERRABLE INITIALLY DEFERRED
       FOR EACH ROW EXECUTE FUNCTION ledger_check_entry_balanced()""",
    """CREATE CONSTRAINT TRIGGER ledger_journalline_balanced
       AFTER INSERT ON ledger_journalline DEFERRABLE INITIALLY DEFERRED
       FOR EACH ROW EXECUTE FUNCTION ledger_check_entry_balanced()""",
]
BALANCED_REVERSE = [
    "DROP TRIGGER IF EXISTS ledger_journalline_balanced ON ledger_journalline",
    "DROP TRIGGER IF EXISTS ledger_journalentry_balanced ON ledger_journalentry",
    "DROP FUNCTION IF EXISTS ledger_check_entry_balanced()",
]

REVERSAL_FORWARD = [
    """
    CREATE OR REPLACE FUNCTION ledger_forbid_reversing_a_reversal() RETURNS trigger
    LANGUAGE plpgsql SECURITY DEFINER SET search_path = public AS $$
    BEGIN
        IF NEW.reverses_id IS NOT NULL AND EXISTS (
            SELECT 1 FROM ledger_journalentry WHERE id = NEW.reverses_id AND reverses_id IS NOT NULL
        ) THEN
            RAISE EXCEPTION 'a reversal cannot be reversed'
                USING ERRCODE = 'integrity_constraint_violation';
        END IF;
        RETURN NEW;
    END $$
    """,
    """CREATE TRIGGER ledger_journalentry_no_reverse_reversal
       BEFORE INSERT ON ledger_journalentry
       FOR EACH ROW EXECUTE FUNCTION ledger_forbid_reversing_a_reversal()""",
]
REVERSAL_REVERSE = [
    "DROP TRIGGER IF EXISTS ledger_journalentry_no_reverse_reversal ON ledger_journalentry",
    "DROP FUNCTION IF EXISTS ledger_forbid_reversing_a_reversal()",
]


def balanced_entries() -> migrations.RunSQL:
    return migrations.RunSQL(BALANCED_FORWARD, BALANCED_REVERSE)  # type: ignore[arg-type]


def no_reversal_of_reversal() -> migrations.RunSQL:
    return migrations.RunSQL(REVERSAL_FORWARD, REVERSAL_REVERSE)  # type: ignore[arg-type]
