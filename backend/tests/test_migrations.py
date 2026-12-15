import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest


class MigrationTests(unittest.TestCase):
    def test_baseline_upgrade_on_empty_database(self) -> None:
        backend_dir = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as temp_dir:
            database_path = Path(temp_dir) / "database.sqlite3"
            environment = os.environ.copy()
            environment["DATABASE_URL"] = f"sqlite:///{database_path}"

            subprocess.run(
                [sys.executable, "-m", "alembic", "upgrade", "head"],
                cwd=backend_dir,
                env=environment,
                check=True,
            )

            with sqlite3.connect(database_path) as connection:
                tables = {
                    row[0]
                    for row in connection.execute(
                        "SELECT name FROM sqlite_master WHERE type = ?",
                        ("table",),
                    )
                }
                custody_indexes = {
                    row[1]
                    for row in connection.execute("PRAGMA index_list('custody_events')")
                }

            expected_tables = {
                "alembic_version",
                "cases",
                "entities",
                "entity_links",
                "entity_messages",
                "evidence_files",
                "finding_reviews",
                "indicator_messages",
                "indicators",
                "messages",
                "reports",
                "timeline_events",
                "custody_events",
            }
            self.assertTrue(expected_tables.issubset(tables))
            self.assertTrue(
                any(
                    "uq_custody_event_evidence_seq" in name
                    or "sqlite_autoindex_custody_events" in name
                    for name in custody_indexes
                )
            )

            with sqlite3.connect(database_path) as connection:
                connection.execute("PRAGMA foreign_keys = OFF")
                connection.execute(
                    "INSERT INTO custody_events (id, evidence_id, seq, action, details, prev_hash, event_hash, timestamp) "
                    "VALUES ('c1', 'e1', 1, 'SUBMIT_NEW', '{}', '0', 'h1', '2026-01-01 00:00:00')"
                )
                with self.assertRaises(sqlite3.IntegrityError):
                    connection.execute(
                        "INSERT INTO custody_events (id, evidence_id, seq, action, details, prev_hash, event_hash, timestamp) "
                        "VALUES ('c2', 'e1', 1, 'FORK', '{}', '0', 'h2', '2026-01-01 00:00:00')"
                    )
                connection.execute("DELETE FROM custody_events WHERE id = 'c1'")

            subprocess.run(
                [sys.executable, "-m", "alembic", "downgrade", "-1"],
                cwd=backend_dir,
                env=environment,
                check=True,
            )
            subprocess.run(
                [sys.executable, "-m", "alembic", "upgrade", "head"],
                cwd=backend_dir,
                env=environment,
                check=True,
            )

    def test_entity_messages_migration_backfill_and_indexes(self) -> None:
        backend_dir = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as temp_dir:
            database_path = Path(temp_dir) / "backfill.sqlite3"
            environment = os.environ.copy()
            environment["DATABASE_URL"] = f"sqlite:///{database_path}"

            # Upgrade right before fa9ae102da77 and seed legacy entities.source_message_ids data
            subprocess.run(
                [sys.executable, "-m", "alembic", "upgrade", "0400cc221986"],
                cwd=backend_dir,
                env=environment,
                check=True,
            )

            with sqlite3.connect(database_path) as conn:
                conn.execute(
                    "INSERT INTO cases (id, case_number, status, data_class, tz, settings, created_at, updated_at) "
                    "VALUES ('c-a', 'KAAVAL-2026-001', 'open', 'unknown', 'Asia/Kolkata', '{}', '2026-01-01', '2026-01-01')"
                )
                conn.execute(
                    "INSERT INTO cases (id, case_number, status, data_class, tz, settings, created_at, updated_at) "
                    "VALUES ('c-b', 'KAAVAL-2026-002', 'open', 'unknown', 'Asia/Kolkata', '{}', '2026-01-01', '2026-01-01')"
                )
                conn.execute(
                    "INSERT INTO messages (id, case_id, source, content, is_media) "
                    "VALUES ('m-a1', 'c-a', 'whatsapp', 'hello', 0)"
                )
                conn.execute(
                    "INSERT INTO messages (id, case_id, source, content, is_media) "
                    "VALUES ('m-b1', 'c-b', 'whatsapp', 'other case', 0)"
                )
                # Valid, duplicate, empty, non-string, missing, and cross-case message IDs
                conn.execute(
                    "INSERT INTO entities (id, case_id, entity_type, value, normalized_value, source_message_ids) "
                    "VALUES ('e-a1', 'c-a', 'person', 'Asha', 'asha', '[\"m-a1\", \"m-a1\", \"\", 123, null, \"missing-m\", \"m-b1\"]')"
                )
                # Malformed JSON text must not fail migration backfill
                conn.execute(
                    "INSERT INTO entities (id, case_id, entity_type, value, normalized_value, source_message_ids) "
                    "VALUES ('e-bad-json', 'c-a', 'person', 'BadJson', 'badjson', '{not valid json')"
                )
                # Valid non-list JSON object must not fail migration backfill
                conn.execute(
                    "INSERT INTO entities (id, case_id, entity_type, value, normalized_value, source_message_ids) "
                    "VALUES ('e-non-list', 'c-a', 'person', 'NonList', 'nonlist', '{\"bad\": \"object\"}')"
                )
                conn.commit()

            subprocess.run(
                [sys.executable, "-m", "alembic", "upgrade", "fa9ae102da77"],
                cwd=backend_dir,
                env=environment,
                check=True,
            )

            with sqlite3.connect(database_path) as conn:
                em_rows = conn.execute(
                    "SELECT case_id, entity_id, message_id FROM entity_messages"
                ).fetchall()
                self.assertEqual(em_rows, [("c-a", "e-a1", "m-a1")])

                msg_indexes = {
                    row[1] for row in conn.execute("PRAGMA index_list('messages')")
                }
                ent_indexes = {
                    row[1] for row in conn.execute("PRAGMA index_list('entities')")
                }
                em_indexes = {
                    row[1] for row in conn.execute("PRAGMA index_list('entity_messages')")
                }
                self.assertIn("ix_messages_case_evidence", msg_indexes)
                self.assertIn("ix_messages_case_timestamp", msg_indexes)
                self.assertIn("ix_entities_case_first_seen", ent_indexes)
                self.assertIn("ix_entity_messages_case_message", em_indexes)
                self.assertIn("ix_entity_messages_message_id", em_indexes)

            subprocess.run(
                [sys.executable, "-m", "alembic", "downgrade", "0400cc221986"],
                cwd=backend_dir,
                env=environment,
                check=True,
            )
            with sqlite3.connect(database_path) as conn:
                tables_after_down = {
                    row[0]
                    for row in conn.execute(
                        "SELECT name FROM sqlite_master WHERE type = 'table'"
                    )
                }
                self.assertNotIn("entity_messages", tables_after_down)
                # All 3 existing entity rows preserved on downgrade
                ent_count = conn.execute("SELECT COUNT(*) FROM entities").fetchone()[0]
                self.assertEqual(ent_count, 3)

            subprocess.run(
                [sys.executable, "-m", "alembic", "upgrade", "fa9ae102da77"],
                cwd=backend_dir,
                env=environment,
                check=True,
            )
            with sqlite3.connect(database_path) as conn:
                em_rows_re = conn.execute(
                    "SELECT case_id, entity_id, message_id FROM entity_messages"
                ).fetchall()
                self.assertEqual(em_rows_re, [("c-a", "e-a1", "m-a1")])

    def test_phase3_intelligence_schema_upgrade_backfill_downgrade_reupgrade(self) -> None:
        backend_dir = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as temp_dir:
            database_path = Path(temp_dir) / "phase3_mig.sqlite3"
            environment = os.environ.copy()
            environment["DATABASE_URL"] = f"sqlite:///{database_path}"

            # Upgrade to previous head (fa9ae102da77) and seed non-empty existing rows
            subprocess.run(
                [sys.executable, "-m", "alembic", "upgrade", "fa9ae102da77"],
                cwd=backend_dir,
                env=environment,
                check=True,
            )

            with sqlite3.connect(database_path) as conn:
                conn.execute(
                    "INSERT INTO users (id, email, password_hash, role, active, created_at) "
                    "VALUES ('u-1', 'inv@example.org', 'hash', 'investigator', 1, '2026-01-01')"
                )
                conn.execute(
                    "INSERT INTO cases (id, case_number, status, data_class, tz, settings, created_at, updated_at) "
                    "VALUES ('c-a', 'KAAVAL-2026-001', 'open', 'unknown', 'Asia/Kolkata', '{}', '2026-01-01', '2026-01-01')"
                )
                conn.execute(
                    "INSERT INTO cases (id, case_number, status, data_class, tz, settings, created_at, updated_at) "
                    "VALUES ('c-b', 'KAAVAL-2026-002', 'open', 'unknown', 'Asia/Kolkata', '{}', '2026-01-01', '2026-01-01')"
                )
                conn.execute(
                    "INSERT INTO messages (id, case_id, source, content, is_media) "
                    "VALUES ('m-a1', 'c-a', 'whatsapp', 'dont tell mom', 0)"
                )
                conn.execute(
                    "INSERT INTO messages (id, case_id, source, content, is_media) "
                    "VALUES ('m-b1', 'c-b', 'whatsapp', 'other case message', 0)"
                )
                # Pre-existing report using shared prioritylevel enum
                conn.execute(
                    "INSERT INTO reports (id, case_id, priority, overall_confidence, generated_at, generated_by) "
                    "VALUES ('r-1', 'c-a', 'HIGH', 0.8, '2026-01-02', 'tester')"
                )
                # Two identical-type indicators in the same case -> must receive collision-safe distinct dedup_keys
                conn.execute(
                    "INSERT INTO indicators (id, case_id, indicator_type, description, confidence, evidence_message_ids, detected_at, model_version) "
                    "VALUES ('ind-1', 'c-a', 'secrecy_request', 'Legacy finding 1', 0.87, '[\"m-a1\", \"m-a1\", \"m-b1\", \"missing-m\"]', '2026-02-01 10:00:00', 'legacy-v0')"
                )
                conn.execute(
                    "INSERT INTO indicators (id, case_id, indicator_type, description, confidence, evidence_message_ids, detected_at, model_version) "
                    "VALUES ('ind-2', 'c-a', 'secrecy_request', 'Legacy finding 2', 0.42, '[\"m-a1\"]', '2026-02-02 10:00:00', 'legacy-v0')"
                )
                conn.execute(
                    "INSERT INTO indicators (id, case_id, indicator_type, description, confidence, evidence_message_ids, detected_at) "
                    "VALUES ('ind-bad', 'c-a', 'threats_coercion', 'Malformed JSON legacy', 0.15, '{not json', '2026-02-03 10:00:00')"
                )
                # Legacy TimelineEvent without dedup_key
                conn.execute(
                    "INSERT INTO timeline_events (id, case_id, event_time, event_type, description, importance) "
                    "VALUES ('te-1', 'c-a', '2026-02-01 10:00:00', 'manual_note', 'Pre-existing manual event', 3)"
                )
                conn.commit()

            # Upgrade to new head (4a55d097a1bf)
            subprocess.run(
                [sys.executable, "-m", "alembic", "upgrade", "head"],
                cwd=backend_dir,
                env=environment,
                check=True,
            )

            with sqlite3.connect(database_path) as conn:
                conn.execute("PRAGMA foreign_keys = ON")

                ind_cols = {
                    row[1] for row in conn.execute("PRAGMA table_info('indicators')")
                }
                self.assertIn("detection_strength", ind_cols)
                self.assertNotIn("confidence", ind_cols)
                for col in (
                    "evidence_file_id",
                    "strength_band",
                    "evidence_completeness",
                    "priority",
                    "priority_overridden",
                    "detector_type",
                    "detector_meta",
                    "dedup_key",
                    "review_status",
                    "reviewed_by",
                    "reviewed_at",
                    "evidence_stale",
                    "evidence_stale_at",
                    "evidence_snapshot",
                    "supersedes_indicator_id",
                    "updated_at",
                ):
                    self.assertIn(col, ind_cols)

                rows = conn.execute(
                    "SELECT id, detection_strength, strength_band, priority, review_status, dedup_key, updated_at "
                    "FROM indicators ORDER BY id"
                ).fetchall()
                by_id = {r[0]: r for r in rows}
                self.assertAlmostEqual(by_id["ind-1"][1], 0.87)
                self.assertAlmostEqual(by_id["ind-2"][1], 0.42)
                self.assertAlmostEqual(by_id["ind-bad"][1], 0.15)
                self.assertEqual(by_id["ind-1"][2], "low")
                self.assertEqual(by_id["ind-1"][3], "LOW")
                self.assertEqual(by_id["ind-1"][4], "pending")
                self.assertTrue(by_id["ind-1"][5].startswith("legacy:"))
                self.assertTrue(by_id["ind-2"][5].startswith("legacy:"))
                self.assertNotEqual(by_id["ind-1"][5], by_id["ind-2"][5])
                self.assertIsNotNone(by_id["ind-1"][6])

                # Enforce uq_indicator_case_dedup
                with self.assertRaises(sqlite3.IntegrityError):
                    conn.execute(
                        "INSERT INTO indicators (id, case_id, indicator_type, detection_strength, dedup_key, detected_at, updated_at) "
                        "VALUES ('ind-dup', 'c-a', 'secrecy_request', 0.1, ?, '2026-02-01', '2026-02-01')",
                        (by_id["ind-1"][5],),
                    )

                # indicator_messages backfilled only valid same-case links
                im_rows = sorted(
                    conn.execute(
                        "SELECT case_id, indicator_id, message_id, role FROM indicator_messages"
                    ).fetchall()
                )
                self.assertEqual(
                    im_rows,
                    [
                        ("c-a", "ind-1", "m-a1", "primary"),
                        ("c-a", "ind-2", "m-a1", "primary"),
                    ],
                )
                # Unique constraint on (indicator_id, message_id)
                with self.assertRaises(sqlite3.IntegrityError):
                    conn.execute(
                        "INSERT INTO indicator_messages (id, case_id, indicator_id, message_id, role, created_at) "
                        "VALUES ('im-dup', 'c-a', 'ind-1', 'm-a1', 'context', '2026-02-01')"
                    )

                # finding_reviews ON DELETE RESTRICT prevents deleting reviewed indicator
                conn.execute(
                    "INSERT INTO finding_reviews (id, case_id, indicator_id, reviewer_id, previous_status, new_status, previous_priority, new_priority, notes, created_at) "
                    "VALUES ('fr-1', 'c-a', 'ind-1', 'u-1', 'pending', 'accepted', 'LOW', 'MEDIUM', 'Confirmed', '2026-02-04')"
                )
                with self.assertRaises(sqlite3.IntegrityError):
                    conn.execute("DELETE FROM indicators WHERE id = 'ind-1'")
                conn.execute("DELETE FROM finding_reviews WHERE id = 'fr-1'")

                # timeline_events legacy row remains valid with NULL dedup_key; multiple NULLs allowed; duplicate non-null rejected
                te_row = conn.execute(
                    "SELECT dedup_key, updated_at FROM timeline_events WHERE id = 'te-1'"
                ).fetchone()
                self.assertIsNone(te_row[0])
                self.assertIsNotNone(te_row[1])
                conn.execute(
                    "INSERT INTO timeline_events (id, case_id, event_time, event_type, description, importance, dedup_key, updated_at) "
                    "VALUES ('te-2', 'c-a', '2026-02-02', 'manual_note', 'Second manual', 1, NULL, '2026-02-02')"
                )
                conn.execute(
                    "INSERT INTO timeline_events (id, case_id, event_time, event_type, description, importance, dedup_key, updated_at) "
                    "VALUES ('te-3', 'c-a', '2026-02-02', 'indicator:secrecy_request', 'Auto 1', 2, 'tl-k1', '2026-02-02')"
                )
                with self.assertRaises(sqlite3.IntegrityError):
                    conn.execute(
                        "INSERT INTO timeline_events (id, case_id, event_time, event_type, description, importance, dedup_key, updated_at) "
                        "VALUES ('te-4', 'c-a', '2026-02-02', 'indicator:secrecy_request', 'Dup Auto 1', 2, 'tl-k1', '2026-02-02')"
                    )

                ind_indexes = {
                    row[1] for row in conn.execute("PRAGMA index_list('indicators')")
                }
                im_indexes = {
                    row[1] for row in conn.execute("PRAGMA index_list('indicator_messages')")
                }
                fr_indexes = {
                    row[1] for row in conn.execute("PRAGMA index_list('finding_reviews')")
                }
                te_indexes = {
                    row[1] for row in conn.execute("PRAGMA index_list('timeline_events')")
                }
                self.assertIn("ix_indicators_case_review_priority", ind_indexes)
                self.assertIn("ix_indicators_case_evidence", ind_indexes)
                self.assertIn("ix_indicator_messages_case_message", im_indexes)
                self.assertIn("ix_indicator_messages_message_id", im_indexes)
                self.assertIn("ix_finding_reviews_indicator_created", fr_indexes)
                self.assertIn("ix_finding_reviews_case_created", fr_indexes)
                self.assertIn("ix_timeline_events_case_time", te_indexes)
                conn.commit()

            # Downgrade back to fa9ae102da77 -> verify clean reversal and data survival
            subprocess.run(
                [sys.executable, "-m", "alembic", "downgrade", "fa9ae102da77"],
                cwd=backend_dir,
                env=environment,
                check=True,
            )
            with sqlite3.connect(database_path) as conn:
                tables_down = {
                    row[0]
                    for row in conn.execute(
                        "SELECT name FROM sqlite_master WHERE type = 'table'"
                    )
                }
                self.assertNotIn("indicator_messages", tables_down)
                self.assertNotIn("finding_reviews", tables_down)
                down_cols = {
                    row[1] for row in conn.execute("PRAGMA table_info('indicators')")
                }
                self.assertIn("confidence", down_cols)
                self.assertNotIn("detection_strength", down_cols)
                conf_rows = dict(
                    conn.execute("SELECT id, confidence FROM indicators").fetchall()
                )
                self.assertAlmostEqual(conf_rows["ind-1"], 0.87)
                self.assertAlmostEqual(conf_rows["ind-2"], 0.42)
                self.assertAlmostEqual(conf_rows["ind-bad"], 0.15)
                self.assertEqual(
                    conn.execute("SELECT priority FROM reports WHERE id = 'r-1'").fetchone()[0],
                    "HIGH",
                )

            # Re-upgrade to head cleanly
            subprocess.run(
                [sys.executable, "-m", "alembic", "upgrade", "head"],
                cwd=backend_dir,
                env=environment,
                check=True,
            )
            with sqlite3.connect(database_path) as conn:
                re_rows = dict(
                    conn.execute("SELECT id, detection_strength FROM indicators").fetchall()
                )
                self.assertAlmostEqual(re_rows["ind-1"], 0.87)
                self.assertAlmostEqual(re_rows["ind-2"], 0.42)
                self.assertAlmostEqual(re_rows["ind-bad"], 0.15)
                self.assertEqual(
                    conn.execute("SELECT COUNT(*) FROM indicator_messages").fetchone()[0],
                    2,
                )


if __name__ == "__main__":
    unittest.main()
