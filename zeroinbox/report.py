from __future__ import annotations

import base64
import hashlib
import json
import os
import re
from email.utils import parsedate_to_datetime
from html import escape
from pathlib import Path
from typing import Any

from .models import SortResult


DEST_COLORS = {
    "loeschen": "#dc2626",
    "uncertain": "#d97706",
    "newsletter": "#2563eb",
    "rechnungen": "#16a34a",
    "agb": "#6b7280",
    "welcome": "#7c3aed",
    "freitag": "#0891b2",
    "kommunikation": "#059669",
    "systemmeldungen": "#475569",
}
DEFAULT_DEST_COLOR = "#1a2b4a"


def _he(value: object) -> str:
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", str(value or ""))
    return escape(text)


def _pdf_text(value: object) -> str:
    """Keep the readable PDF layer portable; the RFC822 appendix is lossless."""
    # ReportLab's built-in Courier/Helvetica fonts use WinAnsi. Preserve the
    # common Latin-1 characters used by German and European mail while making
    # unsupported glyphs explicit; the base64 appendix retains every byte.
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", str(value or ""))
    return text.encode("latin-1", errors="backslashreplace").decode("latin-1")


def _report_fingerprint(
    config: dict[str, Any],
    account: str,
    dry_run: bool,
    moved: int,
    results: list[SortResult],
) -> str:
    classifier = str(config.get("classifier") or "openai_v1")
    if classifier == "decision":
        model = os.environ.get("ZEROINBOX_DECISION_MODEL") or config.get("decisionModel") or ""
    else:
        model = os.environ.get("ZEROINBOX_OPENAI_V1_DEFAULT_LLM") or config.get("defaultModel") or ""
    values = []
    for result in results:
        values.append(
            {
                "uid": result.uid,
                "sourceAccount": result.source_account,
                "sourceMailbox": result.source_mailbox,
                "destination": result.destination,
                "mailbox": result.mailbox,
                "confidence": result.confidence,
                "summary": result.summary,
                "reason": result.reason,
                "subject": result.subject,
                "sender": result.sender,
                "date": result.date,
                "receivedAt": result.received_at,
                "headers": list(result.headers),
                "body": result.body,
                "rawSha256": hashlib.sha256(result.raw_message).hexdigest() if result.raw_message else "",
            }
        )
    payload = {
        "account": account,
        "dryRun": bool(dry_run),
        "moved": int(moved),
        "classifier": classifier,
        "model": str(model),
        "results": values,
    }
    encoded = json.dumps(payload, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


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


def _write_pdf_report_legacy(
    config: dict[str, Any],
    run_id: str,
    account: str,
    dry_run: bool,
    moved: int,
    results: list[SortResult],
) -> Path:
    from reportlab.lib import colors
    from reportlab.lib.colors import HexColor
    from reportlab.lib.enums import TA_CENTER, TA_RIGHT
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.pdfgen import canvas
    from reportlab.platypus import (
        HRFlowable,
        PageBreak,
        Paragraph,
        Preformatted,
        SimpleDocTemplate,
        Spacer,
        Table,
        TableStyle,
    )

    output_dir = report_dir(config)
    output_dir.mkdir(parents=True, exist_ok=True)
    output_path = output_dir / f"zeroinbox-{run_id}.pdf"

    dark = HexColor("#1a2b4a")
    light = HexColor("#f1f5f9")
    mid = HexColor("#64748b")
    white = colors.white
    width, _height = A4
    margin = 18 * mm
    usable = width - 2 * margin

    def style(name: str, **kwargs: Any) -> ParagraphStyle:
        return ParagraphStyle(name, **kwargs)

    title_style = style("title", fontName="Helvetica-Bold", fontSize=30, textColor=white, leading=36)
    subtitle_style = style(
        "subtitle", fontName="Helvetica", fontSize=11, textColor=HexColor("#94a3b8"), leading=16
    )
    h2_style = style("h2", fontName="Helvetica-Bold", fontSize=13, textColor=dark, leading=18)
    h3_style = style("h3", fontName="Helvetica-Bold", fontSize=11, textColor=dark, leading=16)
    body_style = style("body", fontName="Helvetica", fontSize=10, textColor=HexColor("#334155"), leading=15)
    label_style = style(
        "label", fontName="Helvetica-Bold", fontSize=8, textColor=mid, leading=12, spaceAfter=1
    )
    subject_style = style("subj", fontName="Helvetica-Bold", fontSize=17, textColor=dark, leading=24)
    nav_left_style = style("navl", fontName="Helvetica-Bold", fontSize=9, textColor=mid, leading=13)
    nav_right_style = style(
        "navr", fontName="Helvetica", fontSize=9, textColor=mid, leading=13, alignment=TA_RIGHT
    )
    badge_style = style(
        "badge", fontName="Helvetica-Bold", fontSize=12, textColor=white, leading=16, alignment=TA_CENTER
    )
    mono_style = style("mono", fontName="Courier", fontSize=9, textColor=HexColor("#475569"), leading=13)
    list_meta_style = style(
        "list_meta",
        fontName="Helvetica",
        fontSize=7,
        textColor=mid,
        leading=9,
    )

    ordered_results = sorted(
        results,
        key=lambda item: (
            item.source_account,
            item.source_mailbox,
            item.uid,
            item.message_sha256,
        ),
    )
    fingerprint = _report_fingerprint(config, account, dry_run, moved, ordered_results)
    if str(config.get("classifier") or "openai_v1") == "decision":
        model = os.environ.get("ZEROINBOX_DECISION_MODEL") or str(config.get("decisionModel") or "")
    else:
        model = os.environ.get("ZEROINBOX_OPENAI_V1_DEFAULT_LLM") or str(config.get("defaultModel") or "")
    total = len(ordered_results)
    elems: list[Any] = []

    header = Table(
        [[Paragraph("ZEROINBOX", title_style), Paragraph(f"Deterministic Mail Report<br/><font size='10'>{fingerprint[:16]}</font>", subtitle_style)]],
        colWidths=[usable * 0.55, usable * 0.45],
    )
    header.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), dark),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("LEFTPADDING", (0, 0), (0, -1), 16),
                ("RIGHTPADDING", (1, 0), (1, -1), 16),
                ("TOPPADDING", (0, 0), (-1, -1), 16),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 16),
                ("ALIGN", (1, 0), (1, 0), "RIGHT"),
            ]
        )
    )
    elems.append(header)
    elems.append(Spacer(1, 5 * mm))

    info_row = Table(
        [
            [
                Paragraph(f"<b>Model</b><br/>{_he(model)}", body_style),
                Paragraph(f"<b>Accounts</b><br/>{_he(account)}", body_style),
                Paragraph(f"<b>Sorted</b><br/>{total} email{'s' if total != 1 else ''}", body_style),
            ]
        ],
        colWidths=[usable / 3] * 3,
    )
    info_row.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), light),
                ("TOPPADDING", (0, 0), (-1, -1), 8),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
                ("LEFTPADDING", (0, 0), (-1, -1), 10),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LINEAFTER", (0, 0), (-2, -1), 0.5, HexColor("#cbd5e1")),
            ]
        )
    )
    elems.append(info_row)
    elems.append(Spacer(1, 6 * mm))

    destination_counts: dict[str, int] = {}
    for result in ordered_results:
        destination_counts[result.destination] = destination_counts.get(result.destination, 0) + 1

    if destination_counts:
        elems.append(Paragraph("By destination", h2_style))
        elems.append(Spacer(1, 2 * mm))
        stat_data: list[list[Any]] = []
        stat_style: list[tuple[Any, ...]] = [
            ("TOPPADDING", (0, 0), (-1, -1), 5),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
            ("LEFTPADDING", (0, 0), (0, -1), 8),
            ("LEFTPADDING", (1, 0), (1, -1), 10),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ]
        for index, (destination, count) in enumerate(
            sorted(destination_counts.items(), key=lambda item: -item[1])
        ):
            color = DEST_COLORS.get(destination, DEFAULT_DEST_COLOR)
            destination_style = style(
                f"bdg_{index}",
                fontName="Helvetica-Bold",
                fontSize=9,
                textColor=white,
                leading=12,
                alignment=TA_CENTER,
            )
            stat_data.append([Paragraph(destination.upper(), destination_style), Paragraph(str(count), body_style)])
            stat_style.append(("BACKGROUND", (0, index), (0, index), HexColor(color)))

        stats = Table(stat_data, colWidths=[42 * mm, usable - 42 * mm])
        stats.setStyle(TableStyle(stat_style))
        elems.append(stats)
        elems.append(Spacer(1, 7 * mm))

    elems.append(Paragraph("All sorted emails", h2_style))
    elems.append(Spacer(1, 2 * mm))

    column_widths = [10 * mm, 58 * mm, usable - 10 * mm - 58 * mm - 38 * mm, 38 * mm]
    list_rows: list[list[Any]] = [
        [
            Paragraph("#", label_style),
            Paragraph("FROM", label_style),
            Paragraph("SUBJECT", label_style),
            Paragraph("DESTINATION", label_style),
        ]
    ]
    list_style: list[tuple[Any, ...]] = [
        ("BACKGROUND", (0, 0), (-1, 0), dark),
        ("TEXTCOLOR", (0, 0), (-1, 0), white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, 0), 9),
        ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
        ("LEFTPADDING", (0, 0), (-1, -1), 6),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("ALIGN", (0, 0), (0, -1), "CENTER"),
    ]
    for index, result in enumerate(ordered_results):
        row_background = white if index % 2 == 0 else light
        destination_color = DEST_COLORS.get(result.destination, DEFAULT_DEST_COLOR)
        destination_style = style(
            f"lb_{index}",
            fontName="Helvetica-Bold",
            fontSize=8,
            textColor=white,
            leading=11,
            alignment=TA_CENTER,
        )
        main_row = len(list_rows)
        list_rows.append(
            [
                Paragraph(str(index + 1), body_style),
                Paragraph(_he(result.sender[:42]), mono_style),
                Paragraph(_he((result.subject or "(no subject)")[:65]), body_style),
                Paragraph(result.destination.upper(), destination_style),
            ]
        )
        meta_row = len(list_rows)
        received = _received_label(result.received_at or result.date)
        mailbox = result.source_address or result.source_account
        list_rows.append(
            [
                "",
                Paragraph(
                    f"<b>Received</b> {_he(received)} &nbsp;&nbsp;|&nbsp;&nbsp; "
                    f"<b>Mailbox</b> {_he(mailbox)}",
                    list_meta_style,
                ),
                "",
                "",
            ]
        )
        list_style.extend(
            [
                ("BACKGROUND", (0, main_row), (2, main_row), row_background),
                ("BACKGROUND", (3, main_row), (3, main_row), HexColor(destination_color)),
                ("BACKGROUND", (0, meta_row), (3, meta_row), row_background),
                ("SPAN", (1, meta_row), (3, meta_row)),
                ("TOPPADDING", (0, main_row), (-1, main_row), 5),
                ("BOTTOMPADDING", (0, main_row), (-1, main_row), 2),
                ("TOPPADDING", (0, meta_row), (-1, meta_row), 0),
                ("BOTTOMPADDING", (0, meta_row), (-1, meta_row), 4),
                ("LINEBELOW", (0, meta_row), (-1, meta_row), 0.25, HexColor("#e2e8f0")),
                ("NOSPLIT", (0, main_row), (-1, meta_row)),
            ]
        )

    email_table = Table(list_rows, colWidths=column_widths, repeatRows=1)
    email_table.setStyle(TableStyle(list_style))
    elems.append(email_table)

    for index, result in enumerate(ordered_results):
        elems.append(PageBreak())
        destination_color = HexColor(DEST_COLORS.get(result.destination, DEFAULT_DEST_COLOR))
        source = " / ".join(item for item in (result.source_account, result.source_mailbox) if item) or account
        nav = Table(
            [
                [
                    Paragraph(_he(source.upper()), nav_left_style),
                    Paragraph(f"{index + 1} &nbsp;/&nbsp; {total}", nav_right_style),
                ]
            ],
            colWidths=[usable * 0.5, usable * 0.5],
        )
        nav.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, -1), light),
                    ("TOPPADDING", (0, 0), (-1, -1), 6),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
                    ("LEFTPADDING", (0, 0), (0, -1), 10),
                    ("RIGHTPADDING", (1, 0), (1, -1), 10),
                    ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ]
            )
        )
        elems.append(nav)
        elems.append(Spacer(1, 5 * mm))
        elems.append(Paragraph(_he(result.subject or "(no subject)"), subject_style))
        elems.append(Spacer(1, 5 * mm))
        elems.append(HRFlowable(width=usable, color=HexColor("#e2e8f0"), thickness=1))
        elems.append(Spacer(1, 5 * mm))

        mail_info = f"<b>From</b><br/>{_he(result.sender)}<br/><br/><b>Date</b><br/>{_he(result.date)}"
        details = Table(
            [[Paragraph(mail_info, body_style), Paragraph(result.destination.upper(), badge_style)]],
            colWidths=[usable * 0.62, usable * 0.38],
        )
        details.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (1, 0), (1, 0), destination_color),
                    ("VALIGN", (0, 0), (0, 0), "TOP"),
                    ("VALIGN", (1, 0), (1, 0), "MIDDLE"),
                    ("TOPPADDING", (0, 0), (-1, -1), 10),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 10),
                    ("LEFTPADDING", (0, 0), (0, -1), 0),
                    ("LEFTPADDING", (1, 0), (1, -1), 10),
                    ("RIGHTPADDING", (1, 0), (1, -1), 10),
                ]
            )
        )
        elems.append(details)
        elems.append(Spacer(1, 6 * mm))
        elems.append(HRFlowable(width=usable, color=HexColor("#e2e8f0"), thickness=1))
        elems.append(Spacer(1, 5 * mm))

        if result.summary:
            elems.append(Paragraph("Summary", h3_style))
            elems.append(Spacer(1, 2 * mm))
            elems.append(Paragraph(_he(result.summary), body_style))
            elems.append(Spacer(1, 5 * mm))
        if result.reason:
            elems.append(Paragraph("Reason", h3_style))
            elems.append(Spacer(1, 2 * mm))
            elems.append(Paragraph(_he(result.reason), body_style))
            elems.append(Spacer(1, 5 * mm))

        elems.append(Paragraph("Full email", h3_style))
        elems.append(Spacer(1, 2 * mm))
        if result.headers:
            header_text = "\n".join(f"{_pdf_text(name)}: {_pdf_text(value)}" for name, value in result.headers)
            elems.append(Preformatted(header_text, mono_style, maxLineLength=100))
            elems.append(Spacer(1, 3 * mm))
        body_text = _pdf_text(result.body)
        if body_text:
            elems.append(Paragraph("Body", label_style))
            elems.append(Preformatted(body_text, mono_style, maxLineLength=100))
            elems.append(Spacer(1, 3 * mm))
        if result.raw_message:
            # Base64 is intentionally included in addition to the readable
            # representation so every original RFC822 byte is present in the
            # deterministic PDF, including attachments and non-text parts.
            raw_text = base64.b64encode(result.raw_message).decode("ascii")
            elems.append(Paragraph("Original RFC822 (base64, complete)", label_style))
            elems.append(Preformatted(raw_text, mono_style, maxLineLength=100))

    class DeterministicCanvas(canvas.Canvas):
        def __init__(self, filename: str, **kwargs: Any):
            kwargs.pop("invariant", None)
            super().__init__(filename, invariant=1, **kwargs)

    doc = SimpleDocTemplate(
        str(output_path),
        pagesize=A4,
        leftMargin=margin,
        rightMargin=margin,
        topMargin=margin,
        bottomMargin=margin,
        title="ZeroInbox Report",
        author="ZEROINBOX",
    )
    doc.build(elems, canvasmaker=DeterministicCanvas)
    return output_path


