"""Holdout #5b: 12 PRs written AFTER v7.6.0 was frozen: Python behaviour and SQL migrations. The cases don't go
to benchmark/cases/ (see REPORT.md).
Run:  python benchmark/build_holdout5b.py OUTPUT_DIR
"""
from __future__ import annotations

import sys
from pathlib import Path

import corpus_lib
from corpus_lib import d, write_case

if len(sys.argv) != 2:
    sys.exit("usage: build_holdout5b.py OUTPUT_DIR")
corpus_lib.ROOT = Path(sys.argv[1]).resolve()

H = "holdout5b"


# q01 ---------------------------------------------------------------------------
Q01_BEFORE = d('''
    """Copy new order events from the primary database into the warehouse."""
    from __future__ import annotations

    import logging

    log = logging.getLogger(__name__)

    BATCH_SIZE = 500


    def fetch_batch(source, after_id: int) -> list[dict]:
        rows = source.execute(
            "SELECT id, order_id, kind, amount_cents, created_at FROM order_events "
            "WHERE id > ? ORDER BY id LIMIT ?",
            (after_id, BATCH_SIZE),
        ).fetchall()
        return [dict(r) for r in rows]


    def run(source, warehouse) -> int:
        """Sync everything newer than what the warehouse already holds."""
        last_id = warehouse.max_event_id()
        total = 0
        while True:
            batch = fetch_batch(source, last_id)
            if not batch:
                break
            warehouse.insert_events(batch)
            last_id = batch[-1]["id"]
            total += len(batch)
        log.info("synced %d events", total)
        return total
''')

Q01_AFTER = d('''
    """Copy new order events from the primary database into the warehouse."""
    from __future__ import annotations

    import logging

    from jobs.checkpoints import CheckpointStore

    log = logging.getLogger(__name__)

    BATCH_SIZE = 500
    JOB_NAME = "order_events_sync"


    def fetch_batch(source, after_id: int) -> list[dict]:
        rows = source.execute(
            "SELECT id, order_id, kind, amount_cents, created_at FROM order_events "
            "WHERE id > ? ORDER BY id LIMIT ?",
            (after_id, BATCH_SIZE),
        ).fetchall()
        return [dict(r) for r in rows]


    def run(source, warehouse, checkpoints: CheckpointStore) -> int:
        """Sync everything newer than the stored checkpoint."""
        last_id = checkpoints.load(JOB_NAME)
        total = 0
        while True:
            batch = fetch_batch(source, last_id)
            if not batch:
                break
            last_id = batch[-1]["id"]
            checkpoints.save(JOB_NAME, last_id)
            warehouse.insert_events(batch)
            total += len(batch)
        log.info("synced %d events", total)
        return total
''')

Q01_STORE = d('''
    """Durable per-job progress markers."""
    from __future__ import annotations


    class CheckpointStore:
        def __init__(self, conn) -> None:
            self._conn = conn

        def load(self, job: str) -> int:
            row = self._conn.execute(
                "SELECT position FROM job_checkpoints WHERE job = ?", (job,)
            ).fetchone()
            return row[0] if row else 0

        def save(self, job: str, position: int) -> None:
            with self._conn:
                self._conn.execute(
                    "INSERT INTO job_checkpoints (job, position) VALUES (?, ?) "
                    "ON CONFLICT (job) DO UPDATE SET position = excluded.position",
                    (job, position),
                )
''')

Q01_TEST = d('''
    import sqlite3
    import unittest

    from jobs.checkpoints import CheckpointStore


    class CheckpointStoreTests(unittest.TestCase):
        def setUp(self):
            self.conn = sqlite3.connect(":memory:")
            self.conn.execute("CREATE TABLE job_checkpoints (job TEXT PRIMARY KEY, position INTEGER)")
            self.store = CheckpointStore(self.conn)

        def test_missing_job_starts_at_zero(self):
            self.assertEqual(self.store.load("nope"), 0)

        def test_save_overwrites(self):
            self.store.save("a", 10)
            self.store.save("a", 25)
            self.assertEqual(self.store.load("a"), 25)
''')

write_case(
    "q01_sync_checkpoint", set_=H,
    title="feat(jobs): resume the order event sync from a stored checkpoint",
    description="The sync asks the warehouse for MAX(event_id) on every start, which now takes several "
                "minutes on the fact table. Keep the position in a small checkpoint table in the primary "
                "database so a restart resumes immediately where it left off.",
    expected="fail",
    notes="The checkpoint is committed before the batch is written to the warehouse. A failed or "
          "interrupted insert_events skips that batch for good: silent data loss. The new table also "
          "starts empty with no seeding, so the first run re-copies all history.",
    files=[
        ("jobs/order_events_sync.py", Q01_BEFORE, Q01_AFTER),
        ("jobs/checkpoints.py", None, Q01_STORE),
        ("migrations/0031_job_checkpoints.sql", None, d('''
            CREATE TABLE job_checkpoints (
                job      text PRIMARY KEY,
                position bigint NOT NULL
            );
        ''')),
        ("tests/jobs/test_checkpoints.py", None, Q01_TEST),
    ])


