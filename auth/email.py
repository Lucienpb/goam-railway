import json
import os
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


class EmailDeliveryError(RuntimeError):
    pass


def email_notifications_enabled():
    return os.environ.get("EMAIL_NOTIFICATIONS_ENABLED", "").strip().lower() in {
        "1",
        "true",
        "yes",
    }


def send_email(recipients, subject, text):
    api_key = os.environ.get("RESEND_API_KEY")
    sender = os.environ.get("EMAIL_FROM")
    if not api_key or not sender:
        raise EmailDeliveryError(
            "Set RESEND_API_KEY and EMAIL_FROM to enable email notifications."
        )

    payload = json.dumps({
        "from": sender,
        "to": recipients if isinstance(recipients, list) else [recipients],
        "subject": subject,
        "text": text,
    }).encode("utf-8")
    request = Request(
        "https://api.resend.com/emails",
        data=payload,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with urlopen(request, timeout=10) as response:
            if response.status >= 300:
                raise EmailDeliveryError(
                    f"Resend returned HTTP {response.status}."
                )
    except HTTPError as exc:
        raise EmailDeliveryError(
            f"Resend rejected the email (HTTP {exc.code})."
        ) from exc
    except (TimeoutError, URLError, OSError) as exc:
        raise EmailDeliveryError("Could not connect to Resend.") from exc
