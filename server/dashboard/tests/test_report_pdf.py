from datetime import date, timedelta
from io import BytesIO

import pytest
from pypdf import PdfReader

from audit.models import AuditLog
from dashboard.services.days import local_today
from dashboard.services.pdf import html_to_pdf
from dashboard.services.reports import ReportQuery, cut_for_pdf
from dashboard.tests.helpers import add_event, add_summary, local, make_employee

pytestmark = pytest.mark.django_db
PDF = "/app/reports/export.pdf"


def fonts_and_text(pdf):
    page = PdfReader(BytesIO(pdf)).pages[0]
    fonts = [str(font.get_object()["/BaseFont"]) for font in page["/Resources"]["/Font"].values()]
    return fonts, page.extract_text()


def test_html_becomes_a_pdf():
    assert html_to_pdf("<p>Hello</p>").startswith(b"%PDF-")


def test_bangla_names_are_drawn_with_a_bengali_font():
    pdf = html_to_pdf('<p style="font-family: \'Noto Sans\', \'Noto Sans Bengali\', sans-serif">রহিম Rahim</p>')
    fonts, text = fonts_and_text(pdf)
    assert any("Bengali" in name for name in fonts), fonts
    assert "রহিম" in text and "Rahim" in text


def test_every_url_goes_to_the_refusing_fetcher(monkeypatch):
    asked = []

    def refuse(url, *args, **kwargs):
        asked.append(url)
        raise ValueError("refused")

    monkeypatch.setattr("dashboard.services.pdf._refuse", refuse)
    pdf = html_to_pdf('<img src="http://192.0.2.1/x.png"><p>ok</p>')
    assert pdf.startswith(b"%PDF-") and asked == ["http://192.0.2.1/x.png"]


def test_long_attendance_is_cut_for_the_pdf():
    q = ReportQuery("attendance", date(2026, 11, 1), date(2026, 11, 2), "employee")
    data, cut = cut_for_pdf(q, {"rows": [1, 2, 3]}, limit=2)
    assert data["rows"] == [1, 2] and cut
    assert cut_for_pdf(q, {"rows": [1, 2]}, limit=2) == ({"rows": [1, 2]}, False)


def test_pdf_export_renders_bangla_names_and_is_audited(admin_client, world, company_admin):
    day = local_today(world.company) - timedelta(days=1)
    rahim_bn = make_employee(world.company, "রহিম উদ্দিন", world.pharmacy)
    add_summary(rahim_bn, day, productive_s=3600, first_activity=local(day, 9), last_activity=local(day, 17))
    r = admin_client.get(PDF + "?kind=attendance")
    assert r.status_code == 200 and r["Content-Type"] == "application/pdf"
    assert r["Content-Disposition"].startswith('attachment; filename="argus-attendance-')
    assert r.content.startswith(b"%PDF-")
    fonts, text = fonts_and_text(r.content)
    assert "রহিম" in text and any("Bengali" in name for name in fonts)
    row = AuditLog.objects.get(action=AuditLog.Action.REPORT_EXPORT)
    assert row.user == company_admin and row.extra["format"] == "pdf" and row.extra["kind"] == "attendance"
    assert row.extra["rows"] == 1


def test_the_page_links_to_both_exports(admin_client, world):
    html = admin_client.get("/app/reports?kind=apps").content.decode()
    assert 'href="/app/reports/export.csv?kind=apps&amp;' in html
    assert 'href="/app/reports/export.pdf?kind=apps&amp;' in html


def test_long_apps_and_websites_are_cut_for_the_pdf_across_both_lists():
    q = ReportQuery("apps", date(2026, 11, 1), date(2026, 11, 2), "employee")
    data, cut = cut_for_pdf(q, {"apps": [1, 2, 3], "domains": [4, 5, 6]}, limit=4)
    assert cut and len(data["apps"]) + len(data["domains"]) == 4
    assert data["apps"] == [1, 2] and data["domains"] == [4, 5]
    data, cut = cut_for_pdf(q, {"apps": [1], "domains": [4, 5, 6, 7, 8]}, limit=4)
    assert cut and data == {"apps": [1], "domains": [4, 5, 6]}
    assert cut_for_pdf(q, {"apps": [1, 2], "domains": [3]}, limit=3) == ({"apps": [1, 2], "domains": [3]}, False)


def test_apps_pdf_says_when_rows_were_cut(admin_client, world, monkeypatch):
    monkeypatch.setattr("dashboard.views.reports.MAX_PDF_ROWS", 1)
    day = local_today(world.company) - timedelta(days=1)
    add_event(world.rahim, local(day, 10), local(day, 10, 15), app="excel.exe", domain="")
    add_event(world.rahim, local(day, 11), local(day, 11, 10), app="chrome.exe", domain="daraz.com.bd")
    r = admin_client.get(PDF + "?kind=apps")
    assert r.status_code == 200
    _, text = fonts_and_text(r.content)
    assert "Only the first 1 rows" in text and "Download the CSV" in text
    assert AuditLog.objects.get(action=AuditLog.Action.REPORT_EXPORT).extra["rows"] == 1