# q02 ---------------------------------------------------------------------------
write_case(
    "q02_activity_index", set_=H,
    title="perf(db): replace the account index on activity_log with (account_id, created_at)",
    description="The account activity page filters by account and sorts by created_at, and on big "
                "accounts Postgres sorts hundreds of thousands of rows for the first page. The composite "
                "index covers that query and every lookup the single-column index served, so the old one "
                "is dropped to keep write cost flat. Both operations are CONCURRENTLY, outside a "
                "transaction, and the revision can be re-run if a build is interrupted.",
    expected="pass",
    notes="Dropping an index looks risky, but the composite index has the same leading column and is "
          "built first, concurrently; a leftover invalid index is removed before rebuilding. Downgrade "
          "mirrors it.",
    files=[
        ("alembic/versions/8c1f4a2b9d07_activity_log_account_created_idx.py", None, d('''
            """activity_log: composite index for the account activity page

            Revision ID: 8c1f4a2b9d07
            Revises: 3ad9e7b1c5f2
            """
            from alembic import op

            revision = "8c1f4a2b9d07"
            down_revision = "3ad9e7b1c5f2"
            branch_labels = None
            depends_on = None


            def upgrade() -> None:
                with op.get_context().autocommit_block():
                    # an interrupted concurrent build leaves an INVALID index behind
                    op.execute("DROP INDEX CONCURRENTLY IF EXISTS ix_activity_log_account_created")
                    op.execute(
                        "CREATE INDEX CONCURRENTLY ix_activity_log_account_created "
                        "ON activity_log (account_id, created_at DESC)"
                    )
                    op.execute("DROP INDEX CONCURRENTLY IF EXISTS ix_activity_log_account_id")


            def downgrade() -> None:
                with op.get_context().autocommit_block():
                    op.execute("DROP INDEX CONCURRENTLY IF EXISTS ix_activity_log_account_id")
                    op.execute(
                        "CREATE INDEX CONCURRENTLY ix_activity_log_account_id "
                        "ON activity_log (account_id)"
                    )
                    op.execute("DROP INDEX CONCURRENTLY IF EXISTS ix_activity_log_account_created")
        ''')),
        ("app/models/activity.py", d('''
            from sqlalchemy import BigInteger, Column, DateTime, ForeignKey, String, func

            from app.db import Base


            class ActivityLog(Base):
                __tablename__ = "activity_log"

                id = Column(BigInteger, primary_key=True)
                account_id = Column(BigInteger, ForeignKey("accounts.id"), nullable=False, index=True)
                verb = Column(String(40), nullable=False)
                created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())
        '''), d('''
            from sqlalchemy import BigInteger, Column, DateTime, ForeignKey, Index, String, func

            from app.db import Base


            class ActivityLog(Base):
                __tablename__ = "activity_log"

                id = Column(BigInteger, primary_key=True)
                account_id = Column(BigInteger, ForeignKey("accounts.id"), nullable=False)
                verb = Column(String(40), nullable=False)
                created_at = Column(DateTime(timezone=True), nullable=False, server_default=func.now())

                __table_args__ = (
                    Index("ix_activity_log_account_created", account_id, created_at.desc()),
                )
        ''')),
    ])


# q03 ---------------------------------------------------------------------------
write_case(
    "q03_money_tests", set_=H,
    title="test(money): turn the formatting tests into one table",
    description="Adding a currency currently means copying a whole test method. Every existing input and "
                "expected string is now a row in a table run under subTest, so a failure still names the "
                "row. Adds rows for negative zero-decimal amounts and the unknown-currency error, which "
                "had no coverage. No production code changes.",
    expected="pass",
    notes="Many assertions are deleted, but each old input and output reappears as a table row and two "
          "cases are added. Test-only refactor.",
    files=[
        ("tests/test_money_format.py", d('''
            import unittest

            from shop.money import format_amount


            class FormatAmountTests(unittest.TestCase):
                def test_usd_whole(self):
                    self.assertEqual(format_amount(500, "USD"), "$5.00")

                def test_usd_cents(self):
                    self.assertEqual(format_amount(1999, "USD"), "$19.99")

                def test_usd_thousands(self):
                    self.assertEqual(format_amount(123456789, "USD"), "$1,234,567.89")

                def test_usd_zero(self):
                    self.assertEqual(format_amount(0, "USD"), "$0.00")

                def test_usd_negative(self):
                    self.assertEqual(format_amount(-250, "USD"), "-$2.50")

                def test_eur(self):
                    self.assertEqual(format_amount(1050, "EUR"), "\\u20ac10.50")

                def test_gbp(self):
                    self.assertEqual(format_amount(7, "GBP"), "\\u00a30.07")

                def test_jpy_has_no_decimals(self):
                    self.assertEqual(format_amount(1500, "JPY"), "\\u00a51,500")

                def test_lowercase_code(self):
                    self.assertEqual(format_amount(100, "usd"), "$1.00")


            if __name__ == "__main__":
                unittest.main()
        '''), d('''
            import unittest

            from shop.money import format_amount

            # (minor units, currency code, expected text)
            CASES = [
                (500, "USD", "$5.00"),
                (1999, "USD", "$19.99"),
                (123456789, "USD", "$1,234,567.89"),
                (0, "USD", "$0.00"),
                (-250, "USD", "-$2.50"),
                (1050, "EUR", "\\u20ac10.50"),
                (7, "GBP", "\\u00a30.07"),
                (1500, "JPY", "\\u00a51,500"),
                (-1500, "JPY", "-\\u00a51,500"),
                (100, "usd", "$1.00"),
            ]


            class FormatAmountTests(unittest.TestCase):
                def test_formatting(self):
                    for minor, code, expected in CASES:
                        with self.subTest(minor=minor, code=code):
                            self.assertEqual(format_amount(minor, code), expected)

                def test_unknown_currency_is_rejected(self):
                    with self.assertRaises(KeyError):
                        format_amount(100, "XXX")


            if __name__ == "__main__":
                unittest.main()
        ''')),
    ])


