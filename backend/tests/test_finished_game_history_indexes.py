import importlib.util
import unittest
from pathlib import Path

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, inspect


MIGRATION_PATH = (
    Path(__file__).resolve().parents[1]
    / "alembic"
    / "versions"
    / "2a9c5e1f4b73_index_finished_game_history.py"
)
SPEC = importlib.util.spec_from_file_location(
    "finished_game_history_index_migration",
    MIGRATION_PATH,
)
MIGRATION = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MIGRATION)


class FinishedGameHistoryIndexTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://")
        with self.engine.begin() as connection:
            for table_name in MIGRATION.GAME_TABLES:
                connection.exec_driver_sql(
                    f"CREATE TABLE {table_name} ("
                    "id INTEGER PRIMARY KEY, "
                    "status VARCHAR(16) NOT NULL, "
                    "updated_at DATETIME NOT NULL)"
                )
            connection.exec_driver_sql(
                "INSERT INTO chess_games (id, status, updated_at) VALUES "
                "(1, 'finished', '2026-01-01'), "
                "(2, 'active', '2026-01-02'), "
                "(3, 'finished', '2026-01-03')"
            )

    def tearDown(self):
        self.engine.dispose()

    def test_partial_indexes_support_finished_game_sort_and_are_repeatable(self):
        with self.engine.begin() as connection:
            migration_context = MigrationContext.configure(connection)
            with Operations.context(migration_context):
                MIGRATION.upgrade()
                MIGRATION.upgrade()

            schema = inspect(connection)
            for table_name in MIGRATION.GAME_TABLES:
                index_name = f"ix_{table_name}_finished_updated_at"
                indexes = {index["name"]: index for index in schema.get_indexes(table_name)}
                self.assertIn(index_name, indexes)
                self.assertEqual(indexes[index_name]["column_names"], ["updated_at"])
                self.assertIn(
                    "status = 'finished'",
                    str(indexes[index_name]["dialect_options"]["sqlite_where"]),
                )

            plan = connection.exec_driver_sql(
                "EXPLAIN QUERY PLAN "
                "SELECT id FROM chess_games "
                "WHERE status = 'finished' "
                "ORDER BY updated_at DESC LIMIT 1000"
            ).all()
            self.assertTrue(
                any(
                    "ix_chess_games_finished_updated_at" in row[3]
                    for row in plan
                ),
                plan,
            )
            finished_ids = connection.exec_driver_sql(
                "SELECT id FROM chess_games "
                "WHERE status = 'finished' ORDER BY updated_at DESC"
            ).scalars().all()
            self.assertEqual(finished_ids, [3, 1])


if __name__ == "__main__":
    unittest.main()
