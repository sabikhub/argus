import hashlib
from datetime import timedelta

from django.contrib.staticfiles import finders
from django.template.loader import render_to_string

from dashboard.templatetags.argus_tags import hm, minutes, pct

HTMX = "dashboard/htmx-2.0.11.min.js"
HTMX_SHA256 = "d6fdc75f204e6bdefa99b69bf1e6d4ac69b8a364f77929f45c13476b4000f717"
VIEWPORT = '<meta name="viewport" content="width=device-width, initial-scale=1">'


def test_static_assets_are_vendored():
    for name in ("dashboard/argus.css", "dashboard/argus.js", HTMX):
        assert finders.find(name), name


def test_htmx_is_the_pinned_build():
    with open(finders.find(HTMX), "rb") as fh:
        assert hashlib.sha256(fh.read()).hexdigest() == HTMX_SHA256


def test_css_has_tokens_dark_mode_and_card_tables():
    with open(finders.find("dashboard/argus.css"), encoding="utf-8") as fh:
        css = fh.read()
    assert ":root {" in css
    assert "@media (prefers-color-scheme: dark)" in css
    assert "@media (max-width: 767.98px)" in css
    assert "content: attr(data-label)" in css


def test_base_template_has_viewport_and_only_local_assets():
    html = render_to_string("dashboard/base.html")
    assert VIEWPORT in html
    assert 'src="/static/dashboard/htmx-2.0.11.min.js"' in html
    assert 'href="/static/dashboard/argus.css"' in html
    assert "https://" not in html


def test_hm_filter():
    assert hm(None) == "0m"
    assert hm(-5) == "0m"
    assert hm(59) == "0m"
    assert hm(720) == "12m"
    assert hm(3600) == "1h 00m"
    assert hm(11100) == "3h 05m"


def test_pct_filter():
    assert pct(None) == "—"
    assert pct(0) == "0%"
    assert pct(49.6) == "50%"


def test_minutes_filter():
    assert minutes(timedelta(minutes=30)) == 30


def _static(name):
    with open(finders.find(name), encoding="utf-8") as fh:
        return fh.read()


def test_open_menu_makes_the_page_behind_it_inert():
    js = _static("dashboard/argus.js")
    assert "inert" in js and "#main" in js and ".topbar" in js


def test_css_has_away_status_tap_sized_name_links_and_wrapping_headings():
    css = _static("dashboard/argus.css")
    assert ".dot-away" in css
    assert ".table a.cell-link" in css and "min-height: var(--tap)" in css
    assert "h1, h2 { margin: 0 0 0.5rem; line-height: 1.25; overflow-wrap: anywhere; }" in css


def test_css_has_no_stray_markdown_fence_lines():
    with open(finders.find("dashboard/argus.css"), encoding="utf-8") as fh:
        bad = [n for n, line in enumerate(fh, 1) if line.lstrip().startswith("`")]
    assert bad == []
