"""Decision endpoint discovery and classification.

The Decision API is deliberately kept separate from the OpenAI-v1 client.  A
Decision endpoint receives a bounded text input and explicit choices, then
returns a selected choice and optional probabilities.  Endpoint groups use the
same ``new``/``skip`` convention as the existing OpenAI-v1 groups:

``ZEROINBOX_DECISION_URL[_N]``
``ZEROINBOX_DECISION_KEY[_N]``
``ZEROINBOX_DECISION_MODEL[_N]``

No provider key is ever included in a result or log message.
"""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from .models import Decision, MailSummary


@dataclass(frozen=True)
class DecisionProvider:
    index: int
    suffix: str
    provider: str
    url: str
    api_key: str
    model: str
    timeout: float

    @property
    def label(self) -> str:
        return "Decision" if self.index == 1 else f"Decision #{self.index}"


def _clean(value: str | None) -> str:
    return (value or "").strip().strip('"').strip("'")


def _float(value: Any, default: float = 0.0) -> float:
    try:
        return max(0.0, min(1.0, float(value)))
    except (TypeError, ValueError):
        return default


def _normalise_url(raw_url: str, raw_port: str = "") -> str:
    url = _clean(raw_url).rstrip("/")
    if not url:
        return ""
    if "://" not in url:
        url = f"http://{url}"
    parsed = urlsplit(url)
    try:
        has_port = parsed.port is not None
    except ValueError:
        has_port = False
    netloc = parsed.netloc
    port = _clean(raw_port)
    if port and not has_port:
        netloc = f"{netloc}:{port}"
    path = parsed.path.rstrip("/")
    if not path:
        path = "/v1/decisions"
    elif path.endswith("/v1"):
        path = f"{path}/decisions"
    elif not path.endswith("/decisions"):
        path = f"{path}/decisions"
    return urlunsplit((parsed.scheme, netloc, path, "", ""))


def _suffixes(values: dict[str, str]) -> list[tuple[int, str]]:
    indexes = {1}
    pattern = re.compile(r"^ZEROINBOX_DECISION_(?:URL|PORT|KEY|API_KEY|MODEL|PROVIDER|TIMEOUT)_(\d+)$")
    for key in values:
        match = pattern.match(key)
        if match:
            indexes.add(int(match.group(1)))
    return [(index, "" if index == 1 else f"_{index}") for index in sorted(indexes)]


def _value(source: dict[str, str], field: str, index: int) -> str:
    if index == 1:
        names = [f"ZEROINBOX_DECISION_{field}"]
    else:
        names = [f"ZEROINBOX_DECISION_{field}_{index}", f"ZEROINBOX_DECISION_{field}_{index:02d}"]
    if field == "KEY":
        names.extend(
            name.replace("_KEY", "_API_KEY")
            for name in list(names)
            if "_KEY" in name
        )
    for name in names:
        if source.get(name):
            return source[name]
    return ""


def decision_providers(values: dict[str, str] | None = None) -> list[DecisionProvider]:
    source = dict(os.environ) if values is None else values
    providers: list[DecisionProvider] = []
    global_model = _clean(source.get("ZEROINBOX_DECISION_MODEL")) or "jev"
    for index, suffix in _suffixes(source):
        raw_url = _value(source, "URL", index)
        url = _normalise_url(raw_url, _value(source, "PORT", index))
        if not url:
            continue
        raw_timeout = _value(source, "TIMEOUT", index)
        try:
            timeout = max(1.0, float(raw_timeout)) if raw_timeout else 120.0
        except ValueError:
            timeout = 120.0
        providers.append(
            DecisionProvider(
                index=index,
                suffix=suffix,
                provider=_clean(_value(source, "PROVIDER", index)),
                url=url,
                api_key=_clean(_value(source, "KEY", index)),
                model=_clean(_value(source, "MODEL", index)) or global_model,
                timeout=timeout,
            )
        )
    return providers


def decision_first_provider(values: dict[str, str] | None = None) -> DecisionProvider | None:
    providers = decision_providers(values)
    return providers[0] if providers else None


def decision_provider_for_model(
    model: str,
    values: dict[str, str] | None = None,
) -> DecisionProvider | None:
    providers = decision_providers(values)
    if not providers:
        return None
    wanted = _clean(model)
    for provider in providers:
        if provider.model == wanted:
            return provider
    return providers[0]


def decision_model(config: dict[str, Any]) -> str:
    return _clean(os.environ.get("ZEROINBOX_DECISION_MODEL")) or _clean(
        str(config.get("decisionModel") or "jev")
    )