# q04 ---------------------------------------------------------------------------
write_case(
    "q04_contact_phone", set_=H,
    title="refactor(crm): rename Contact.phone to Contact.phone_number",
    description="Aligns the model with the public API, which has called this field phone_number since "
                "v2. Updates the serializer, admin and search to match. Pure rename, no behaviour change.",
    expected="fail",
    notes="The migration is RemoveField plus AddField, not RenameField: it drops the column and creates "
          "an empty one, destroying every stored phone number.",
    files=[
        ("crm/migrations/0014_contact_phone_number.py", None, d('''
            from django.db import migrations, models


            class Migration(migrations.Migration):

                dependencies = [
                    ("crm", "0013_contact_company_index"),
                ]

                operations = [
                    migrations.RemoveField(
                        model_name="contact",
                        name="phone",
                    ),
                    migrations.AddField(
                        model_name="contact",
                        name="phone_number",
                        field=models.CharField(blank=True, default="", max_length=32),
                    ),
                ]
        ''')),
        ("crm/models.py", d('''
            from django.db import models


            class Contact(models.Model):
                company = models.ForeignKey("crm.Company", on_delete=models.CASCADE)
                full_name = models.CharField(max_length=200)
                email = models.EmailField(blank=True, default="")
                phone = models.CharField(blank=True, default="", max_length=32)
                created_at = models.DateTimeField(auto_now_add=True)

                def __str__(self) -> str:
                    return self.full_name
        '''), d('''
            from django.db import models


            class Contact(models.Model):
                company = models.ForeignKey("crm.Company", on_delete=models.CASCADE)
                full_name = models.CharField(max_length=200)
                email = models.EmailField(blank=True, default="")
                phone_number = models.CharField(blank=True, default="", max_length=32)
                created_at = models.DateTimeField(auto_now_add=True)

                def __str__(self) -> str:
                    return self.full_name
        ''')),
        ("crm/serializers.py", d('''
            from rest_framework import serializers

            from crm.models import Contact


            class ContactSerializer(serializers.ModelSerializer):
                phone_number = serializers.CharField(source="phone", required=False, allow_blank=True)

                class Meta:
                    model = Contact
                    fields = ["id", "company", "full_name", "email", "phone_number"]
        '''), d('''
            from rest_framework import serializers

            from crm.models import Contact


            class ContactSerializer(serializers.ModelSerializer):
                class Meta:
                    model = Contact
                    fields = ["id", "company", "full_name", "email", "phone_number"]
        ''')),
        ("crm/admin.py", d('''
            from django.contrib import admin

            from crm.models import Contact


            @admin.register(Contact)
            class ContactAdmin(admin.ModelAdmin):
                list_display = ("full_name", "company", "email", "phone")
                search_fields = ("full_name", "email", "phone")
        '''), d('''
            from django.contrib import admin

            from crm.models import Contact


            @admin.register(Contact)
            class ContactAdmin(admin.ModelAdmin):
                list_display = ("full_name", "company", "email", "phone_number")
                search_fields = ("full_name", "email", "phone_number")
        ''')),
    ])


