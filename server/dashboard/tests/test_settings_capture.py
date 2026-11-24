import pytest
from django.contrib.auth.hashers import check_password, make_password

from audit.models import AuditLog
from dashboard.services.capture_settings import CaptureForm, diff_from, initial_for, save_capture
from devices.config import DEFAULT_CAPTURE_CONFIG

pytestmark = pytest.mark.django_db
CAPTURE = "/app/settings/capture"
RETENTION = "/app/settings/retention"
UNINSTALL = "/app/settings/uninstall-password"
PHRASE = "Jessore-mango-river-42"


def capture_data(**changes):
    """The capture form as the defaults fill it. A change of None leaves the field out (an unticked box)."""
    data = {
        "screenshot_interval_s": 300, "idle_threshold_s": 180, "video_enabled": "on", "video_fps": 1,
        "video_width": 1280, "ocr_enabled": "on", "keystrokes_enabled": "on", "privacy_apps": "",
        "privacy_url_patterns": "", "stealth": "on",
    }
    data.update(changes)
    return {key: value for key, value in data.items() if value is not None}


def cleaned(**changes):
    form = CaptureForm(capture_data(**changes))
    assert form.is_valid(), form.errors
    return form.cleaned_data


def settings_rows():
    return list(AuditLog.objects.filter(action=AuditLog.Action.SETTINGS_CHANGE).order_by("pk"))


def test_only_differences_from_the_defaults_are_kept():
    assert diff_from(DEFAULT_CAPTURE_CONFIG, DEFAULT_CAPTURE_CONFIG) == {}
    assert diff_from({"video": {"fps": 2, "width": 1280}, "extra": 1}, DEFAULT_CAPTURE_CONFIG) == {
        "video": {"fps": 2}, "extra": 1,
    }


def test_saving_stores_only_the_changed_keys(company):
    save_capture(company, cleaned())
    company.refresh_from_db()
    assert company.capture_config == {} and company.stealth is True
    save_capture(
        company,
        cleaned(video_fps=2, keystrokes_enabled=None, privacy_apps="bKash.exe\nbkash.exe\n  nagad.exe ", stealth=None),
    )
    company.refresh_from_db()
    assert company.capture_config == {
        "video": {"fps": 2}, "keystrokes": {"enabled": False}, "privacy": {"apps": ["bkash.exe", "nagad.exe"]},
    }
    assert company.stealth is False


def test_saving_keeps_overrides_the_form_does_not_show(company):
    company.capture_config = {"heartbeat_s": 60, "video": {"segment_s": 120}}
    company.save()
    save_capture(company, cleaned(video_fps=3))
    company.refresh_from_db()
    assert company.capture_config == {"heartbeat_s": 60, "video": {"segment_s": 120, "fps": 3}}


def test_the_form_starts_from_the_effective_config(company):
    company.capture_config = {"screenshot_interval_s": 600, "privacy": {"url_patterns": ["*.bank.com.bd", "pay.example"]}}
    initial = initial_for(company)
    assert initial["screenshot_interval_s"] == 600 and initial["video_fps"] == 1
    assert initial["privacy_url_patterns"] == "*.bank.com.bd\npay.example" and initial["stealth"] is True


@pytest.mark.parametrize(
    "field,value",
    [
        ("screenshot_interval_s", 59), ("screenshot_interval_s", 3601), ("idle_threshold_s", 59),
        ("idle_threshold_s", 1801), ("video_fps", 0), ("video_fps", 6), ("video_width", 639), ("video_width", 1921),
    ],
)
def test_out_of_range_values_are_refused(field, value):
    form = CaptureForm(capture_data(**{field: value}))
    assert not form.is_valid() and field in form.errors


def test_privacy_lists_have_limits():
    form = CaptureForm(capture_data(privacy_apps="\n".join(f"app{i}.exe" for i in range(101))))
    assert not form.is_valid() and form.errors["privacy_apps"] == ["At most 100 lines."]
    form = CaptureForm(capture_data(privacy_url_patterns="x" * 256))
    assert not form.is_valid() and "privacy_url_patterns" in form.errors


