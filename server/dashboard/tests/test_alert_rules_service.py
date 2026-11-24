import pytest

from alerts.models import AlertRule
from alerts.params import SCHEMAS, normalize_params
from dashboard.services.alert_rules import PARAM_FIELDS, initial_for, lines, params_from_form


def test_param_fields_cover_every_rule_type():
    assert set(PARAM_FIELDS) == set(SCHEMAS) == set(AlertRule.Type.values)


@pytest.mark.parametrize("rule_type", AlertRule.Type.values)
def test_param_fields_match_the_schema(rule_type):
    sample = {"keywords": ["x"]} if "keywords" in PARAM_FIELDS[rule_type] else {}
    assert set(normalize_params(rule_type, sample)) == set(PARAM_FIELDS[rule_type])


def test_lines_drops_blank_lines_and_trims():
    assert lines(" a \n\n b\r\n") == ["a", "b"]
    assert lines(None) == []


def test_params_from_form():
    assert params_from_form("unproductive_over", {"minutes": None}) == {}
    assert params_from_form("device_offline", {"minutes": 15, "only_open_session": False}) == {
        "minutes": 15, "only_open_session": False,
    }
    assert params_from_form("tamper", {"kinds": ("clock_changed",)}) == {"kinds": ["clock_changed"]}
    assert params_from_form("keyword_keys", {"keywords": "a\n\n b "}) == {"keywords": ["a", "b"]}


def test_initial_for_a_new_rule_uses_the_type_defaults():
    assert initial_for("device_offline") == {"minutes": 10, "only_open_session": True}
    assert initial_for("keyword_keys") == {}
