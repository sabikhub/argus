import pytest

from companies.models import Company


@pytest.fixture
def company(db):
    return Company.objects.create(name="Este Medical")


@pytest.fixture
def other_company(db):
    return Company.objects.create(name="Other Co")
