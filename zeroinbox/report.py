from __future__ import annotations

import ipaddress
import re
from collections import Counter
from email import policy
from email.parser import BytesParser
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

from .models import SortResult


def _received_label(value: str) -> str:
    raw = str(value or "").strip()
    if not raw:
        return "unknown"
    try:
        return parsedate_to_datetime(raw).strftime("%d.%m.%Y %H:%M")
    except (TypeError, ValueError):
        return raw


def report_dir(config: dict[str, Any]) -> Path:
    configured = str(config.get("_reportDir") or "").strip()
    return Path(configured).expanduser() if configured else Path(str(config["_baseDir"])) / "REPORTS"


class _ReadableHTML(HTMLParser):
    blocks = {"p", "div", "br", "tr", "li", "section", "blockquote", "h1", "h2", "h3"}
    hidden = {"head", "style", "script", "title", "svg", "template"}

    def __init__(self):
        super().__init__()
        self.parts: list[str] = []
        self.depth = 0

    def handle_starttag(self, tag, attrs):
        if tag in self.hidden:
            self.depth += 1
        elif not self.depth and any(
            re.search(r"(?:gmail_signature|moz-signature|mail-signature)", value or "", re.I)
            for name, value in attrs if name in {"class", "id", "data-smartmail"}
        ):
            self.parts.append("\n-- \n")
        elif not self.depth and tag in self.blocks:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in self.hidden:
            self.depth = max(0, self.depth - 1)
        elif not self.depth and tag in self.blocks:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.depth:
            self.parts.append(re.sub(r"\s+", " ", data))


def _body_text(text: str) -> str:
    if re.search(r"<(?:!doctype\s+html|html|body|div|table|p|br|span|a)(?:\s|/?>)", text, re.I):
        parser = _ReadableHTML()
        parser.feed(text)
        parser.close()
        text = "\n".join(line.strip() for line in "".join(parser.parts).splitlines() if line.strip())
    text = re.sub(r"-----BEGIN ([A-Z0-9 ]*(?:KEY(?: BLOCK)?|SIGNATURE|CERTIFICATE))-----.*?(?:-----END \1-----|\Z)", "", text, flags=re.S)
    text = re.sub(r"(?im)^(?:DKIM-Signature|DomainKey-Signature|ARC-Seal|ARC-Message-Signature|Hash):[^\n]*(?:\n[ \t]+[^\n]*)*", "", text)
    text = re.sub(r"(?i)\b(?:[0-9a-f]{128}|[0-9a-f]{96}|[0-9a-f]{64}|[0-9a-f]{40}|[0-9a-f]{32})\b", "", text)
    return re.sub(r"\n[ \t]*\n(?:[ \t]*\n)+", "\n\n", text.replace("\r\n", "\n").replace("\r", "\n")).strip()


def _attachment_names(message) -> list[str]:
    if message is None:
        return []
    names = []
    for part in message.iter_attachments():
        # A related container holds the HTML document and its inline resources.
        if part.get_content_type() == "multipart/related":
            continue
        name = part.get_filename()
        disposition = part.get_content_disposition()
        if part.get_content_maintype() == "image" and (
            disposition != "attachment" or part.get("Content-ID")
        ):
            continue
        if name or disposition == "attachment":
            names.append(name or part.get_content_type())
    return names


def _split_signature(text: str) -> tuple[str, str]:
    footer = re.search(
        r"(?im)^[ \t]*(?:[-=_ ]*FOOTER\s*:?[-=_ ]*|Impressum:?|Legal notice:?)"
        r"[ \t]*$(?=\n)", text
    )
    if footer:
        start = footer.end() if "footer" in footer[0].lower() else footer.start()
        return text[:footer.start()].rstrip(), text[start:].strip()
    # Only use a closing near the end. Earlier greetings can belong to quoted mail.
    matches = list(re.finditer(
        r"(?im)^[ \t]*(?:--[ \t]*|(?:mit freundlichen gr(?:ü|ue|u)ßen|"
        r"(?:beste|viele|liebe|freundliche|herzliche) gr(?:ü|ue|u)(?:ße|sse)|"
        r"(?:kind|best|warm) regards|regards|best wishes|sincerely|cheers|thanks)[,.!]?)"
        r"[ \t]*(?:\n|$)", text
    ))
    for match in reversed(matches):
        ending = text[match.start():].strip()
        if len(ending) <= 1500 and len(ending.splitlines()) <= 18:
            return text[:match.start()].rstrip(), re.sub(r"^--[ \t]*\n", "", ending)
    return text, ""


