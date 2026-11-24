import pytest
from django.core.exceptions import ValidationError
from django.db import IntegrityError

from alerts.models import Alert, AlertRule
from alerts.params import normalize_params

pytestmark = pytest.mark.django_db
T = AlertRule.Type


def test_defaults_filled_in():
    assert normalize_params(T.DEVICE_OFFLINE, {}) == {"minutes": 10, "only_open_session": True}
    assert normalize_params(T.UNPRODUCTIVE_OVER, {}) == {"minutes": 60}
    assert normalize_params(T.TAMPER, {}) == {"kinds": []}


@pytest.mark.parametrize(
    "rule_type,params",
    [
        (T.DEVICE_OFFLINE, {"minutes": 1}),
        (T.DEVICE_OFFLINE, {"minutes": 4}),  # below ARGUS_DEVICE_OFFLINE_SECONDS
        (T.DEVICE_OFFLINE, {"minutes": "10"}),
        (T.DEVICE_OFFLINE, {"minutes": True}),
        (T.UNPRODUCTIVE_OVER, {"minutes": 2000}),
        (T.TAMPER, {"kinds": ["nope"]}),
        (T.KEYWORD_SCREEN, {}),
        (T.KEYWORD_SCREEN, {"keywords": []}),
        (T.KEYWORD_KEYS, {"keywords": ["ok", ""]}),
        (T.KEYWORD_KEYS, {"keywords": ["x" * 101]}),
        (T.KEYWORD_KEYS, {"keywords": "salary"}),
        (T.DEVICE_OFFLINE, {"minutes": 10, "surprise": 1}),
        (T.DEVICE_OFFLINE, ["not", "a", "dict"]),
    ],
)
def test_bad_params_rejected(rule_type, params):
    with pytest.raises(ValidationError):
        normalize_params(rule_type, params)


def test_keywords_trimmed_and_deduped_case_insensitively():
    out = normalize_params(T.KEYWORD_KEYS, {"keywords": [" Salary ", "salary", "পাসওয়ার্ড"]})
    assert out == {"keywords": ["Salary", "পাসওয়ার্ড"]}


def test_save_normalizes_and_validates_emails(company):
    rule = AlertRule.objects.create(
        company=company, name="kw", type=T.KEYWORD_SCREEN, params={"keywords": [" salary "]},
        notify_emails=[" Boss@Este.test "],
    )
    rule.refresh_from_db()
    assert rule.params == {"keywords": ["salary"]}
    assert rule.notify_emails == ["boss@este.test"]
    with pytest.raises(ValidationError):
        AlertRule.objects.create(company=company, name="bad", type=T.TAMPER, notify_emails=["not-an-email"])


def test_alert_dedupe_key_unique_per_company(company, other_company):
    Alert.objects.create(company=company, type=T.TAMPER, severity="high", dedupe_key="k")
    Alert.objects.create(company=other_company, type=T.TAMPER, severity="high", dedupe_key="k")
    with pytest.raises(IntegrityError):
        Alert.objects.create(company=company, type=T.TAMPER, severity="high", dedupe_key="k")


def test_offline_minutes_minimum_matches_offline_threshold(settings):
    assert normalize_params(T.DEVICE_OFFLINE, {"minutes": 5})["minutes"] == 5
    assert settings.ARGUS_DEVICE_OFFLINE_SECONDS == 5 * 60
