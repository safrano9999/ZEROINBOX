"""Deterministic routing rules applied before any classifier model."""

from __future__ import annotations

from email.utils import parseaddr
from typing import Any

from .models import Decision, MailSummary


def _sender_address(value: str) -> str:
    """Return a normalized address from a display-name or bare-address sender."""
    _display_name, address = parseaddr(value or "")
    return address.strip().casefold()


def _sender_domain(value: str) -> str:
    address = _sender_address(value)
    return address.rsplit("@", 1)[1] if "@" in address else ""


def _text(value: Any) -> str:
    return str(value or "").strip().casefold()


def _rule_matches(rule: dict[str, Any], mail: MailSummary) -> bool:
    match = _text(rule.get("match"))
    value = _text(rule.get("value"))
    if not match or not value:
        return False
    if match == "sender_domain":
        domain = _sender_domain(mail.sender)
        wanted = value.lstrip("@").lstrip(".")
        return bool(domain) and (domain == wanted or domain.endswith(f".{wanted}"))
    if match == "sender_ends_with":
        return _sender_address(mail.sender).endswith(value)
    if match == "subject_contains":
        return value in mail.subject.casefold()
    return False


def classify_deterministic(
    config: dict[str, Any],
    account: dict[str, Any],
    mail: MailSummary,
) -> Decision | None:
    """Return the first matching deterministic decision, if any."""
    rules = config.get("deterministicRules")
    if not isinstance(rules, list):
        return None
    destinations = {
        str(item.get("key") or "").strip().casefold()
        for item in account.get("destinations", [])
        if isinstance(item, dict)
    }
    for rule in rules:
        if not isinstance(rule, dict) or not _rule_matches(rule, mail):
            continue
        destination = _text(rule.get("destination"))
        if destination not in destinations:
            raise ValueError(
                f"Deterministic rule selects unknown destination '{destination}'."
            )
        try:
            confidence = max(0.0, min(1.0, float(rule.get("confidence", 1.0))))
        except (TypeError, ValueError):
            confidence = 1.0
        reason = str(rule.get("reason") or "Matched deterministic routing rule.").strip()
        return Decision(
            destination=destination,
            confidence=confidence,
            summary=f"Deterministic rule selected {destination}.",
            reason=reason[:1000],
        )
    return None
