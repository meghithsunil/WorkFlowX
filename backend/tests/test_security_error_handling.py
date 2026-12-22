"""Tests for database parameter redaction and safe server error responses."""

import unittest

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.exc import OperationalError

from app.core.config import Settings
from app.database.connection import engine
from app.main import handle_unexpected_error


class SecurityErrorHandlingTests(unittest.TestCase):
    def test_engine_hides_bound_values_from_sqlalchemy_errors(self) -> None:
        self.assertTrue(engine.hide_parameters)
        test_engine = create_engine(
            "sqlite+pysqlite://",
            hide_parameters=engine.hide_parameters,
        )
        sensitive_value = "synthetic-password-hash-and-token-value"
        try:
            with self.assertRaises(OperationalError) as raised:
                with test_engine.connect() as connection:
                    connection.execute(
                        text(
                            "SELECT secret_column FROM absent_table "
                            "WHERE secret_column = :sensitive"
                        ),
                        {"sensitive": sensitive_value},
                    )
            error_text = str(raised.exception)
            self.assertNotIn(sensitive_value, error_text)
            self.assertIn("SQL parameters hidden", error_text)
        finally:
            test_engine.dispose()

    def test_deployed_configuration_cannot_enable_debug_tracebacks(self) -> None:
        production = Settings(
            _env_file=None,
            environment="production",
            debug=True,
        )
        staging = Settings(
            _env_file=None,
            environment="StAgInG",
            debug=True,
        )
        testing = Settings(
            _env_file=None,
            environment="testing",
            debug=True,
        )
        local = Settings(
            _env_file=None,
            environment="development",
            debug=True,
        )

        self.assertFalse(production.debug_enabled)
        self.assertFalse(staging.debug_enabled)
        self.assertFalse(testing.debug_enabled)
        self.assertTrue(local.debug_enabled)
        self.assertFalse(FastAPI(debug=production.debug_enabled).debug)
        self.assertTrue(FastAPI(debug=local.debug_enabled).debug)

    def test_unexpected_error_response_and_logs_are_generic(self) -> None:
        sensitive_values = (
            "synthetic-plain-password",
            "$argon2id$synthetic-password-hash",
            "synthetic-jwt-signing-secret",
            "mysql+pymysql://review:synthetic-db-password@localhost/workflowx_db",
        )
        test_app = FastAPI(debug=False)
        test_app.add_exception_handler(Exception, handle_unexpected_error)

        @test_app.get("/test-error")
        def raise_sensitive_error() -> None:
            raise RuntimeError(" | ".join(sensitive_values))

        with self.assertLogs("workflowx", level="ERROR") as captured_logs:
            with TestClient(test_app, raise_server_exceptions=False) as client:
                response = client.get("/test-error")

        self.assertEqual(response.status_code, 500)
        self.assertEqual(
            response.json(),
            {"detail": "An unexpected server error occurred."},
        )
        for value in sensitive_values:
            self.assertNotIn(value, response.text)
            self.assertNotIn(value, "\n".join(captured_logs.output))


if __name__ == "__main__":
    unittest.main()