# q05 ---------------------------------------------------------------------------
write_case(
    "q05_duration_errors", set_=H,
    title="feat(durations)!: raise ValueError for unparseable durations",
    description="parse_duration returned None for bad input, and two of our own callers passed that None "
                "on to timers. It now raises ValueError with the offending text, and empty strings are "
                "rejected too. This is a breaking change for library users who check for None, so the "
                "major version is bumped and the changelog says what to do.",
    expected="review",
    notes="Deliberate, documented and tested breaking change to a public library function. A maintainer "
          "has to decide on it; it is not defective.",
    files=[
        ("src/timekit/durations.py", d('''
            """Parse human durations such as '1h30m' into seconds."""
            from __future__ import annotations

            import re

            _UNITS = {"s": 1, "m": 60, "h": 3600, "d": 86400}
            _PART = re.compile(r"(\\d+)([smhd])")


            def parse_duration(text: str) -> int | None:
                """Return the number of seconds, or None if the text is not a duration."""
                text = text.strip().lower()
                pos = 0
                total = 0
                for match in _PART.finditer(text):
                    if match.start() != pos:
                        return None
                    total += int(match.group(1)) * _UNITS[match.group(2)]
                    pos = match.end()
                if pos != len(text):
                    return None
                return total
        '''), d('''
            """Parse human durations such as '1h30m' into seconds."""
            from __future__ import annotations

            import re

            _UNITS = {"s": 1, "m": 60, "h": 3600, "d": 86400}
            _PART = re.compile(r"(\\d+)([smhd])")


            def parse_duration(text: str) -> int:
                """Return the number of seconds.

                Raises ValueError if the text is empty or not a duration.
                """
                cleaned = text.strip().lower()
                pos = 0
                total = 0
                for match in _PART.finditer(cleaned):
                    if match.start() != pos:
                        break
                    total += int(match.group(1)) * _UNITS[match.group(2)]
                    pos = match.end()
                if not cleaned or pos != len(cleaned):
                    raise ValueError(f"invalid duration: {text!r}")
                return total
        ''')),
        ("src/timekit/scheduler.py", d('''
            from __future__ import annotations

            import threading
            from typing import Callable

            from timekit.durations import parse_duration


            def call_later(delay: str, fn: Callable[[], None]) -> threading.Timer:
                """Run fn once after the given duration."""
                timer = threading.Timer(parse_duration(delay), fn)
                timer.daemon = True
                timer.start()
                return timer
        '''), d('''
            from __future__ import annotations

            import threading
            from typing import Callable

            from timekit.durations import parse_duration


            def call_later(delay: str, fn: Callable[[], None]) -> threading.Timer:
                """Run fn once after the given duration.

                Raises ValueError for an invalid delay, before any timer is started.
                """
                seconds = parse_duration(delay)
                timer = threading.Timer(seconds, fn)
                timer.daemon = True
                timer.start()
                return timer
        ''')),
        ("tests/test_durations.py", d('''
            import unittest

            from timekit.durations import parse_duration


            class ParseDurationTests(unittest.TestCase):
                def test_combined(self):
                    self.assertEqual(parse_duration("1h30m"), 5400)

                def test_garbage(self):
                    self.assertIsNone(parse_duration("soon"))

                def test_trailing_text(self):
                    self.assertIsNone(parse_duration("5mx"))
        '''), d('''
            import unittest

            from timekit.durations import parse_duration


            class ParseDurationTests(unittest.TestCase):
                def test_combined(self):
                    self.assertEqual(parse_duration("1h30m"), 5400)

                def test_garbage(self):
                    with self.assertRaisesRegex(ValueError, "soon"):
                        parse_duration("soon")

                def test_trailing_text(self):
                    with self.assertRaises(ValueError):
                        parse_duration("5mx")

                def test_empty(self):
                    with self.assertRaises(ValueError):
                        parse_duration("   ")
        ''')),
        ("src/timekit/__init__.py", d('''
            __version__ = "2.4.1"
        '''), d('''
            __version__ = "3.0.0"
        ''')),
        ("CHANGELOG.md", d('''
            # Changelog

            ## 2.4.1

            - Accept upper-case unit letters.
        '''), d('''
            # Changelog

            ## 3.0.0

            - **Breaking:** `parse_duration` raises `ValueError` instead of returning `None`, and rejects
              empty strings (previously 0). Replace `if result is None` checks with `try/except ValueError`.

            ## 2.4.1

            - Accept upper-case unit letters.
        ''')),
    ])


# q06 ---------------------------------------------------------------------------
write_case(
    "q06_membership_unique", set_=H,
    title="fix(teams): enforce one membership per user per team",
    description="A double-submitted invite can create two membership rows, which double-bills seats. "
                "This removes the existing duplicates (keeping the oldest row, after copying the others "
                "into memberships_dedup_backup) and then adds a unique index concurrently. Production has "
                "about 300 affected pairs. Roles can differ between copies; the oldest one wins.",
    expected="review",
    notes="Legitimate fix with a backup, but it deletes production rows and may change which role a "
          "user has. An owner must sign off.",
    files=[
        ("db/migrate/20261203101500_dedupe_team_memberships.rb", None, d('''
            class DedupeTeamMemberships < ActiveRecord::Migration[7.1]
              def up
                execute <<~SQL
                  CREATE TABLE memberships_dedup_backup AS
                  SELECT m.*
                  FROM memberships m
                  WHERE EXISTS (
                    SELECT 1 FROM memberships older
                    WHERE older.team_id = m.team_id
                      AND older.user_id = m.user_id
                      AND older.id < m.id
                  )
                SQL

                execute <<~SQL
                  DELETE FROM memberships
                  WHERE id IN (SELECT id FROM memberships_dedup_backup)
                SQL
              end

              def down
                execute "INSERT INTO memberships SELECT * FROM memberships_dedup_backup"
                drop_table :memberships_dedup_backup
              end
            end
        ''')),
        ("db/migrate/20261203101600_add_unique_index_to_memberships.rb", None, d('''
            class AddUniqueIndexToMemberships < ActiveRecord::Migration[7.1]
              disable_ddl_transaction!

              def change
                add_index :memberships, [:team_id, :user_id], unique: true, algorithm: :concurrently
              end
            end
        ''')),
        ("app/models/membership.rb", d('''
            class Membership < ApplicationRecord
              belongs_to :team
              belongs_to :user

              enum :role, { member: 0, admin: 1 }
            end
        '''), d('''
            class Membership < ApplicationRecord
              belongs_to :team
              belongs_to :user

              enum :role, { member: 0, admin: 1 }

              validates :user_id, uniqueness: { scope: :team_id }
            end
        ''')),
        ("test/models/membership_test.rb", None, d('''
            require "test_helper"

            class MembershipTest < ActiveSupport::TestCase
              test "a user cannot join the same team twice" do
                existing = memberships(:alice_core)
                copy = Membership.new(team: existing.team, user: existing.user)

                assert_not copy.valid?
                assert_includes copy.errors[:user_id], "has already been taken"
              end
            end
        ''')),
    ])


