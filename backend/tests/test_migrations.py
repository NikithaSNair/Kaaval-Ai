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

            expected_tables = {
                "alembic_version",
                "cases",
                "entities",
                "entity_links",
                "evidence_files",
                "indicators",
                "messages",
                "reports",
                "timeline_events",
            }
            self.assertTrue(expected_tables.issubset(tables))


if __name__ == "__main__":
    unittest.main()
