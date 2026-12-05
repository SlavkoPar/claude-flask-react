"""Sends the account emails (verify your address, reset your password).

Configured through environment variables; MAIL_FROM is needed in both cases:

  * RESEND_API_KEY              -> sent through the Resend HTTP API.
  * SMTP_HOST (+ SMTP_PORT, SMTP_USER, SMTP_PASSWORD) -> sent through SMTP.
    Port 465 uses SSL, any other port STARTTLS.

With neither set, is_configured() is False and the app skips email
verification and refuses password resets.
"""
import logging
import os
import smtplib
from email.message import EmailMessage

import requests

logger = logging.getLogger(__name__)

SEND_TIMEOUT = 15  # seconds


class MailError(Exception):
    pass


def is_configured():
    return bool(os.environ.get("MAIL_FROM")) and bool(
        os.environ.get("RESEND_API_KEY") or os.environ.get("SMTP_HOST")
    )


def send(to, subject, body):
    """Send a plain-text email. Raises MailError if it could not be sent."""
    sender = os.environ.get("MAIL_FROM")
    try:
        if os.environ.get("RESEND_API_KEY"):
            _send_resend(sender, to, subject, body)
        else:
            _send_smtp(sender, to, subject, body)
    except MailError:
        raise
    except Exception as e:
        raise MailError(f"{type(e).__name__}: {e}") from e


def _send_resend(sender, to, subject, body):
    r = requests.post(
        "https://api.resend.com/emails",
        headers={"Authorization": f"Bearer {os.environ['RESEND_API_KEY']}"},
        json={"from": sender, "to": [to], "subject": subject, "text": body},
        timeout=SEND_TIMEOUT,
    )
    if r.status_code >= 400:
        raise MailError(f"Resend answered {r.status_code}: {r.text[:300]}")


def _send_smtp(sender, to, subject, body):
    message = EmailMessage()
    message["From"] = sender
    message["To"] = to
    message["Subject"] = subject
    message.set_content(body)
    host = os.environ["SMTP_HOST"]
    port = int(os.environ.get("SMTP_PORT", "587"))
    user = os.environ.get("SMTP_USER")
    if port == 465:
        smtp = smtplib.SMTP_SSL(host, port, timeout=SEND_TIMEOUT)
    else:
        smtp = smtplib.SMTP(host, port, timeout=SEND_TIMEOUT)
    with smtp:
        if port != 465:
            smtp.starttls()
        if user:
            smtp.login(user, os.environ.get("SMTP_PASSWORD", ""))
        smtp.send_message(message)


# ── Texts ─────────────────────────────────────────────────────────────────────
# {link} is the page of the React app that completes the action.

TEXTS = {
    "verify": {
        "en": ("Knowledge: confirm your email address",
               "Hello {name},\n\nOpen this link to confirm your email address and finish "
               "creating your account:\n\n{link}\n\nThe link is valid for 24 hours. If you "
               "did not create an account, ignore this message.\n"),
        "sr": ("Knowledge: potvrdite svoju email adresu",
               "Zdravo {name},\n\nOtvorite ovaj link da biste potvrdili email adresu i "
               "završili pravljenje naloga:\n\n{link}\n\nLink važi 24 sata. Ako niste "
               "pravili nalog, zanemarite ovu poruku.\n"),
        "es": ("Knowledge: confirme su dirección de correo",
               "Hola {name}:\n\nAbra este enlace para confirmar su dirección de correo y "
               "terminar de crear su cuenta:\n\n{link}\n\nEl enlace es válido durante 24 "
               "horas. Si no ha creado una cuenta, ignore este mensaje.\n"),
    },
    "reset": {
        "en": ("Knowledge: reset your password",
               "Hello {name},\n\nOpen this link to choose a new password:\n\n{link}\n\n"
               "The link is valid for 1 hour and works once. If you did not ask for it, "
               "ignore this message; your password stays unchanged.\n"),
        "sr": ("Knowledge: promena lozinke",
               "Zdravo {name},\n\nOtvorite ovaj link da biste izabrali novu lozinku:\n\n"
               "{link}\n\nLink važi 1 sat i može se iskoristiti jednom. Ako ga niste "
               "tražili, zanemarite ovu poruku; lozinka ostaje ista.\n"),
        "es": ("Knowledge: restablezca su contraseña",
               "Hola {name}:\n\nAbra este enlace para elegir una contraseña nueva:\n\n"
               "{link}\n\nEl enlace es válido durante 1 hora y funciona una sola vez. Si "
               "no lo ha solicitado, ignore este mensaje; su contraseña no cambia.\n"),
    },
}


def send_template(kind, lang, to, name, link):
    subject, body = TEXTS[kind].get(lang) or TEXTS[kind]["sr"]
    send(to, subject, body.format(name=name, link=link))