def _short_report_text(value: object, limit: int) -> str:
    text = " ".join(str(value or "").split())
    if len(text) <= limit:
        return text
    return text[: max(1, limit - 3)].rstrip() + "..."


def _attachment_summaries(raw_message: bytes) -> list[str]:
    """Return deterministic, human-readable attachment metadata."""
    if not raw_message:
        return []
    import email
    import email.policy

    try:
        message = email.message_from_bytes(raw_message, policy=email.policy.default)
    except Exception:  # noqa: BLE001 - malformed mail must not break reporting
        return []
    summaries: list[str] = []
    for part in message.walk():
        filename = str(part.get_filename() or "").strip()
        disposition = str(part.get_content_disposition() or "").strip().lower()
        if not filename and disposition != "attachment":
            continue
        payload = part.get_payload(decode=True)
        size = len(payload) if isinstance(payload, bytes) else 0
        label = filename or "(unnamed attachment)"
        summaries.append(f"{label} · {part.get_content_type()} · {size} bytes")
    return summaries


def write_pdf_report(
    config: dict[str, Any],
    run_id: str,
    account: str,
    dry_run: bool,
    moved: int,
    results: list[SortResult],
) -> Path:
    """Write one deterministic, compact page per email.

    The visible page keeps the header short and lists attachments.  The full
    decoded headers/body and the complete RFC822 bytes remain inside the page's
    shrink-to-fit content, so the report stays deterministic without creating
    extra pages for long messages.
    """
    from reportlab.lib import colors
    from reportlab.lib.colors import HexColor
    from reportlab.lib.enums import TA_CENTER, TA_RIGHT
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.pdfgen import canvas
    from reportlab.platypus import (
        HRFlowable,
        KeepInFrame,
        PageBreak,
        Paragraph,
        Preformatted,
        SimpleDocTemplate,
        Spacer,
        Table,
        TableStyle,
    )

    output_dir = report_dir(config)
    output_dir.mkdir(parents=True, exist_ok=True)
    output_path = output_dir / f"zeroinbox-{run_id}.pdf"

    dark = HexColor("#1a2b4a")
    light = HexColor("#f1f5f9")
    mid = HexColor("#64748b")
    width, height = A4
    margin = 14 * mm
    usable = width - 2 * margin
    ordered_results = sorted(
        results,
        key=lambda item: (
            item.source_account,
            item.source_mailbox,
            item.uid,
            item.message_sha256,
        ),
    )
    fingerprint = _report_fingerprint(config, account, dry_run, moved, ordered_results)
    if str(config.get("classifier") or "openai_v1") == "decision":
        model = os.environ.get("ZEROINBOX_DECISION_MODEL") or str(config.get("decisionModel") or "")
    else:
        model = os.environ.get("ZEROINBOX_OPENAI_V1_DEFAULT_LLM") or str(config.get("defaultModel") or "")
    total = len(ordered_results)

    def style(name: str, **kwargs: Any) -> ParagraphStyle:
        return ParagraphStyle(name, **kwargs)

    header_style = style(
        "compact_header",
        fontName="Helvetica",
        fontSize=8.2,
        leading=10,
        textColor=dark,
    )
    meta_style = style(
        "compact_meta",
        fontName="Helvetica",
        fontSize=7.2,
        leading=9,
        textColor=mid,
    )
    right_meta_style = style(
        "compact_right_meta",
        parent=meta_style,
        alignment=TA_RIGHT,
    )
    section_style = style(
        "compact_section",
        fontName="Helvetica-Bold",
        fontSize=8.5,
        leading=10,
        textColor=dark,
    )
    body_style = style(
        "compact_body",
        fontName="Helvetica",
        fontSize=7.6,
        leading=9.2,
        textColor=HexColor("#334155"),
    )
    mono_style = style(
        "compact_mono",
        fontName="Courier",
        fontSize=6.3,
        leading=7.4,
        textColor=HexColor("#475569"),
    )
    tiny_mono_style = style(
        "compact_tiny_mono",
        fontName="Courier",
        fontSize=5.2,
        leading=6,
        textColor=HexColor("#64748b"),
    )
    badge_style = style(
        "compact_badge",
        fontName="Helvetica-Bold",
        fontSize=8.4,
        leading=10,
        textColor=colors.white,
        alignment=TA_CENTER,
    )

    elems: list[Any] = []
    if not ordered_results:
        elems.append(Paragraph("No emails matched the request.", section_style))
    for index, result in enumerate(ordered_results):
        destination_color = HexColor(DEST_COLORS.get(result.destination, DEFAULT_DEST_COLOR))
        source = " / ".join(item for item in (result.source_account, result.source_mailbox) if item) or account
        received = _received_label(result.received_at or result.date)
        compact_left = (
            f"<b>From</b> {_he(_short_report_text(result.sender, 96))}<br/>"
            f"<b>Subject</b> {_he(_short_report_text(result.subject or '(no subject)', 120))}"
        )
        compact_meta = (
            f"<b>Received</b> {_he(received)} &nbsp;·&nbsp; "
            f"<b>Mailbox</b> {_he(_short_report_text(source, 72))} &nbsp;·&nbsp; "
            f"<b>Model</b> {_he(_short_report_text(model, 24))}"
        )
        compact_header = Table(
            [
                [
                    Paragraph(compact_left, header_style),
                    Paragraph(result.destination.upper(), badge_style),
                ],
                [
                    Paragraph(compact_meta, meta_style),
                    Paragraph(f"{index + 1}/{total} &nbsp;·&nbsp; ID {fingerprint[:8]}", right_meta_style),
                ],
            ],
            colWidths=[usable * 0.78, usable * 0.22],
        )
        compact_header.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, -1), light),
                    ("BACKGROUND", (1, 0), (1, 0), destination_color),
                    ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                    ("LEFTPADDING", (0, 0), (0, -1), 8),
                    ("RIGHTPADDING", (1, 0), (1, -1), 8),
                    ("TOPPADDING", (0, 0), (-1, -1), 5),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
                    ("LINEBELOW", (0, 1), (-1, 1), 0.4, HexColor("#cbd5e1")),
                ]
            )
        )
        elems.append(compact_header)
        elems.append(Spacer(1, 3 * mm))

        content: list[Any] = []
        if result.summary:
            content.append(Paragraph("Summary", section_style))
            content.append(Paragraph(_he(result.summary), body_style))
            content.append(Spacer(1, 1.5 * mm))
        if result.reason:
            content.append(Paragraph("Reason", section_style))
            content.append(Paragraph(_he(result.reason), body_style))
            content.append(Spacer(1, 1.5 * mm))

        attachments = _attachment_summaries(result.raw_message)
        content.append(Paragraph("Attachments", section_style))
        if attachments:
            for attachment in attachments:
                content.append(Paragraph(f"- {_he(attachment)}", body_style))
        else:
            content.append(Paragraph("None", body_style))
        content.append(Spacer(1, 1.5 * mm))
        content.append(HRFlowable(width=usable, color=HexColor("#e2e8f0"), thickness=0.7))
        content.append(Spacer(1, 1.5 * mm))
        content.append(Paragraph("Full email", section_style))
        if result.headers:
            header_text = "\n".join(
                f"{_pdf_text(name)}: {_pdf_text(value)}" for name, value in result.headers
            )
            content.append(Preformatted(header_text, mono_style, maxLineLength=100))
        body_text = _pdf_text(result.body)
        if body_text:
            content.append(Paragraph("Body", meta_style))
            content.append(Preformatted(body_text, mono_style, maxLineLength=100))
        if result.raw_message:
            raw_text = base64.b64encode(result.raw_message).decode("ascii")
            content.append(Paragraph("Original RFC822 (base64, complete)", meta_style))
            content.append(Preformatted(raw_text, tiny_mono_style, maxLineLength=100))
        if not result.headers and not body_text and not result.raw_message:
            content.append(Paragraph("(empty message)", body_style))

        # Keep the entire message on this email's page.  ReportLab scales the
        # content as needed, preserving all bytes without creating a second page.
        max_content_height = height - 2 * margin - 31 * mm
        elems.append(
            KeepInFrame(
                usable,
                max_content_height,
                content,
                mode="shrink",
                hAlign="LEFT",
                vAlign="TOP",
            )
        )
        if index < total - 1:
            elems.append(PageBreak())

    class DeterministicCanvas(canvas.Canvas):
        def __init__(self, filename: str, **kwargs: Any):
            kwargs.pop("invariant", None)
            super().__init__(filename, invariant=1, **kwargs)

    doc = SimpleDocTemplate(
        str(output_path),
        pagesize=A4,
        leftMargin=margin,
        rightMargin=margin,
        topMargin=margin,
        bottomMargin=margin,
        title="ZeroInbox Email Report",
        author="ZEROINBOX",
    )
    doc.build(elems, canvasmaker=DeterministicCanvas)
    return output_path
