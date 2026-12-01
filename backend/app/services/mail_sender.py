import asyncio
import smtplib
from dataclasses import dataclass
from email.message import EmailMessage
from typing import Optional, Protocol


@dataclass(frozen=True)
class MailMessage:
    to_addr: str
    from_addr: str
    reply_to: str
    subject: str
    body: str


class MailSender(Protocol):
    async def send(self, message: MailMessage) -> None:
        ...


class SmtpMailSender:
    def __init__(
        self,
        *,
        host: str,
        port: int,
        username: Optional[str] = None,
        password: Optional[str] = None,
        timeout: float = 10.0,
    ) -> None:
        self.host = host
        self.port = port
        self.username = username
        self.password = password
        self.timeout = timeout

    def _send_sync(self, message: MailMessage) -> None:
        email_msg = EmailMessage()
        email_msg["To"] = message.to_addr
        email_msg["From"] = message.from_addr
        email_msg["Reply-To"] = message.reply_to
        email_msg["Subject"] = message.subject
        email_msg.set_content(message.body)

        with smtplib.SMTP(self.host, self.port, timeout=self.timeout) as server:
            server.starttls()
            if self.username:
                server.login(self.username, self.password or "")
            server.send_message(email_msg)

    async def send(self, message: MailMessage) -> None:
        await asyncio.to_thread(self._send_sync, message)
