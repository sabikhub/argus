import pytest
from django.db import IntegrityError

from companies.models import Company, Department

pytestmark = pytest.mark.django_db


def test_company_defaults():
    c = Company.objects.create(name="Este Medical")
    assert c.timezone == "Asia/Dhaka"
    assert c.stealth is True
    assert c.video_retention_days == 30
    assert c.data_retention_days == 365
    assert c.seat_limit == 10
    assert c.capture_config == {}
    assert str(c) == "Este Medical"


def test_department_belongs_to_company(company):
    d = Department.objects.create(company=company, name="Pharmacy")
    assert d.company == company
    assert str(d) == "Pharmacy"


def test_department_name_unique_per_company(company, other_company):
    Department.objects.create(company=company, name="Sales")
    Department.objects.create(company=other_company, name="Sales")  # allowed: different company
    with pytest.raises(IntegrityError):
        Department.objects.create(company=company, name="Sales")
