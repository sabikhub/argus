"""Capture & privacy, retention and the uninstall password: the company settings the agent obeys.

Company.capture_config holds only the keys that differ from devices.config.DEFAULT_CAPTURE_CONFIG.
"""
import copy
import json

from django import forms
from django.contrib.auth.hashers import make_password
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.utils.translation import gettext_lazy as _

from companies.models import Company
from dashboard.services.alert_rules import lines
from devices.config import DEFAULT_CAPTURE_CONFIG, build_agent_config, deep_merge

MAX_LIST_ENTRIES = 100
MAX_ENTRY_LENGTH = 255
# Capture form field -> its path in the agent config.
FORM_PATHS = {
    "screenshot_interval_s": ("screenshot_interval_s",),
    "idle_threshold_s": ("idle_threshold_s",),
    "video_enabled": ("video", "enabled"),
    "video_fps": ("video", "fps"),
    "video_width": ("video", "width"),
    "ocr_enabled": ("ocr", "enabled"),
    "keystrokes_enabled": ("keystrokes", "enabled"),
    "privacy_apps": ("privacy", "apps"),
    "privacy_url_patterns": ("privacy", "url_patterns"),
}
_MISSING = object()


def _entries(text, lower):
    """The lines of a textarea, trimmed, without blanks or repeats (apps lower-cased: Windows ignores case)."""
    entries = []
    for line in lines(text):
        value = line.lower() if lower else line
        if len(value) > MAX_ENTRY_LENGTH:
            raise ValidationError(_("Each line can be at most %(n)d characters."), params={"n": MAX_ENTRY_LENGTH})
        if value not in entries:
            entries.append(value)
    if len(entries) > MAX_LIST_ENTRIES:
        raise ValidationError(_("At most %(n)d lines."), params={"n": MAX_LIST_ENTRIES})
    return entries


class CaptureForm(forms.Form):
    screenshot_interval_s = forms.IntegerField(label=_("Take a screenshot every (seconds)"), min_value=60, max_value=3600)
    idle_threshold_s = forms.IntegerField(
        label=_("Count as idle after no mouse or keyboard for (seconds)"), min_value=60, max_value=1800
    )
    video_enabled = forms.BooleanField(label=_("Record the screen as video"), required=False)
    video_fps = forms.IntegerField(label=_("Video frames per second"), min_value=1, max_value=5)
    video_width = forms.IntegerField(label=_("Video width (pixels)"), min_value=640, max_value=1920)
    ocr_enabled = forms.BooleanField(label=_("Read the text on screen (for search and keyword alerts)"), required=False)
    keystrokes_enabled = forms.BooleanField(label=_("Record typed text"), required=False)
    privacy_apps = forms.CharField(
        label=_("Private apps"), required=False, widget=forms.Textarea(attrs={"rows": 4}),
        help_text=_("One program per line, for example bkash.exe. Nothing is captured while it is in front."),
    )
    privacy_url_patterns = forms.CharField(
        label=_("Private websites"), required=False, widget=forms.Textarea(attrs={"rows": 4}),
        help_text=_("One per line, for example *.dutchbanglabank.com. Nothing is captured while one is open."),
    )
    stealth = forms.BooleanField(
        label=_("Stealth mode"), required=False, help_text=_("No tray icon and no notifications on the PC.")
    )

    def clean_privacy_apps(self):
        return _entries(self.cleaned_data["privacy_apps"], lower=True)

    def clean_privacy_url_patterns(self):
        return _entries(self.cleaned_data["privacy_url_patterns"], lower=False)


def _get(config, path):
    for key in path:
        config = config[key]
    return config


def _set(config, path, value):
    for key in path[:-1]:
        config = config.setdefault(key, {})
    config[path[-1]] = value


def effective_config(company):
    return deep_merge(DEFAULT_CAPTURE_CONFIG, company.capture_config or {})


def initial_for(company):
    """CaptureForm initial values: the effective config, lists as one entry per line."""
    config = effective_config(company)
    initial = {name: _get(config, path) for name, path in FORM_PATHS.items()}
    for name in ("privacy_apps", "privacy_url_patterns"):
        initial[name] = "\n".join(initial[name])
    initial["stealth"] = company.stealth
    return initial


def diff_from(config, defaults):
    """The parts of `config` that differ from `defaults`, nested. Keys the defaults lack are kept."""
    out = {}
    for key, value in config.items():
        default = defaults.get(key, _MISSING)
        if isinstance(value, dict) and isinstance(default, dict):
            nested = diff_from(value, default)
            if nested:
                out[key] = nested
        elif value != default:
            out[key] = copy.deepcopy(value)
    return out


def save_capture(company, cleaned):
    """Lay a valid CaptureForm over the effective config and store what differs from the defaults.
    Overrides the form does not show (heartbeat, segment length) are kept."""
    values = {}
    for name, path in FORM_PATHS.items():
        _set(values, path, cleaned[name])
    company.capture_config = diff_from(deep_merge(effective_config(company), values), DEFAULT_CAPTURE_CONFIG)
    company.stealth = cleaned["stealth"]
    company.save(update_fields=["capture_config", "stealth"])


def effective_json(company):
    """The agent config as the PCs get it, for display. The uninstall hash is left out: it is never shown."""
    config = build_agent_config(company)
    config.pop("uninstall_password_hash", None)
    return json.dumps(config, indent=2, sort_keys=True, ensure_ascii=False)


class RetentionForm(forms.ModelForm):
    video_retention_days = forms.IntegerField(label=_("Keep recordings for (days)"), min_value=7, max_value=90)
    data_retention_days = forms.IntegerField(
        label=_("Keep everything else for (days)"), min_value=30, max_value=730,
        help_text=_("Screenshots, activity, typed text, screen text, alerts and daily summaries."),
    )

    class Meta:
        model = Company
        fields = ["video_retention_days", "data_retention_days"]

    def clean(self):
        cleaned = super().clean()
        video, data = cleaned.get("video_retention_days"), cleaned.get("data_retention_days")
        if video and data and video > data:
            self.add_error("video_retention_days", _("Recordings cannot be kept longer than everything else."))
        return cleaned


class UninstallPasswordForm(forms.Form):
    password1 = forms.CharField(
        label=_("New uninstall password"), strip=False, min_length=10,
        widget=forms.PasswordInput(attrs={"autocomplete": "new-password"}),
    )
    password2 = forms.CharField(
        label=_("Type it again"), strip=False, widget=forms.PasswordInput(attrs={"autocomplete": "new-password"})
    )

    def clean(self):
        cleaned = super().clean()
        first, second = cleaned.get("password1"), cleaned.get("password2")
        if first and second and first != second:
            self.add_error("password2", _("The two passwords are different."))
        elif first:
            try:
                validate_password(first)
            except ValidationError as exc:
                self.add_error("password1", exc)
        return cleaned


def set_uninstall_password(company, raw):
    """Store a PBKDF2 hash, named explicitly so a later change of Django's default hasher cannot break the
    agent's offline check. Returns "set" or "rotate" for the audit row."""
    op = "rotate" if company.uninstall_password_hash else "set"
    company.uninstall_password_hash = make_password(raw, hasher="pbkdf2_sha256")
    company.save(update_fields=["uninstall_password_hash"])
    return op
