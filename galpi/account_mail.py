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
    otp = False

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
        if mode == "gmail":
            user = os.environ["GALPI_SMTP_USER"]
            path = Path(os.environ["GALPI_SMTP_PASSWORD_FILE"])
            if not path.is_file() or path.stat().st_mode & 0o077 or not path.read_text().strip():
                raise ValueError("private_gmail_password_file_required")
            service = cls("smtp.gmail.com", 465, user, user, path)
            service.otp = True
            return service
        from .closed_env import enabled
        if mode == "smtp-otp" and enabled():
            service = cls(os.getenv("GALPI_SMTP_HOST"), int(os.getenv("GALPI_SMTP_PORT", "465")),
                          os.getenv("GALPI_SMTP_FROM"), os.getenv("GALPI_SMTP_USER"),
                          os.getenv("GALPI_SMTP_PASSWORD_FILE"))
            if service.password_file:
                path = Path(service.password_file)
                if not path.is_file() or path.stat().st_mode & 0o077 or not path.read_text().strip():
                    raise ValueError("private_smtp_password_file_required")
            service.otp = True
            return service
        if mode != "smtp":
            raise ValueError("invalid_galpi_account_delivery")
        return cls(os.getenv("GALPI_SMTP_HOST"), int(os.getenv("GALPI_SMTP_PORT", "465")),
                   os.getenv("GALPI_SMTP_FROM"), os.getenv("GALPI_SMTP_USER"),
                   os.getenv("GALPI_SMTP_PASSWORD_FILE"))

    def __call__(self, email, password):
        message = EmailMessage()
        message["From"], message["To"] = self.sender, email
        message["Subject"] = "모두의 행정AI 첫 로그인 안내"
        message.set_content(f"모두의 행정AI 임시 비밀번호는 {password} 입니다.\n\n"
                            f"{MAIL_AGE // 60}분 안에 모두의 행정AI에서 로그인해 주세요. "
                            "첫 로그인 화면에 새 비밀번호가 한 번 표시됩니다.\n"
                            "직접 가입하지 않으셨다면 이 메일을 무시해 주세요.")
        self.send(message, email)

    def notify(self, email, code=None):
        message = EmailMessage()
        message["From"], message["To"] = self.sender, email
        message["Subject"] = "모두의 행정AI " + ("인증번호" if code else "가입 초대")
        message.set_content(
            f"인증번호 {code} (5분간 유효)\n본인이 요청하지 않았다면 무시하세요. 인증번호를 타인에게 알려주지 마세요."
            if code else f"모두의 행정AI에 초대되었습니다. 24시간 안에 {os.getenv('GALPI_ONEDIT_HOST_ORIGIN','https://chat.govpress.cloud')}/#login 에서 이 이메일로 인증하세요."
        )
        self.send(message, email)

    def send(self, message, email):
        with smtplib.SMTP_SSL(self.host, self.port, context=ssl.create_default_context(), timeout=12) as smtp:
            if self.user:
                smtp.login(self.user, Path(self.password_file).read_text().strip().replace(" ", "") if self.otp and self.host == "smtp.gmail.com" else Path(self.password_file).read_text().rstrip("\r\n"))
            smtp.send_message(message, from_addr=self.sender, to_addrs=[email])