def test_capture_page_shows_the_effective_config_and_never_the_hash(admin_client, company):
    company.uninstall_password_hash = make_password(PHRASE, hasher="pbkdf2_sha256")
    company.save()
    html = admin_client.get(CAPTURE).content.decode()
    assert "&quot;screenshot_interval_s&quot;: 300" in html and "&quot;timezone&quot;: &quot;Asia/Dhaka&quot;" in html
    assert "pbkdf2_sha256" not in html and "uninstall_password_hash" not in html


def test_saving_capture_settings_is_audited(admin_client, company, company_admin):
    r = admin_client.post(CAPTURE, capture_data(screenshot_interval_s=120, stealth=None))
    assert r.status_code == 302 and r.url == CAPTURE
    company.refresh_from_db()
    assert company.capture_config == {"screenshot_interval_s": 120} and company.stealth is False
    (row,) = settings_rows()
    assert row.user == company_admin and row.target == f"company:{company.pk}"
    assert row.extra == {
        "section": "capture",
        "before": {"capture_config": {}, "stealth": True},
        "capture_config": {"screenshot_interval_s": 120},
        "stealth": False,
    }


def test_shorter_retention_warns_and_is_audited(admin_client, company):
    r = admin_client.post(RETENTION, {"video_retention_days": 14, "data_retention_days": 365}, follow=True)
    assert "deleted at tonight" in r.content.decode()
    company.refresh_from_db()
    assert (company.video_retention_days, company.data_retention_days) == (14, 365)
    assert settings_rows()[0].extra == {
        "section": "retention",
        "before": {"video_retention_days": 30, "data_retention_days": 365},
        "video_retention_days": 14,
        "data_retention_days": 365,
    }
    r = admin_client.post(RETENTION, {"video_retention_days": 60, "data_retention_days": 400}, follow=True)
    assert "deleted at tonight" not in r.content.decode()


@pytest.mark.parametrize(
    "field,value",
    [("video_retention_days", 6), ("video_retention_days", 91), ("data_retention_days", 29), ("data_retention_days", 731)],
)
def test_retention_limits(admin_client, company, field, value):
    r = admin_client.post(RETENTION, {"video_retention_days": 30, "data_retention_days": 365, field: value})
    assert r.status_code == 200 and field in r.context["form"].errors
    company.refresh_from_db()
    assert (company.video_retention_days, company.data_retention_days) == (30, 365)


def test_recordings_cannot_outlive_everything_else(admin_client, company):
    r = admin_client.post(RETENTION, {"video_retention_days": 60, "data_retention_days": 45})
    assert r.context["form"].errors["video_retention_days"] == ["Recordings cannot be kept longer than everything else."]


def test_uninstall_password_is_stored_as_pbkdf2_and_audited_without_it(admin_client, company):
    r = admin_client.post(UNINSTALL, {"password1": PHRASE, "password2": PHRASE})
    assert r.status_code == 302 and r.url == UNINSTALL
    company.refresh_from_db()
    assert company.uninstall_password_hash.startswith("pbkdf2_sha256$")
    assert check_password(PHRASE, company.uninstall_password_hash)
    admin_client.post(UNINSTALL, {"password1": "Another-long-phrase-77", "password2": "Another-long-phrase-77"})
    first, second = settings_rows()
    assert first.extra == {"section": "uninstall_password", "op": "set"}
    assert second.extra == {"section": "uninstall_password", "op": "rotate"}


@pytest.mark.parametrize("p1,p2", [(PHRASE, PHRASE + "x"), ("short-1", "short-1"), ("1234567890", "1234567890")])
def test_uninstall_password_must_match_and_be_strong(admin_client, company, p1, p2):
    r = admin_client.post(UNINSTALL, {"password1": p1, "password2": p2})
    assert r.status_code == 200 and r.context["form"].errors
    company.refresh_from_db()
    assert company.uninstall_password_hash == ""


def test_the_uninstall_page_never_shows_the_password_or_its_hash(admin_client, company):
    admin_client.post(UNINSTALL, {"password1": PHRASE, "password2": PHRASE})
    html = admin_client.get(UNINSTALL).content.decode()
    assert PHRASE not in html and "pbkdf2" not in html and "A password is set" in html