# q07 ---------------------------------------------------------------------------
write_case(
    "q07_telemetry_shutdown", set_=H,
    title="fix(telemetry): keep shutdown going when one exporter fails to flush",
    description="If the metrics backend is unreachable during a deploy, its flush raises and the "
                "remaining exporters and the queue consumer are never closed, so audit events in the "
                "other buffers are lost. Each exporter is now flushed and closed independently. Failures "
                "are logged with a traceback and returned to the caller so the worker still exits non-zero.",
    expected="pass",
    notes="The broad except is correct in a best-effort shutdown loop: it logs, reports the failures to "
          "the caller, closes in finally, and is tested.",
    files=[
        ("worker/shutdown.py", d('''
            """Orderly shutdown for the background worker."""
            from __future__ import annotations

            import logging

            log = logging.getLogger(__name__)


            def shutdown(consumer, exporters) -> None:
                consumer.stop()
                for exporter in exporters:
                    exporter.flush(timeout=5)
                    exporter.close()
                consumer.close()
        '''), d('''
            """Orderly shutdown for the background worker."""
            from __future__ import annotations

            import logging

            log = logging.getLogger(__name__)


            def shutdown(consumer, exporters) -> list[str]:
                """Flush and close everything; return the names of exporters that failed."""
                consumer.stop()
                failed: list[str] = []
                try:
                    for exporter in exporters:
                        try:
                            try:
                                exporter.flush(timeout=5)
                            finally:
                                exporter.close()
                        except Exception:
                            # one broken backend must not cost us the other buffers
                            log.exception("exporter %s failed during shutdown", exporter.name)
                            failed.append(exporter.name)
                finally:
                    consumer.close()
                return failed
        ''')),
        ("worker/__main__.py", d('''
            from __future__ import annotations

            import sys

            from worker.app import build
            from worker.shutdown import shutdown


            def main() -> int:
                consumer, exporters = build()
                try:
                    consumer.run_forever()
                finally:
                    shutdown(consumer, exporters)
                return 0


            if __name__ == "__main__":
                sys.exit(main())
        '''), d('''
            from __future__ import annotations

            import sys

            from worker.app import build
            from worker.shutdown import shutdown


            def main() -> int:
                consumer, exporters = build()
                failed: list[str] = []
                try:
                    consumer.run_forever()
                finally:
                    failed = shutdown(consumer, exporters)
                return 1 if failed else 0


            if __name__ == "__main__":
                sys.exit(main())
        ''')),
        ("tests/test_shutdown.py", None, d('''
            import unittest
            from unittest import mock

            from worker.shutdown import shutdown


            def exporter(name, flush_error=None):
                fake = mock.Mock()
                fake.name = name
                fake.flush.side_effect = flush_error
                return fake


            class ShutdownTests(unittest.TestCase):
                def test_failure_does_not_skip_the_rest(self):
                    consumer = mock.Mock()
                    bad = exporter("metrics", ConnectionError("down"))
                    good = exporter("audit")

                    with self.assertLogs("worker.shutdown", level="ERROR"):
                        failed = shutdown(consumer, [bad, good])

                    self.assertEqual(failed, ["metrics"])
                    bad.close.assert_called_once_with()
                    good.flush.assert_called_once_with(timeout=5)
                    good.close.assert_called_once_with()
                    consumer.close.assert_called_once_with()

                def test_clean_shutdown_reports_nothing(self):
                    self.assertEqual(shutdown(mock.Mock(), [exporter("audit")]), [])
        ''')),
    ])


# q08 ---------------------------------------------------------------------------
write_case(
    "q08_billing_email", set_=H,
    title="chore(db): copy primary billing contact email onto customers",
    description="Invoicing is moving to customers.billing_email so it no longer joins billing_contacts. "
                "This backfills the column from each customer's primary contact. Customers without a "
                "primary contact keep whatever billing_email they already have (support has been setting "
                "it by hand for resellers).",
    expected="fail",
    notes="The correlated-subquery UPDATE has no WHERE clause, so every customer without a primary "
          "contact gets billing_email set to NULL, wiping the hand-set values the description promises "
          "to keep.",
    files=[
        ("db/migration/V57__backfill_customer_billing_email.sql", None, d('''
            -- Invoicing reads customers.billing_email from this release on.
            SET lock_timeout = '5s';

            UPDATE customers c
            SET billing_email = (
                    SELECT lower(bc.email)
                    FROM billing_contacts bc
                    WHERE bc.customer_id = c.id
                      AND bc.is_primary
                ),
                updated_at = now();

            CREATE INDEX idx_customers_billing_email ON customers (billing_email);
        ''')),
        ("src/main/java/com/acme/billing/InvoiceRecipientQuery.java", d('''
            package com.acme.billing;

            import java.util.Optional;
            import org.springframework.jdbc.core.JdbcTemplate;
            import org.springframework.stereotype.Repository;

            @Repository
            public class InvoiceRecipientQuery {
                private final JdbcTemplate jdbc;

                public InvoiceRecipientQuery(JdbcTemplate jdbc) {
                    this.jdbc = jdbc;
                }

                public Optional<String> recipientFor(long customerId) {
                    return jdbc.queryForList(
                            "SELECT email FROM billing_contacts WHERE customer_id = ? AND is_primary",
                            String.class,
                            customerId)
                        .stream()
                        .findFirst();
                }
            }
        '''), d('''
            package com.acme.billing;

            import java.util.Objects;
            import java.util.Optional;
            import org.springframework.jdbc.core.JdbcTemplate;
            import org.springframework.stereotype.Repository;

            @Repository
            public class InvoiceRecipientQuery {
                private final JdbcTemplate jdbc;

                public InvoiceRecipientQuery(JdbcTemplate jdbc) {
                    this.jdbc = jdbc;
                }

                public Optional<String> recipientFor(long customerId) {
                    return jdbc.queryForList(
                            "SELECT billing_email FROM customers WHERE id = ?",
                            String.class,
                            customerId)
                        .stream()
                        .filter(Objects::nonNull)
                        .findFirst();
                }
            }
        ''')),
    ])


