"""Unit tests for mobile password and bearer-token primitives."""
import os
import unittest
from unittest.mock import patch

from fastapi import HTTPException

from bot.mobile_auth import (
    _hash_password,
    _verify_password,
    create_access_token,
    verify_access_token,
)


class MobileAuthPrimitiveTests(unittest.TestCase):
    def setUp(self):
        self.secret_patch = patch.dict(
            os.environ,
            {"MOBILE_AUTH_SECRET": "test-secret-for-mobile-auth-unit-tests-32"},
        )
        self.secret_patch.start()
        self.addCleanup(self.secret_patch.stop)

    def test_password_hash_verifies_correct_password(self):
        encoded = _hash_password("correct horse battery")
        self.assertTrue(_verify_password("correct horse battery", encoded))
        self.assertFalse(_verify_password("wrong password", encoded))

    def test_malformed_password_hash_is_rejected(self):
        self.assertFalse(_verify_password("anything", "not-a-valid-hash"))

    def test_token_round_trip(self):
        user = {"id": 42, "role": "user"}
        token = create_access_token(user)
        payload = verify_access_token(token)
        self.assertEqual(payload["sub"], 42)
        self.assertEqual(payload["role"], "user")

    def test_tampered_token_is_rejected(self):
        token = create_access_token({"id": 42, "role": "user"})
        tampered = token[:-1] + ("A" if token[-1] != "A" else "B")
        with self.assertRaises(HTTPException) as error:
            verify_access_token(tampered)
        self.assertEqual(error.exception.status_code, 401)

    def test_missing_secret_fails_closed(self):
        with patch.dict(os.environ, {"MOBILE_AUTH_SECRET": ""}):
            with self.assertRaises(HTTPException) as error:
                create_access_token({"id": 42, "role": "user"})
        self.assertEqual(error.exception.status_code, 503)


if __name__ == "__main__":
    unittest.main()