def _input_text(config: dict[str, Any], account: dict[str, Any], mail: MailSummary) -> str:
    rules = config.get("rules")
    rule_text = "\n".join(f"- {item}" for item in rules if isinstance(item, str)) if isinstance(rules, list) else ""
    destinations = account.get("destinations") if isinstance(account.get("destinations"), list) else []
    destination_text = "\n".join(
        f"- {entry.get('key')}: {entry.get('description', '')} -> {entry.get('mailbox', '')}"
        for entry in destinations
        if isinstance(entry, dict)
    )
    return (
        "ZEROINBOX conservative email classification.\n"
        f"Rules:\n{rule_text}\n"
        f"Destinations:\n{destination_text}\n"
        f"From: {mail.sender}\nDate: {mail.date}\nSubject: {mail.subject}\n\n"
        f"Body:\n{mail.body[:4000]}"
    )


def _read_error(exc: urllib.error.HTTPError) -> str:
    try:
        body = exc.read(512).decode("utf-8", errors="replace").strip()
    except Exception:
        body = ""
    return f"Decision endpoint returned HTTP {exc.code}{': ' + body if body else ''}."


def request_decision(
    provider: DecisionProvider,
    input_text: str,
    choices: list[dict[str, str]],
) -> dict[str, Any]:
    payload = {
        "model": provider.model,
        "input": input_text,
        "questions": [
            {
                "type": "choice",
                "name": "destination",
                "instructions": "Choose exactly one destination value.",
                "choices": choices,
            }
        ],
    }
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if provider.api_key:
        headers["Authorization"] = f"Bearer {provider.api_key}"
    request = urllib.request.Request(
        provider.url,
        data=json.dumps(payload, ensure_ascii=False, sort_keys=True).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=provider.timeout) as response:
            raw = response.read()
    except urllib.error.HTTPError as exc:
        raise RuntimeError(_read_error(exc)) from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Decision endpoint connection failed: {exc.reason}") from exc
    try:
        decoded = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("Decision endpoint returned invalid JSON.") from exc
    if not isinstance(decoded, dict):
        raise ValueError("Decision endpoint returned a non-object response.")
    return decoded


def _answer(payload: dict[str, Any]) -> dict[str, Any]:
    answers = payload.get("answers")
    if isinstance(answers, list):
        for item in answers:
            if isinstance(item, dict):
                return item
    for key in ("answer", "result"):
        item = payload.get(key)
        if isinstance(item, dict):
            return item
    return payload


def _choice_and_confidence(payload: dict[str, Any]) -> tuple[str, float]:
    answer = _answer(payload)
    choice = answer.get("choice") or answer.get("value") or answer.get("destination") or ""
    probabilities = answer.get("probabilities")
    probability_map: dict[str, float] = {}
    if isinstance(probabilities, list):
        for item in probabilities:
            if isinstance(item, dict):
                value = str(item.get("value") or item.get("choice") or "").strip()
                if value:
                    probability_map[value.lower()] = _float(item.get("probability"))
    confidence = answer.get("confidence")
    if confidence is None and choice:
        confidence = probability_map.get(str(choice).lower(), 0.0)
    if confidence is None and probability_map:
        confidence = max(probability_map.values())
    return str(choice).strip(), _float(confidence)


def classify_decision(config: dict[str, Any], account: dict[str, Any], mail: MailSummary) -> Decision:
    model = decision_model(config)
    provider = decision_provider_for_model(model)
    if provider is None:
        raise RuntimeError(
            "Decision endpoint is missing. Set ZEROINBOX_DECISION_URL and "
            "ZEROINBOX_DECISION_KEY (or a numbered repeat group)."
        )
    destinations = [
        {
            "value": str(item.get("key") or "").strip(),
            "description": str(item.get("description") or item.get("mailbox") or "").strip(),
        }
        for item in account.get("destinations", [])
        if isinstance(item, dict) and str(item.get("key") or "").strip()
    ]
    response = request_decision(provider, _input_text(config, account, mail), destinations)
    choice, confidence = _choice_and_confidence(response)
    allowed = {item["value"] for item in destinations}
    destination = choice.lower() if choice.lower() in {item.lower() for item in allowed} else "uncertain"
    if destination not in allowed:
        destination = "uncertain" if "uncertain" in allowed else next(iter(allowed), "uncertain")
    summary = f"Decision selected {destination}."
    reason = f"Decision model {provider.model} returned {destination} with confidence {confidence:.2f}."
    return Decision(destination, confidence, summary, reason)