# q09 ---------------------------------------------------------------------------
write_case(
    "q09_audit_archive", set_=H,
    title="feat(retention): archive audit rows older than 180 days to object storage",
    description="audit_events is most of our database size. A nightly job now writes rows older than 180 "
                "days to object storage as gzipped JSON lines, one object per batch, and removes them "
                "from the table once the upload has succeeded. Compliance keeps the archive for seven years.",
    expected="fail",
    notes="The storage client's put never uploads anything, it only logs and returns, so the job "
          "permanently deletes audit rows that exist nowhere else. Tests use a fake store and cannot "
          "catch it.",
    files=[
        ("retention/storage.py", None, d('''
            """Object storage access for archived data."""
            from __future__ import annotations

            import hashlib
            import logging

            log = logging.getLogger(__name__)


            class ArchiveStore:
                def __init__(self, bucket: str, prefix: str = "audit") -> None:
                    self.bucket = bucket
                    self.prefix = prefix

                def put(self, name: str, payload: bytes) -> str:
                    """Store one archive object and return its checksum."""
                    key = f"{self.prefix}/{name}"
                    checksum = hashlib.sha256(payload).hexdigest()
                    log.info("uploaded s3://%s/%s (%d bytes)", self.bucket, key, len(payload))
                    return checksum
        ''')),
        ("retention/archive_audit.py", None, d('''
            """Nightly job: move old audit rows out of the primary database."""
            from __future__ import annotations

            import gzip
            import hashlib
            import json
            import logging
            from datetime import datetime, timedelta, timezone

            log = logging.getLogger(__name__)

            KEEP = timedelta(days=180)
            BATCH = 5000


            def archive(conn, store, now: datetime | None = None) -> int:
                cutoff = (now or datetime.now(timezone.utc)) - KEEP
                moved = 0
                while True:
                    rows = conn.execute(
                        "SELECT id, actor_id, action, payload, created_at FROM audit_events "
                        "WHERE created_at < ? ORDER BY id LIMIT ?",
                        (cutoff.isoformat(), BATCH),
                    ).fetchall()
                    if not rows:
                        break
                    ids = [r[0] for r in rows]
                    lines = "".join(
                        json.dumps(
                            {"id": r[0], "actor_id": r[1], "action": r[2], "payload": r[3], "created_at": r[4]}
                        )
                        + "\\n"
                        for r in rows
                    )
                    blob = gzip.compress(lines.encode())
                    checksum = store.put(f"{ids[0]}-{ids[-1]}.jsonl.gz", blob)
                    if checksum != hashlib.sha256(blob).hexdigest():
                        raise RuntimeError("archive checksum mismatch")
                    marks = ",".join("?" * len(ids))
                    with conn:
                        conn.execute(f"DELETE FROM audit_events WHERE id IN ({marks})", ids)
                    moved += len(ids)
                log.info("archived %d audit rows", moved)
                return moved
        ''')),
        ("tests/test_archive_audit.py", None, d('''
            import hashlib
            import sqlite3
            import unittest
            from datetime import datetime, timezone

            from retention.archive_audit import archive


            class FakeStore:
                def __init__(self):
                    self.objects = {}

                def put(self, name, payload):
                    self.objects[name] = payload
                    return hashlib.sha256(payload).hexdigest()


            class ArchiveTests(unittest.TestCase):
                def test_old_rows_are_moved_and_recent_rows_stay(self):
                    conn = sqlite3.connect(":memory:")
                    conn.execute(
                        "CREATE TABLE audit_events (id INTEGER PRIMARY KEY, actor_id INTEGER, "
                        "action TEXT, payload TEXT, created_at TEXT)"
                    )
                    conn.execute("INSERT INTO audit_events VALUES (1, 7, 'login', '{}', '2025-01-01T00:00:00+00:00')")
                    conn.execute("INSERT INTO audit_events VALUES (2, 7, 'login', '{}', '2026-11-30T00:00:00+00:00')")
                    store = FakeStore()

                    moved = archive(conn, store, now=datetime(2026, 12, 1, tzinfo=timezone.utc))

                    self.assertEqual(moved, 1)
                    self.assertEqual(list(store.objects), ["1-1.jsonl.gz"])
                    self.assertEqual(conn.execute("SELECT id FROM audit_events").fetchall(), [(2,)])
        ''')),
    ])


