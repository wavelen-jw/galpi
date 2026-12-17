"""Signup address validation and optional first-login email delivery."""
import os
import re
import smtplib
import ssl
from email.message import EmailMessage
from pathlib import Path

MAIL_AGE = 30 * 60
_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
_LOCAL = re.compile(r"[a-z0-9!#$%&'*+/=?^_`{|}~-]+(?:\.[a-z0-9!#$%&'*+/=?^_`{|}~-]+)*")


class AccountError(Exception):
    def __init__(self, status, code):
        super().__init__(code)
        self.status = status
        self.code = code


def address(value):
    if not isinstance(value, str) or not value.isascii():
        raise AccountError(400, "email")
    email = value.strip(" ").lower()
    local, _, domain = email.partition("@")
    if (len(email) > 254 or len(local) > 64 or not _LOCAL.fullmatch(local) or "." not in domain
            or not all(_LABEL.fullmatch(label) for label in domain.split("."))):
        raise AccountError(400, "email")
    return email


class MailDelivery:
    """Explicit opt-in only. Send a short-lived first-login password over authenticated TLS."""
    def __init__(self, host, port, sender, user, password_file):
        if not host or not sender or not (1 <= port <= 65535) or bool(user) != bool(password_file):
            raise ValueError("invalid_galpi_mail_configuration")
        try:
            self.sender = address(sender)
        except AccountError:
            raise ValueError("invalid_galpi_mail_configuration") from None
        self.host, self.port = host, port
        self.user, self.password_file = user, password_file

    @classmethod
    def configured(cls):
        mode = os.getenv("GALPI_ACCOUNT_DELIVERY", "screen")
        if mode == "screen":
            return None
        if mode != "smtp":
            raise ValueError("invalid_galpi_account_delivery")
        return cls(os.getenv("GALPI_SMTP_HOST"), int(os.getenv("GALPI_SMTP_PORT", "465")),
                   os.getenv("GALPI_SMTP_FROM"), os.getenv("GALPI_SMTP_USER"),
                   os.getenv("GALPI_SMTP_PASSWORD_FILE"))

    def __call__(self, email, password):
        message = EmailMessage()
        message["From"], message["To"] = self.sender, email
        message["Subject"] = "갈피 첫 로그인 안내"
        message.set_content(f"갈피 임시 비밀번호는 {password} 입니다.\n\n"
                            f"{MAIL_AGE // 60}분 안에 갈피에서 로그인해 주세요. "
                            "첫 로그인 화면에 새 비밀번호가 한 번 표시됩니다.\n"
                            "직접 가입하지 않으셨다면 이 메일을 무시해 주세요.")
        with smtplib.SMTP_SSL(self.host, self.port, context=ssl.create_default_context(), timeout=12) as smtp:
            if self.user:
                smtp.login(self.user, Path(self.password_file).read_text().rstrip("\r\n"))
            smtp.send_message(message, from_addr=self.sender, to_addrs=[email])
