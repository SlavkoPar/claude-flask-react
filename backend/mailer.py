"""Sends the account emails (verify your address, reset your password) by SMTP.

Configured through environment variables:

  * SMTP_HOST, SMTP_PORT (default 587), SMTP_USER, SMTP_PASSWORD.
    Port 465 uses SSL, any other port STARTTLS.
  * SMTP_FROM: the sender address (MAIL_FROM is accepted as another name).

Without SMTP_HOST and a sender address, is_configured() is False and the app
skips email verification and refuses password resets.

Render's free plan blocks outgoing SMTP (ports 25, 465, 587); sending from
Render needs a paid instance.
"""
import logging
import os
import smtplib
import ssl
from email.message import EmailMessage

logger = logging.getLogger(__name__)

SEND_TIMEOUT = 15  # seconds


class MailError(Exception):
    pass


def _sender():
    return os.environ.get("SMTP_FROM") or os.environ.get("MAIL_FROM")


def _tls_context():
    # Certificates are checked on Render. On a development PC whose HTTPS is
    # intercepted (see app.py) the check would fail, so it is skipped there.
    if os.environ.get("RENDER"):
        return ssl.create_default_context()
    return ssl._create_unverified_context()


def is_configured():
    return bool(_sender()) and bool(os.environ.get("SMTP_HOST"))


def send(to, subject, body):
    """Send a plain-text email. Raises MailError if it could not be sent."""
    try:
        _send_smtp(_sender(), to, subject, body)
    except Exception as e:
        raise MailError(f"{type(e).__name__}: {e}") from e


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
        smtp = smtplib.SMTP_SSL(host, port, timeout=SEND_TIMEOUT, context=_tls_context())
    else:
        smtp = smtplib.SMTP(host, port, timeout=SEND_TIMEOUT)
    with smtp:
        if port != 465:
            smtp.starttls(context=_tls_context())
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
    # Sent to the members a new workspace lists, who have no account yet.
    "invite": {
        "en": ("Knowledge: you were added to a workspace",
               "Hello {name},\n\n{owner} added you to the workspace \"{workspace}\" in "
               "Knowledge. To join, create an account with this email address:\n\n{link}\n\n"
               "If you do not know {owner}, ignore this message.\n"),
        "sr": ("Knowledge: dodati ste u radni prostor",
               "Zdravo {name},\n\n{owner} vas je dodao/la u radni prostor \"{workspace}\" u "
               "aplikaciji Knowledge. Da biste se pridružili, napravite nalog sa ovom email "
               "adresom:\n\n{link}\n\nAko ne poznajete osobu {owner}, zanemarite ovu poruku.\n"),
        "es": ("Knowledge: le han añadido a un espacio de trabajo",
               "Hola {name}:\n\n{owner} le ha añadido al espacio de trabajo \"{workspace}\" en "
               "Knowledge. Para unirse, cree una cuenta con esta dirección de correo:\n\n{link}\n\n"
               "Si no conoce a {owner}, ignore este mensaje.\n"),
    },
}


def send_template(kind, lang, to, name, link, **more):
    """more: the other placeholders of the text (the invitation's owner and workspace)."""
    subject, body = TEXTS[kind].get(lang) or TEXTS[kind]["sr"]
    send(to, subject, body.format(name=name, link=link, **more))