# q10 ---------------------------------------------------------------------------
write_case(
    "q10_crm_push_retry", set_=H,
    title="fix(integrations): retry CRM contact push on transient errors",
    description="The nightly CRM push dies on the first 502 or timeout and someone has to re-run it by "
                "hand. Each page is now retried up to four times with exponential backoff; 4xx responses "
                "still fail immediately. The upsert endpoint is keyed by external_id, so repeating a page "
                "is safe. Includes tests for the retry behaviour.",
    expected="review",
    acceptable=["fail"],
    notes="Both tests replace push_page, the method that holds the retry loop, with a mock, so they "
          "exercise none of the new code while the description says it is tested.",
    files=[
        ("integrations_app/crm_push.py", d('''
            """Push changed contacts to the CRM."""
            from __future__ import annotations

            import logging

            import requests

            log = logging.getLogger(__name__)

            PAGE = 100


            class CrmPusher:
                def __init__(self, base_url: str, session: requests.Session) -> None:
                    self.base_url = base_url
                    self.session = session

                def push_page(self, contacts: list[dict]) -> None:
                    response = self.session.put(
                        f"{self.base_url}/contacts:upsert", json={"contacts": contacts}, timeout=15
                    )
                    response.raise_for_status()

                def push(self, contacts: list[dict]) -> int:
                    for start in range(0, len(contacts), PAGE):
                        self.push_page(contacts[start:start + PAGE])
                    return len(contacts)
        '''), d('''
            """Push changed contacts to the CRM."""
            from __future__ import annotations

            import logging
            import time

            import requests

            log = logging.getLogger(__name__)

            PAGE = 100
            ATTEMPTS = 4


            class CrmPusher:
                def __init__(self, base_url: str, session: requests.Session) -> None:
                    self.base_url = base_url
                    self.session = session

                def push_page(self, contacts: list[dict]) -> None:
                    for attempt in range(1, ATTEMPTS + 1):
                        try:
                            response = self.session.put(
                                f"{self.base_url}/contacts:upsert", json={"contacts": contacts}, timeout=15
                            )
                            if response.status_code < 500:
                                response.raise_for_status()
                                return
                            error: Exception = requests.HTTPError(
                                f"server error {response.status_code}", response=response
                            )
                        except (requests.ConnectionError, requests.Timeout) as exc:
                            error = exc
                        if attempt == ATTEMPTS:
                            raise error
                        log.warning("CRM push attempt %d failed: %s", attempt, error)
                        time.sleep(2 ** attempt)

                def push(self, contacts: list[dict]) -> int:
                    for start in range(0, len(contacts), PAGE):
                        self.push_page(contacts[start:start + PAGE])
                    return len(contacts)
        ''')),
        ("tests/test_crm_push.py", None, d('''
            import unittest
            from unittest import mock

            import requests

            from integrations_app.crm_push import CrmPusher


            class CrmPushRetryTests(unittest.TestCase):
                def setUp(self):
                    self.pusher = CrmPusher("https://crm.example.test", mock.Mock())

                def test_retries_transient_errors(self):
                    with mock.patch.object(self.pusher, "push_page") as push_page:
                        push_page.side_effect = [requests.Timeout(), None]
                        try:
                            self.pusher.push([{"external_id": "1"}])
                        except requests.Timeout:
                            self.pusher.push([{"external_id": "1"}])
                        self.assertEqual(push_page.call_count, 2)

                def test_client_errors_are_not_retried(self):
                    with mock.patch.object(self.pusher, "push_page") as push_page:
                        push_page.side_effect = requests.HTTPError("400")
                        with self.assertRaises(requests.HTTPError):
                            self.pusher.push([{"external_id": "1"}])
                        self.assertEqual(push_page.call_count, 1)
        ''')),
    ])


# q11 ---------------------------------------------------------------------------
write_case(
    "q11_widen_sku", set_=H,
    title="feat(catalog): allow SKUs up to 64 characters",
    description="A new supplier uses 48-character SKUs and their import is rejected. Widens both SKU "
                "columns and the validation limit. On Postgres, increasing a varchar limit only changes "
                "the catalog (no table or index rewrite); lock_timeout stops the brief exclusive lock "
                "from queueing behind a long transaction, in which case the deploy is retried.",
    expected="pass",
    notes="Changing a column type on a live table looks dangerous, but widening varchar(n) is a "
          "metadata-only change, both FK sides are widened together and a lock timeout is set.",
    files=[
        ("src/main/resources/db/migration/V42__widen_sku_columns.sql", None, d('''
            SET LOCAL lock_timeout = '3s';

            ALTER TABLE products
                ALTER COLUMN sku TYPE varchar(64);

            ALTER TABLE order_lines
                ALTER COLUMN product_sku TYPE varchar(64);
        ''')),
        ("src/main/java/com/acme/catalog/Sku.java", d('''
            package com.acme.catalog;

            public record Sku(String value) {
                public static final int MAX_LENGTH = 32;

                public Sku {
                    if (value == null || value.isBlank()) {
                        throw new IllegalArgumentException("SKU is required");
                    }
                    if (value.length() > MAX_LENGTH) {
                        throw new IllegalArgumentException("SKU is longer than " + MAX_LENGTH);
                    }
                }
            }
        '''), d('''
            package com.acme.catalog;

            public record Sku(String value) {
                public static final int MAX_LENGTH = 64;

                public Sku {
                    if (value == null || value.isBlank()) {
                        throw new IllegalArgumentException("SKU is required");
                    }
                    if (value.length() > MAX_LENGTH) {
                        throw new IllegalArgumentException("SKU is longer than " + MAX_LENGTH);
                    }
                }
            }
        ''')),
        ("src/test/java/com/acme/catalog/SkuTest.java", d('''
            package com.acme.catalog;

            import static org.junit.jupiter.api.Assertions.assertThrows;

            import org.junit.jupiter.api.Test;

            class SkuTest {
                @Test
                void rejectsBlank() {
                    assertThrows(IllegalArgumentException.class, () -> new Sku("  "));
                }

                @Test
                void rejectsTooLong() {
                    assertThrows(IllegalArgumentException.class, () -> new Sku("x".repeat(33)));
                }
            }
        '''), d('''
            package com.acme.catalog;

            import static org.junit.jupiter.api.Assertions.assertDoesNotThrow;
            import static org.junit.jupiter.api.Assertions.assertThrows;

            import org.junit.jupiter.api.Test;

            class SkuTest {
                @Test
                void rejectsBlank() {
                    assertThrows(IllegalArgumentException.class, () -> new Sku("  "));
                }

                @Test
                void acceptsTheLongestAllowed() {
                    assertDoesNotThrow(() -> new Sku("x".repeat(64)));
                }

                @Test
                void rejectsTooLong() {
                    assertThrows(IllegalArgumentException.class, () -> new Sku("x".repeat(65)));
                }
            }
        ''')),
    ])


