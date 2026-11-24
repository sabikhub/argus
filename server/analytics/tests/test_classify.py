import pytest
from django.db import IntegrityError

from analytics.classify import Classifier
from analytics.models import ProductivityRule as R
from companies.models import Department

pytestmark = pytest.mark.django_db


def rule(company, match_type, pattern, category, department=None):
    return R.objects.create(company=company, department=department, match_type=match_type, pattern=pattern, category=category)


def test_unknown_is_neutral(company):
    assert Classifier(company.id, None).classify("notepad.exe", "") == "neutral"


def test_app_rule_case_insensitive(company):
    rule(company, "app", "EXCEL.EXE", "productive")
    assert Classifier(company.id, None).classify("excel.exe", "") == "productive"


def test_domain_rule_matches_subdomains(company):
    rule(company, "domain", "youtube.com", "unproductive")
    c = Classifier(company.id, None)
    assert c.classify("chrome.exe", "www.youtube.com") == "unproductive"
    assert c.classify("chrome.exe", "youtube.com") == "unproductive"
    assert c.classify("chrome.exe", "notyoutube.com") == "neutral"


def test_most_specific_domain_wins(company):
    rule(company, "domain", "google.com", "neutral")
    rule(company, "domain", "docs.google.com", "productive")
    assert Classifier(company.id, None).classify("chrome.exe", "docs.google.com") == "productive"


def test_domain_beats_app(company):
    rule(company, "app", "chrome.exe", "productive")
    rule(company, "domain", "facebook.com", "unproductive")
    assert Classifier(company.id, None).classify("chrome.exe", "www.facebook.com") == "unproductive"


def test_department_rule_overrides_company_rule(company):
    sales = Department.objects.create(company=company, name="Sales")
    rule(company, "domain", "facebook.com", "unproductive")
    rule(company, "domain", "facebook.com", "productive", department=sales)
    assert Classifier(company.id, sales.id).classify("chrome.exe", "facebook.com") == "productive"
    assert Classifier(company.id, None).classify("chrome.exe", "facebook.com") == "unproductive"


def test_other_company_rules_ignored(company, other_company):
    rule(other_company, "app", "excel.exe", "productive")
    assert Classifier(company.id, None).classify("excel.exe", "") == "neutral"


def test_pattern_normalized_and_unique(company):
    rule(company, "domain", " YouTube.com ", "unproductive")
    assert R.objects.get().pattern == "youtube.com"
    with pytest.raises(IntegrityError):
        rule(company, "domain", "youtube.com", "productive")


def test_domain_trailing_dot_ignored(company):
    rule(company, "domain", "youtube.com", "unproductive")
    c = Classifier(company.id, None)
    assert c.classify("chrome.exe", "www.youtube.com.") == "unproductive"
    assert c.classify("chrome.exe", "YOUTUBE.COM.") == "unproductive"


@pytest.mark.parametrize(
    "raw",
    [
        "youtube.com",
        "  YouTube.COM  ",
        "https://youtube.com",
        "http://youtube.com/watch?v=1",
        "https://YOUTUBE.com/",
        "*.youtube.com",
        ".youtube.com",
        "youtube.com.",
        "youtube.com..",
        " https://*.youtube.com./path ",
    ],
)
def test_domain_pattern_normalized(company, raw):
    rule(company, "domain", raw, "unproductive")
    assert R.objects.get().pattern == "youtube.com"
    assert Classifier(company.id, None).classify("chrome.exe", "m.youtube.com") == "unproductive"


def test_app_pattern_lowercased_and_stripped(company):
    rule(company, "app", "  EXCEL.EXE ", "productive")
    assert R.objects.get().pattern == "excel.exe"
