"""Offline unit tests for Phase 10 production configuration hardening."""

from __future__ import annotations

import os
import subprocess
import sys
import unittest
from pathlib import Path

from pydantic import ValidationError

from app.core.config import Settings

BACKEND_DIR = Path(__file__).resolve().parents[1]


class ProductionConfigTests(unittest.TestCase):
    def test_development_defaults_preserved(self) -> None:
        cfg = Settings(_env_file=None)
        self.assertEqual(cfg.environment, "development")
        self.assertFalse(cfg.debug_enabled)
        self.assertFalse(cfg.can_expose_dev_invitation_token)
        self.assertFalse(cfg.can_dev_self_verify_email)

    def test_development_debug_enables_local_debug(self) -> None:
        cfg = Settings(_env_file=None, environment="development", debug=True)
        self.assertTrue(cfg.debug_enabled)

    def test_production_requires_explicit_database_url(self) -> None:
        with self.assertRaises(ValidationError) as ctx:
            Settings(
                _env_file=None,
                environment="production",
                jwt_secret_key="x" * 32,
            )
        self.assertIn("DATABASE_URL", str(ctx.exception))

    def test_production_rejects_blank_database_url(self) -> None:
        with self.assertRaises(ValidationError) as ctx:
            Settings(
                _env_file=None,
                environment="production",
                database_url="   ",
                jwt_secret_key="x" * 32,
            )
        self.assertIn("DATABASE_URL", str(ctx.exception))

    def test_production_requires_strong_jwt_secret(self) -> None:
        with self.assertRaises(ValidationError) as ctx:
            Settings(
                _env_file=None,
                environment="production",
                database_url="mysql+pymysql://app:pass@db.internal:3306/prod_db?charset=utf8mb4",
                jwt_secret_key="too-short",
            )
        self.assertIn("JWT_SECRET_KEY", str(ctx.exception))

    def test_production_accepts_valid_explicit_config(self) -> None:
        cfg = Settings(
            _env_file=None,
            environment="production",
            debug=True,
            database_url="mysql+pymysql://app:pass@db.internal:3306/prod_db?charset=utf8mb4",
            jwt_secret_key="s" * 48,
            dev_expose_invitation_token=True,
            dev_allow_self_email_verification=True,
        )
        self.assertFalse(cfg.debug_enabled)
        self.assertFalse(cfg.can_expose_dev_invitation_token)
        self.assertFalse(cfg.can_dev_self_verify_email)

    def test_docs_disabled_in_production_subprocess(self) -> None:
        env = {
            **os.environ,
            "PYTHONPATH": str(BACKEND_DIR),
            "WORKFLOWX_DISABLE_DOTENV": "1",
            "ENVIRONMENT": "production",
            "DEBUG": "true",
            "DATABASE_URL": "mysql+pymysql://app:pass@db.internal:3306/prod_db?charset=utf8mb4",
            "JWT_SECRET_KEY": "p" * 48,
            "RATE_LIMIT_STORAGE_URI": "memory://",
        }
        code = (
            "from app.main import app; "
            "assert app.docs_url is None; "
            "assert app.redoc_url is None; "
            "assert app.openapi_url is None; "
            "print('DOCS_DISABLED_OK')"
        )
        proc = subprocess.run(
            [sys.executable, "-c", code],
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertIn("DOCS_DISABLED_OK", proc.stdout)

    def test_docs_enabled_in_development_debug_subprocess(self) -> None:
        env = {
            **os.environ,
            "PYTHONPATH": str(BACKEND_DIR),
            "WORKFLOWX_DISABLE_DOTENV": "1",
            "ENVIRONMENT": "development",
            "DEBUG": "true",
        }
        code = (
            "from app.main import app; "
            "assert app.docs_url == '/docs'; "
            "assert app.redoc_url == '/redoc'; "
            "assert app.openapi_url == '/openapi.json'; "
            "print('DOCS_ENABLED_OK')"
        )
        proc = subprocess.run(
            [sys.executable, "-c", code],
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertIn("DOCS_ENABLED_OK", proc.stdout)


if __name__ == "__main__":
    unittest.main()
