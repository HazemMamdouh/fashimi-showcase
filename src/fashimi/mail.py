"""Outgoing mail. Locally it lands in the email_outbox table, where the web app shows it."""

import logging
import smtplib
from email.message import EmailMessage

from .config import get_settings
from .db import transaction

log = logging.getLogger(__name__)


def send(to: str, subject: str, body: str, link: str | None = None) -> None:
    """Call this after the transaction that created the link has committed."""
    settings = get_settings()
    if settings.mail_backend == "outbox":
        with transaction() as conn:
            conn.execute(
                "INSERT INTO email_outbox (to_email, subject, body, link) VALUES (%s, %s, %s, %s)",
                (to, subject, body, link),
            )
        return
    message = EmailMessage()
    message["Subject"], message["From"], message["To"] = subject, settings.mail_from, to
    message.set_content(f"{body}\n\n{link}\n" if link else body)
    try:
        with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=15) as server:
            server.starttls()
            server.login(settings.smtp_user, settings.smtp_password.get_secret_value())
            server.send_message(message)
    except (OSError, smtplib.SMTPException):
        # The account action already committed, and every link can be requested again.
        log.exception("could not send %r", subject)
