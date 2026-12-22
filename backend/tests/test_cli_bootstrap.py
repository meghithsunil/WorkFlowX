"""Offline regression tests for platform admin CLI model registration."""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker

import app.cli as cli_module
from app.modules.platform_admin.models import PlatformAdministrator


class CLIBootstrapMapperTests(unittest.TestCase):
    def test_fresh_process_import_of_cli_configures_all_orm_mappers(self) -> None:
        backend_dir = Path(__file__).resolve().parents[1]
        env = os.environ.copy()
        env["PYTHONPATH"] = str(backend_dir)
        env["WORKFLOWX_DISABLE_DOTENV"] = "1"
        env["DATABASE_URL"] = "mysql+pymysql://offline:offline@127.0.0.1:0/offline_unused?charset=utf8mb4"

        script = (
            "from sqlalchemy import create_engine, select; "
            "from sqlalchemy.orm import Session, configure_mappers; "
            "import app.cli; "
            "from app.database.base import Base; "
            "from app.modules.platform_admin.models import PlatformAdministrator; "
            "configure_mappers(); "
            "eng = create_engine('sqlite+pysqlite:///:memory:'); "
            "Base.metadata.create_all(eng); "
            "session = Session(eng); "
            "assert session.scalar(select(PlatformAdministrator.id).limit(1)) is None; "
            "session.close()"
        )
        proc = subprocess.run(
            [sys.executable, "-c", script],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(
            proc.returncode,
            0,
            f"stdout:\n{proc.stdout}\nstderr:\n{proc.stderr}",
        )

    def test_bootstrap_rejects_non_mysql_engine_without_db_writes(self) -> None:
        sqlite_engine = create_engine("sqlite+pysqlite:///:memory:")
        sqlite_session_local = sessionmaker(bind=sqlite_engine, class_=Session)
        try:
            with (
                patch("builtins.input", side_effect=["admin@example.com", "Platform Admin"]),
                patch("getpass.getpass", side_effect=["StrongPass1234", "StrongPass1234"]),
                patch.object(cli_module, "engine", sqlite_engine),
                patch.object(cli_module, "SessionLocal", sqlite_session_local),
            ):
                exit_code = cli_module.bootstrap_platform_admin()
            self.assertEqual(exit_code, 5)
        finally:
            sqlite_engine.dispose()

    def test_bootstrap_validates_name_and_password_before_db_access(self) -> None:
        with (
            patch("builtins.input", side_effect=["admin@example.com", ""]),
            patch("getpass.getpass", side_effect=["StrongPass1234", "StrongPass1234"]),
        ):
            self.assertEqual(cli_module.bootstrap_platform_admin(), 2)

        with (
            patch("builtins.input", side_effect=["admin@example.com", "Platform Admin"]),
            patch("getpass.getpass", side_effect=["short", "short"]),
        ):
            self.assertEqual(cli_module.bootstrap_platform_admin(), 2)

        with (
            patch("builtins.input", side_effect=["admin@example.com", "Platform Admin"]),
            patch("getpass.getpass", side_effect=["StrongPass1234", "MismatchPass12"]),
        ):
            self.assertEqual(cli_module.bootstrap_platform_admin(), 2)


if __name__ == "__main__":
    unittest.main()
