import json
import os
import unittest
from urllib.error import HTTPError
from unittest.mock import MagicMock, patch

from auth.email import EmailDeliveryError, send_email


class ResendEmailTests(unittest.TestCase):
    def test_sends_plain_text_email_using_resend_api(self):
        response = MagicMock()
        response.status = 200
        response.__enter__.return_value = response
        with patch.dict(
            os.environ,
            {
                "RESEND_API_KEY": "re_test_key",
                "EMAIL_FROM": "GOAM <noreply@example.com>",
            },
        ), patch("auth.email.urlopen", return_value=response) as urlopen:
            send_email(["member@example.com", "admin@example.com"], "Subject", "Body")

        request = urlopen.call_args.args[0]
        self.assertEqual(request.full_url, "https://api.resend.com/emails")
        self.assertEqual(request.get_header("Authorization"), "Bearer re_test_key")
        self.assertEqual(
            json.loads(request.data),
            {
                "from": "GOAM <noreply@example.com>",
                "to": ["member@example.com", "admin@example.com"],
                "subject": "Subject",
                "text": "Body",
            },
        )

    def test_requires_resend_configuration(self):
        with patch.dict(os.environ, {}, clear=True), self.assertRaisesRegex(
            EmailDeliveryError, "RESEND_API_KEY and EMAIL_FROM"
        ):
            send_email("member@example.com", "Subject", "Body")

    def test_surfaces_resend_rejection(self):
        rejection = HTTPError(
            "https://api.resend.com/emails", 422, "Unprocessable Entity", {}, None
        )
        with patch.dict(
            os.environ,
            {
                "RESEND_API_KEY": "re_test_key",
                "EMAIL_FROM": "GOAM <noreply@example.com>",
            },
        ), patch("auth.email.urlopen", side_effect=rejection):
            with self.assertRaisesRegex(EmailDeliveryError, "HTTP 422"):
                send_email("member@example.com", "Subject", "Body")
