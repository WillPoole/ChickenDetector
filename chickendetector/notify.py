"""Alert delivery: Twilio SMS and SMTP email."""

from __future__ import annotations

import logging
import smtplib
import ssl
from email.message import EmailMessage
from pathlib import Path
from typing import Optional, Protocol

from .config import env
from .rules import Alert

log = logging.getLogger(__name__)

SMS_LIMIT = 300


class Channel(Protocol):
    name: str

    def send(self, alert: Alert, link: str = "") -> bool: ...


def sms_text(alert: Alert, link: str = "") -> str:
    prefix = "URGENT " if alert.severity == "urgent" else ""
    text = f"{prefix}Coop {alert.timestamp:%H:%M}: {alert.title}. {alert.body}"
    suffix = f" {link}" if link else ""
    room = SMS_LIMIT - len(suffix)
    if len(text) > room:
        text = text[: room - 1].rstrip() + "…"
    return text + suffix


class TwilioSMS:
    name = "sms"

    def __init__(self, sid: str, token: str, from_number: str, to_numbers: list[str], client=None):
        self.from_number = from_number
        self.to_numbers = to_numbers
        if client is None:
            from twilio.rest import Client

            client = Client(sid, token)
        self.client = client

    @classmethod
    def from_env(cls) -> Optional["TwilioSMS"]:
        sid, token = env("TWILIO_ACCOUNT_SID"), env("TWILIO_AUTH_TOKEN")
        frm, to = env("TWILIO_FROM_NUMBER"), env("ALERT_SMS_TO")
        if not (sid and token and frm and to):
            return None
        return cls(sid, token, frm, [n.strip() for n in to.split(",") if n.strip()])

    def send(self, alert: Alert, link: str = "") -> bool:
        body = sms_text(alert, link)
        ok = True
        for to in self.to_numbers:
            try:
                self.client.messages.create(body=body, from_=self.from_number, to=to)
            except Exception as e:  # Twilio raises TwilioRestException and network errors
                log.error("SMS to %s failed: %s", to, e)
                ok = False
        return ok


class EmailSMTP:
    name = "email"

    def __init__(self, host: str, port: int, user: str, password: str, sender: str,
                 recipients: list[str], smtp_factory=smtplib.SMTP):
        self.host, self.port = host, port
        self.user, self.password = user, password
        self.sender, self.recipients = sender, recipients
        self.smtp_factory = smtp_factory

    @classmethod
    def from_env(cls) -> Optional["EmailSMTP"]:
        host, to = env("SMTP_HOST"), env("ALERT_EMAIL_TO")
        if not (host and to):
            return None
        user = env("SMTP_USER")
        return cls(
            host=host,
            port=int(env("SMTP_PORT", "587")),
            user=user,
            password=env("SMTP_PASSWORD"),
            sender=env("ALERT_EMAIL_FROM") or user,
            recipients=[a.strip() for a in to.split(",") if a.strip()],
        )

    def build(self, subject: str, text: str, attachment: Optional[str] = None) -> EmailMessage:
        msg = EmailMessage()
        msg["Subject"] = subject
        msg["From"] = self.sender
        msg["To"] = ", ".join(self.recipients)
        msg.set_content(text)
        if attachment and Path(attachment).exists():
            msg.add_attachment(Path(attachment).read_bytes(), maintype="image",
                               subtype="jpeg", filename=Path(attachment).name)
        return msg

    def deliver(self, msg: EmailMessage) -> bool:
        try:
            with self.smtp_factory(self.host, self.port, timeout=30) as smtp:
                if self.port != 25:
                    smtp.starttls(context=ssl.create_default_context())
                if self.user:
                    smtp.login(self.user, self.password)
                smtp.send_message(msg)
            return True
        except (smtplib.SMTPException, OSError) as e:
            log.error("Email failed: %s", e)
            return False

    def send(self, alert: Alert, link: str = "") -> bool:
        subject = f"[Coop {alert.severity.upper()}] {alert.title}"
        text = (
            f"{alert.title}\n"
            f"Time: {alert.timestamp:%Y-%m-%d %H:%M}\n"
            f"Severity: {alert.severity}\n\n"
            f"{alert.body}\n\n"
            + (f"Dashboard: {link}\n\n" if link else "")
            + "These are AI observations from camera images, not a veterinary diagnosis. "
            "For urgent health concerns, check the bird by hand and contact a vet.\n"
        )
        return self.deliver(self.build(subject, text, alert.frame_path))

    def send_text(self, subject: str, text: str) -> bool:
        return self.deliver(self.build(subject, text))


class Notifier:
    def __init__(self, sms: Optional[TwilioSMS], email: Optional[EmailSMTP], link: str = ""):
        self.sms, self.email, self.link = sms, email, link

    @classmethod
    def from_env(cls, link: str = "") -> "Notifier":
        n = cls(TwilioSMS.from_env(), EmailSMTP.from_env(), link)
        if not n.sms:
            log.warning("SMS not configured (set TWILIO_* and ALERT_SMS_TO in .env)")
        if not n.email:
            log.warning("Email not configured (set SMTP_* and ALERT_EMAIL_TO in .env)")
        return n

    def dispatch(self, alert: Alert, want_sms: bool, want_email: bool) -> tuple[bool, bool]:
        sent_sms = bool(want_sms and self.sms and self.sms.send(alert, self.link))
        sent_email = bool(want_email and self.email and self.email.send(alert, self.link))
        log.info("ALERT [%s] %s (sms=%s email=%s)", alert.severity, alert.title, sent_sms, sent_email)
        return sent_sms, sent_email
