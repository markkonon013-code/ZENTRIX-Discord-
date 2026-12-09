import base64
import hashlib
import hmac
import unittest
from urllib.parse import urlencode

from vk_bot.mini_app_auth import (
    create_session_token,
    verify_launch_params,
    verify_session_token,
)


class MiniAppAuthTests(unittest.TestCase):
    SECRET = "test-vk-app-secret"

    def signed_params(self, now=1_800_000_000):
        params = {
            "vk_app_id": "54953236",
            "vk_user_id": "123456",
            "vk_ts": str(now),
            "vk_platform": "mobile_android",
        }
        query = urlencode(sorted(params.items()))
        digest = hmac.new(self.SECRET.encode(), query.encode(), hashlib.sha256).digest()
        params["sign"] = base64.urlsafe_b64encode(digest).decode().rstrip("=")
        return params

    def test_valid_launch_params_return_trusted_user_id(self):
        params = self.signed_params()
        self.assertEqual(
            verify_launch_params(params, app_id="54953236", app_secret=self.SECRET, now=1_800_000_000),
            123456,
        )

    def test_tampered_launch_params_are_rejected(self):
        params = self.signed_params()
        params["vk_user_id"] = "999999"
        with self.assertRaises(ValueError):
            verify_launch_params(params, app_id="54953236", app_secret=self.SECRET, now=1_800_000_000)

    def test_wrong_app_id_is_rejected(self):
        with self.assertRaises(ValueError):
            verify_launch_params(
                self.signed_params(), app_id="1", app_secret=self.SECRET, now=1_800_000_000
            )

    def test_expired_launch_params_are_rejected(self):
        with self.assertRaises(ValueError):
            verify_launch_params(
                self.signed_params(now=1_700_000_000),
                app_id="54953236",
                app_secret=self.SECRET,
                now=1_800_000_000,
            )

    def test_session_token_round_trip_and_expiration(self):
        token = create_session_token(123456, self.SECRET, now=1_800_000_000)
        self.assertEqual(verify_session_token(token, self.SECRET, now=1_800_000_100), 123456)
        with self.assertRaises(ValueError):
            verify_session_token(token, self.SECRET, now=1_800_001_000)

    def test_tampered_session_token_is_rejected(self):
        token = create_session_token(123456, self.SECRET, now=1_800_000_000)
        altered = token[:-1] + ("A" if token[-1] != "A" else "B")
        with self.assertRaises(ValueError):
            verify_session_token(altered, self.SECRET, now=1_800_000_001)


if __name__ == "__main__":
    unittest.main()
