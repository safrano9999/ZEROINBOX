from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Destination:
    key: str
    mailbox: str
    description: str = ""


@dataclass(frozen=True)
class MailSummary:
    uid: str
    subject: str
    sender: str
    date: str
    body: str
    received_at: str = ""
    # Keep the complete message available for deterministic reports.  The
    # classifier still receives only a bounded body snippet (see classifier.py).
    headers: tuple[tuple[str, str], ...] = ()
    raw_message: bytes = b""


@dataclass(frozen=True)
class Decision:
    destination: str
    confidence: float
    summary: str
    reason: str


@dataclass(frozen=True)
class SortResult:
    uid: str
    subject: str
    sender: str
    date: str
    destination: str
    mailbox: str
    confidence: float
    summary: str
    reason: str
    action: str
    source_account: str = ""
    source_mailbox: str = ""
    source_address: str = ""
    received_at: str = ""
    headers: tuple[tuple[str, str], ...] = ()
    body: str = ""
    raw_message: bytes = b""
    message_sha256: str = ""
