from dataclasses import replace
from email.message import EmailMessage
import shutil
import subprocess
import tempfile
import unittest

from zeroinbox.models import SortResult
from zeroinbox.report import write_pdf_report


@unittest.skipUnless(shutil.which("pdftotext"), "Poppler is required to inspect rendered pages")
class ReportLayoutTests(unittest.TestCase):
    def test_long_html_email_keeps_signature_and_attachment_names(self):
        message = EmailMessage()
        html = ("<html><head><style>.invisible{}</style></head><body><p>Opening line</p>"
                + "<p>Message text for the visible excerpt.</p>" * 170
                + "<p>Omitted middle marker</p><p>Kind regards,</p><p>Jordan Lee</p></body></html>")
        placeholder = "[Unrendered Content Element: list ]"
        message.set_content(placeholder)
        message.add_alternative(html, subtype="html")
        message.get_payload()[-1].add_related(b"x", maintype="image", subtype="png", cid="<logo>", filename="logo.png")
        message.add_attachment(b"%PDF", maintype="application", subtype="pdf", filename="invoice.pdf")
        row = SortResult(uid="1", subject="First message", sender="jordan@example.test", date="",
                         destination="invoices", mailbox="INBOX", confidence=1, summary="", reason="",
                         action="", body=placeholder, raw_message=message.as_bytes(),
                         headers=(("X-Mailer", "Sample Mail"), ("X-Originating-IP", "[192.0.2.9]"),
                                  ("Received", "from relay.example [192.0.2.1] by mx.example"),
                                  ("DKIM-Signature", "secret-marker")))
        with tempfile.TemporaryDirectory() as tmp:
            pdf = write_pdf_report({"_reportDir": tmp}, "sample", "INBOX", True, 0,
                                   [row, replace(row, uid="2", subject="Second message", body="A short message.", raw_message=b"")])
            text = subprocess.check_output(["pdftotext", "-layout", str(pdf), "-"], text=True)
        cover, first, second = [page for page in text.split("\f") if page.strip()]
        self.assertIn("2 emails reviewed", cover)
        for value in ("First message", "Opening line", "…", "Kind regards,", "Jordan Lee", "invoice.pdf",
                      "192.0.2.1", "192.0.2.9", "Sample Mail"):
            self.assertIn(value, first)
        for value in (placeholder, "logo.png", ".invisible", "secret-marker", "<p>", "Omitted middle marker"):
            self.assertNotIn(value, first)
        self.assertIn("A short message.", second)
        self.assertNotIn("…", second)