def _ip(text: str) -> str:
    for token in re.findall(r"[0-9A-Fa-f:.]+", re.sub("IPv6:", "", text, flags=re.I)):
        try:
            return str(ipaddress.ip_address(token.strip(".")))
        except ValueError:
            continue
    return ""


def _transport(headers):
    fields = {name.lower(): value for name, value in headers}
    hops = []
    for name, value in headers:
        if name.lower() == "received":
            match = re.search(r"\bfrom\s+(.+?)\s+by\s", " ".join(value.split()), re.I)
            if match:
                hops.append(match[1])
    origin = hops[-1].split()[0] if hops else ""
    origin_ip = _ip(fields.get("x-originating-ip", "")) or (_ip(hops[-1]) if hops else "")
    if origin_ip and origin_ip not in origin.strip("[]"):
        origin = f"{origin} ({origin_ip})" if origin else origin_ip
    peer = next((address for hop in hops if (address := _ip(hop))), "")
    return peer, origin, fields.get("user-agent") or fields.get("x-mailer") or fields.get("x-newsreader", "")


def write_pdf_report(config: dict[str, Any], run_id: str, account: str, dry_run: bool,
                     moved: int, results: list[SortResult]) -> Path:
    from xml.sax.saxutils import escape

    from reportlab.lib.colors import HexColor
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.pdfgen.canvas import Canvas
    from reportlab.platypus import Paragraph

    folder = report_dir(config)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"zeroinbox-{run_id}.pdf"
    pdf = Canvas(str(path), pagesize=A4, invariant=1, pageCompression=1)
    pdf.setTitle("ZeroInbox Mail Report")
    pdf.setAuthor("ZeroInbox")
    width, height = A4
    margin = 44
    right = width - margin
    ink, muted, accent = "#172E38", "#526773", "#086F6B"
    ordered = sorted(results, key=lambda r: (r.source_account, r.source_mailbox, r.uid, r.message_sha256))

    def label(x, y, text, size=9, color=muted):
        pdf.setFont("Helvetica-Bold", size)
        pdf.setFillColor(HexColor(color))
        pdf.drawString(x, y, text)

    def paragraph(x, top, value, size, leading, max_lines, bold=False, measure=False):
        # Split actual lines before drawing. Overflow is absent from both the
        # visible page and its extractable text layer.
        available = right - x
        limit = leading * max_lines
        value = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", value)
        markup = "<br/>".join(escape(line) for line in value.splitlines())
        style = ParagraphStyle("text", fontName="Helvetica-Bold" if bold else "Helvetica",
                               fontSize=size, leading=leading, textColor=HexColor(ink),
                               allowWidows=1, allowOrphans=1)
        block = Paragraph(markup, style)
        _, used = block.wrap(available, limit)
        if measure:
            return used
        if used > limit:
            parts = block.split(available, limit)
            if not parts:
                return top
            block = parts[0]
            _, used = block.wrap(available, limit)
        block.drawOn(pdf, x, top - used)
        return top - used

    def frame(page):
        label(margin, height - 46, "ZERO INBOX", 10, accent)
        pdf.setStrokeColor(HexColor("#CAD6D7"))
        pdf.line(margin, height - 57, right, height - 57)
        pdf.line(margin, 40, right, 40)
        pdf.setFont("Helvetica", 9)
        pdf.setFillColor(HexColor(muted))
        pdf.drawRightString(right, 25, f"{page} / {len(ordered) + 1}")

    frame(1)
    y = paragraph(margin, height - 84, "Inbox summary", 26, 32, 1, True) - 16
    y = paragraph(margin, y, account, 11, 15, 3) - 22
    count = len(ordered)
    y = paragraph(margin, y, f"{count} email{'s' if count != 1 else ''} reviewed", 16, 22, 1, True) - 5
    y = paragraph(margin, y, "Dry run" if dry_run else f"{moved} moved", 11, 15, 1) - 26
    counts = Counter(r.destination for r in ordered)
    if counts:
        label(margin, y, "BY DESTINATION")
        y -= 13
        for destination, number in counts.most_common():
            if y < 66:
                break
            y = paragraph(margin, y, f"{destination}   ·   {number}", 11, 15, 1) - 5
    pdf.showPage()

    for index, result in enumerate(ordered, 2):
        frame(index)
        y = paragraph(margin, height - 72, result.subject or "(No subject)", 18, 22, 2, True) - 12
        peer, origin, client = _transport(result.headers)
        fields = [("From", result.sender), ("Sent", result.date), ("Received", result.received_at),
                  ("Sending IP", peer), ("Sending origin", origin), ("Sending client", client)]
        for name, value in fields:
            label(margin, y - 10, name)
            y = paragraph(margin + 92, y, " ".join((value or "Not provided").split()), 10, 13, 2) - 3
        y -= 9
        pdf.setStrokeColor(HexColor("#CAD6D7"))
        pdf.line(margin, y, right, y)
        y -= 14
        original = BytesParser(policy=policy.default).parsebytes(result.raw_message) if result.raw_message else None
        body = _body_text(result.body or "")
        if original is not None:
            # The HTML alternative can contain the actual article when the plain
            # alternative is only a CMS placeholder and an unsubscribe link.
            part = original.get_body(preferencelist=("html",))
            if part is not None:
                try:
                    html = part.get_content()
                except (LookupError, UnicodeError):
                    html = (part.get_payload(decode=True) or b"").decode("utf-8", errors="replace")
                visible = _body_text(html)
                if visible and not re.fullmatch(r"\[Unrendered Content Element:[^\]]*\]", visible, re.I):
                    body = visible
        floor = 53
        names = _attachment_names(original)
        if names:
            attachments = "  ·  ".join(" ".join(name.split()) for name in names)
            area = min(36, paragraph(margin, y, attachments, 9, 12, 3, measure=True))
            paragraph(margin, floor + area, attachments, 9, 12, 3)
            label(margin, floor + area + 5, f"Attachments ({len(names)})")
            floor += area + 27
        message, signature = _split_signature(body)
        available_lines = int((y - floor) // 12)
        oversized = len(body) > 16000 or paragraph(
            margin, y, body[:16000], 9, 12, available_lines, measure=True
        ) > available_lines * 12
        if oversized and not signature:
            # Preserve the ending even when the sender used an unmarked signature.
            lines = [line for line in body.splitlines() if line.strip()]
            signature = "\n".join(lines[-3:])[-300:].lstrip()
            cut = body.rfind(signature)
            if cut >= 0:
                message = body[:cut].rstrip()
        if signature:
            if paragraph(margin, y, signature, 9, 12, 8, measure=True) > 96:
                signature = "  ·  ".join(line.strip() for line in signature.splitlines() if line.strip())
            signature_height = min(96, paragraph(margin, y, signature, 9, 12, 8, measure=True))
            paragraph(margin, floor + signature_height, signature, 9, 12, 8)
            floor += signature_height + 12
        available_lines = int((y - floor) // 12)
        preview = message[:16000]
        clipped = len(message) > len(preview) or paragraph(
            margin, y, preview, 9, 12, available_lines, measure=True
        ) > available_lines * 12
        bottom = paragraph(margin, y, preview or ("" if signature else "(Empty message)"),
                           9, 12, available_lines - int(clipped))
        if clipped:
            paragraph(margin, bottom, "…", 9, 12, 1)
        pdf.showPage()
    pdf.save()
    return path
