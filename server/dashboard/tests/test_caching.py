import pytest
from django.template.loader import render_to_string
from django.urls import reverse

from dashboard.tests.helpers import add_shot, local

pytestmark = pytest.mark.django_db


def assert_never_cached(response):
    cc = response["Cache-Control"]
    for part in ("no-cache", "no-store", "must-revalidate", "private"):
        assert part in cc, cc


@pytest.mark.parametrize(
    "name", ["dashboard:overview", "dashboard:overview_partial", "dashboard:employees", "dashboard:employee_activity"]
)
def test_app_pages_are_never_cached(admin_client, world, name):
    url = reverse(name, args=[world.rahim.pk]) if name == "dashboard:employee_activity" else reverse(name)
    r = admin_client.get(url)
    assert r.status_code == 200
    assert_never_cached(r)


def test_htmx_rows_fragment_is_never_cached(admin_client, world):
    assert_never_cached(admin_client.get(reverse("dashboard:employees"), HTTP_HX_REQUEST="true"))


def test_login_page_and_redirects_are_never_cached(client):
    assert_never_cached(client.get("/app/login"))
    assert_never_cached(client.get("/app/"))


def test_media_redirect_keeps_its_own_cache_header(admin_client, world, monkeypatch):
    monkeypatch.setattr("capture.storage.presign_get", lambda key, ttl=300: "https://s3.test/x")
    shot = add_shot(world.rahim, local(world.rahim.session.started_at.date(), 9))
    assert admin_client.get(f"/app/media/screenshot/{shot.pk}")["Cache-Control"] == "private, max-age=240"


def test_htmx_history_cache_is_off():
    assert """<meta name="htmx-config" content='{"historyCacheSize":0}'>""" in render_to_string("dashboard/base.html")
