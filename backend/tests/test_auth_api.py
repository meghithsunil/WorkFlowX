"""Authentication API tests using an isolated in-memory SQLite database."""

from datetime import UTC, datetime, timedelta
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool
from limits.errors import StorageError

import app.models  # noqa: F401 - register all tables in shared metadata
from app.core.config import Settings, settings
from app.core.rate_limit import build_limiter, limiter
from app.database.base import Base
from app.database.connection import get_db
from app.main import app
from app.modules.identity.models import User
from app.modules.identity.security import create_access_token, verify_password


class AuthenticationAPITests(unittest.TestCase):
    def setUp(self) -> None:
        limiter.reset()
        self.engine = create_engine(
            "sqlite+pysqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )

        @event.listens_for(self.engine, "connect")
        def enable_sqlite_foreign_keys(dbapi_connection, _connection_record) -> None:
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.close()

        Base.metadata.create_all(self.engine)
        self.previous_overrides = app.dependency_overrides.copy()

        def override_get_db():
            with Session(self.engine) as session:
                yield session

        app.dependency_overrides[get_db] = override_get_db
        self.secret_patcher = patch.object(
            settings,
            "jwt_secret_key",
            SecretStr("unit-test-only-key-with-at-least-32-bytes"),
        )
        self.secret_patcher.start()
        self.client = TestClient(app)
        self.client.__enter__()

    def tearDown(self) -> None:
        self.client.__exit__(None, None, None)
        app.dependency_overrides.clear()
        app.dependency_overrides.update(self.previous_overrides)
        self.secret_patcher.stop()
        self.engine.dispose()

    def register(self, **overrides):
        payload = {
            "name": "Example User",
            "email": "person@example.com",
            "password": "a-correct-horse-battery",
        }
        payload.update(overrides)
        return self.client.post("/api/v1/auth/register", json=payload)

    def test_successful_registration_stores_only_a_password_hash(self) -> None:
        response = self.register()
        self.assertEqual(response.status_code, 201)
        body = response.json()
        self.assertEqual(body["name"], "Example User")
        self.assertEqual(body["email"], "person@example.com")
        self.assertNotIn("password_hash", body)
        self.assertNotIn("password", body)

        with Session(self.engine) as session:
            user = session.scalar(select(User).where(User.email == body["email"]))
        self.assertTrue(user.password_hash.startswith("$argon2id$"))
        self.assertNotEqual(user.password_hash, "a-correct-horse-battery")
        self.assertTrue(verify_password("a-correct-horse-battery", user.password_hash))

    def test_duplicate_normalized_email_is_rejected(self) -> None:
        self.assertEqual(self.register().status_code, 201)
        response = self.register(email=" PERSON@EXAMPLE.COM ")
        self.assertEqual(response.status_code, 409)
        self.assertEqual(
            response.json()["detail"], "An account with this email already exists."
        )

    def test_successful_login_returns_a_signed_bearer_token(self) -> None:
        self.assertEqual(self.register().status_code, 201)
        response = self.client.post(
            "/api/v1/auth/login",
            json={
                "email": "PERSON@example.com",
                "password": "a-correct-horse-battery",
            },
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["token_type"], "bearer")
        self.assertGreater(response.json()["expires_in"], 0)
        self.assertNotIn("password_hash", response.json())

    def test_incorrect_password_and_unknown_email_have_same_login_error(self) -> None:
        self.assertEqual(self.register().status_code, 201)
        incorrect_password = self.client.post(
            "/api/v1/auth/login",
            json={"email": "person@example.com", "password": "incorrect-password"},
        )
        unknown_email = self.client.post(
            "/api/v1/auth/login",
            json={"email": "unknown@example.com", "password": "incorrect-password"},
        )
        self.assertEqual(incorrect_password.status_code, 401)
        self.assertEqual(unknown_email.status_code, 401)
        self.assertEqual(incorrect_password.json(), unknown_email.json())

    def test_missing_token_is_rejected(self) -> None:
        response = self.client.get("/api/v1/auth/me")
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.headers["www-authenticate"], "Bearer")

    def test_invalid_token_is_rejected(self) -> None:
        response = self.client.get(
            "/api/v1/auth/me", headers={"Authorization": "Bearer invalid.token.value"}
        )
        self.assertEqual(response.status_code, 401)

    def test_token_signed_with_wrong_key_is_rejected(self) -> None:
        self.assertEqual(self.register().status_code, 201)
        with Session(self.engine) as session:
            user_id = session.scalar(select(User.id))
        with patch.object(
            settings,
            "jwt_secret_key",
            SecretStr("different-test-signing-key-at-least-32-bytes"),
        ):
            invalid_signature_token = create_access_token(user_id)
        response = self.client.get(
            "/api/v1/auth/me",
            headers={"Authorization": f"Bearer {invalid_signature_token}"},
        )
        self.assertEqual(response.status_code, 401)

    def test_authenticated_current_user_response_is_allowlisted(self) -> None:
        self.assertEqual(self.register().status_code, 201)
        login = self.client.post(
            "/api/v1/auth/login",
            json={
                "email": "person@example.com",
                "password": "a-correct-horse-battery",
            },
        )
        token = login.json()["access_token"]
        response = self.client.get(
            "/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"}
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["name"], "Example User")
        self.assertEqual(response.json()["email"], "person@example.com")
        self.assertNotIn("password_hash", response.json())
        self.assertNotIn("password", response.json())

    def test_expired_token_is_rejected(self) -> None:
        self.assertEqual(self.register().status_code, 201)
        with Session(self.engine) as session:
            user_id = session.scalar(select(User.id))
        expired = create_access_token(
            user_id,
            now=datetime.now(UTC) - timedelta(minutes=settings.access_token_expire_minutes + 1),
        )
        response = self.client.get(
            "/api/v1/auth/me", headers={"Authorization": f"Bearer {expired}"}
        )
        self.assertEqual(response.status_code, 401)

    def test_password_validation_error_does_not_echo_password(self) -> None:
        attempted_password = "short"
        response = self.register(password=attempted_password)
        self.assertEqual(response.status_code, 422)
        self.assertNotIn(attempted_password, response.text)

    def test_auth_requests_within_limits_are_allowed(self) -> None:
        registration = self.register()
        login = self.client.post(
            "/api/v1/auth/login",
            json={
                "email": "person@example.com",
                "password": "a-correct-horse-battery",
            },
        )
        self.assertEqual(registration.status_code, 201)
        self.assertEqual(login.status_code, 200)
        self.assertIn("X-RateLimit-Remaining", registration.headers)
        self.assertIn("Retry-After", login.headers)

    def test_registration_limit_returns_429_with_retry_after(self) -> None:
        limit = int(settings.auth_register_rate_limit.split("/", maxsplit=1)[0])
        for account_number in range(limit):
            response = self.register(
                email=f"person{account_number}@example.com",
            )
            self.assertEqual(response.status_code, 201)

        exceeded = self.register(email="over-limit@example.com")
        self.assertEqual(exceeded.status_code, 429)
        self.assertIn("Retry-After", exceeded.headers)
        self.assertGreater(int(exceeded.headers["Retry-After"]), 0)
        self.assertNotIn("over-limit@example.com", exceeded.text)
        self.assertNotIn("a-correct-horse-battery", exceeded.text)

    def test_login_limit_returns_429_with_retry_after(self) -> None:
        self.assertEqual(self.register().status_code, 201)
        limit = int(settings.auth_login_rate_limit.split("/", maxsplit=1)[0])
        for _ in range(limit):
            response = self.client.post(
                "/api/v1/auth/login",
                json={
                    "email": "person@example.com",
                    "password": "a-correct-horse-battery",
                },
            )
            self.assertEqual(response.status_code, 200)

        exceeded = self.client.post(
            "/api/v1/auth/login",
            json={
                "email": "person@example.com",
                "password": "a-correct-horse-battery",
            },
        )
        self.assertEqual(exceeded.status_code, 429)
        self.assertIn("Retry-After", exceeded.headers)
        self.assertNotIn("person@example.com", exceeded.text)
        self.assertNotIn("a-correct-horse-battery", exceeded.text)

    def test_registration_and_login_limits_are_independent(self) -> None:
        register_limit = int(
            settings.auth_register_rate_limit.split("/", maxsplit=1)[0]
        )
        for account_number in range(register_limit):
            response = self.register(email=f"person{account_number}@example.com")
            self.assertEqual(response.status_code, 201)

        # Exhausting registration's counter does not block a valid login.
        login = self.client.post(
            "/api/v1/auth/login",
            json={
                "email": "person0@example.com",
                "password": "a-correct-horse-battery",
            },
        )
        self.assertEqual(login.status_code, 200)

    def test_production_requires_shared_rate_limit_storage(self) -> None:
        production = Settings(
            _env_file=None,
            environment="production",
            rate_limit_storage_uri=None,
        )
        with self.assertRaisesRegex(RuntimeError, "RATE_LIMIT_STORAGE_URI"):
            build_limiter(production)

        configured = Settings(
            _env_file=None,
            environment="production",
            rate_limit_storage_uri=SecretStr("redis://localhost:6379/0"),
        )
        shared_limiter = build_limiter(configured)
        self.assertEqual(type(shared_limiter._storage).__name__, "RedisStorage")

    def test_shared_storage_failure_returns_generic_503(self) -> None:
        attempted_password = "synthetic-password-not-for-logs"
        with patch.object(
            limiter._limiter,
            "hit",
            side_effect=StorageError("synthetic Redis connection details"),
        ):
            response = self.client.post(
                "/api/v1/auth/login",
                json={"email": "person@example.com", "password": attempted_password},
            )

        self.assertEqual(response.status_code, 503)
        self.assertEqual(
            response.json(),
            {"detail": "Authentication is temporarily unavailable."},
        )
        self.assertEqual(response.headers["Retry-After"], "1")
        self.assertNotIn(attempted_password, response.text)
        self.assertNotIn("synthetic Redis connection details", response.text)


if __name__ == "__main__":
    unittest.main()