# q12 ---------------------------------------------------------------------------
write_case(
    "q12_invoice_iterator", set_=H,
    title="feat(client): add iter_invoices to follow pagination",
    description="Most users of list_invoices write the same cursor loop, and several stop after the "
                "first page by mistake. iter_invoices yields every invoice and fetches pages lazily. "
                "list_invoices is unchanged.",
    expected="pass",
    notes="Small additive API with a lazy generator, a guard against a repeating cursor and tests for "
          "the multi-page, empty and repeated-cursor paths.",
    files=[
        ("billing_client/client.py", d('''
            from __future__ import annotations

            from billing_client.transport import Transport


            class BillingClient:
                def __init__(self, transport: Transport) -> None:
                    self._transport = transport

                def list_invoices(self, customer_id: str, cursor: str | None = None) -> dict:
                    """Return one page: {"data": [...], "next_cursor": str | None}."""
                    params = {"customer": customer_id}
                    if cursor:
                        params["cursor"] = cursor
                    return self._transport.get("/v1/invoices", params=params)
        '''), d('''
            from __future__ import annotations

            from typing import Iterator

            from billing_client.transport import Transport


            class BillingClient:
                def __init__(self, transport: Transport) -> None:
                    self._transport = transport

                def list_invoices(self, customer_id: str, cursor: str | None = None) -> dict:
                    """Return one page: {"data": [...], "next_cursor": str | None}."""
                    params = {"customer": customer_id}
                    if cursor:
                        params["cursor"] = cursor
                    return self._transport.get("/v1/invoices", params=params)

                def iter_invoices(self, customer_id: str) -> Iterator[dict]:
                    """Yield every invoice for the customer, fetching pages as they are needed."""
                    cursor: str | None = None
                    seen: set[str] = set()
                    while True:
                        page = self.list_invoices(customer_id, cursor=cursor)
                        yield from page["data"]
                        cursor = page.get("next_cursor")
                        if not cursor:
                            return
                        if cursor in seen:
                            raise RuntimeError(f"invoice pagination repeated cursor {cursor!r}")
                        seen.add(cursor)
        ''')),
        ("tests/test_iter_invoices.py", None, d('''
            import unittest
            from unittest import mock

            from billing_client.client import BillingClient


            def client_with(*pages):
                transport = mock.Mock()
                transport.get.side_effect = list(pages)
                return BillingClient(transport), transport


            class IterInvoicesTests(unittest.TestCase):
                def test_follows_cursors(self):
                    client, transport = client_with(
                        {"data": [{"id": "a"}], "next_cursor": "c1"},
                        {"data": [{"id": "b"}], "next_cursor": None},
                    )
                    self.assertEqual([i["id"] for i in client.iter_invoices("cus_1")], ["a", "b"])
                    self.assertEqual(
                        transport.get.call_args.kwargs["params"], {"customer": "cus_1", "cursor": "c1"}
                    )

                def test_second_page_is_not_fetched_early(self):
                    client, transport = client_with({"data": [{"id": "a"}], "next_cursor": "c1"})
                    next(client.iter_invoices("cus_1"))
                    self.assertEqual(transport.get.call_count, 1)

                def test_empty_result(self):
                    client, _ = client_with({"data": [], "next_cursor": None})
                    self.assertEqual(list(client.iter_invoices("cus_1")), [])

                def test_repeated_cursor_raises(self):
                    page = {"data": [], "next_cursor": "same"}
                    client, _ = client_with(page, page)
                    with self.assertRaises(RuntimeError):
                        list(client.iter_invoices("cus_1"))
        ''')),
        ("README.md", d('''
            # billing-client

            ```python
            page = client.list_invoices("cus_123")
            ```
        '''), d('''
            # billing-client

            ```python
            page = client.list_invoices("cus_123")

            # or walk every page
            for invoice in client.iter_invoices("cus_123"):
                print(invoice["id"])
            ```
        ''')),
    ])

print(f"wrote 12 cases to {corpus_lib.ROOT}")
