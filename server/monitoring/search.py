from dataclasses import dataclass
from datetime import datetime

from django.contrib.postgres.search import SearchHeadline, SearchQuery

from capture.queries import nearest_screenshots, videos_at
from companies.tenancy import scope_for_user
from monitoring.models import KeystrokeBlock, ScreenText

MAX_RESULTS = 200
KINDS = ("screen", "keys")


@dataclass
class SearchHit:
    kind: str  # "screen" (OCR text) or "keys" (typed text)
    pk: int
    employee_id: int | None
    session_id: int
    at: datetime
    snippet: str  # matches wrapped in « »
    app: str = ""
    title: str = ""
    screenshot_id: int | None = None
    video_segment_id: int | None = None
    video_offset_s: float | None = None


def web_query(q):
    """`q` in web-search syntax (words ANDed, "quoted phrase", -exclude, or) on the 'simple' config,
    the same config as the stored tsv columns."""
    return SearchQuery(q, search_type="websearch", config="simple")


def _headline(query):
    return SearchHeadline(
        "text", query, config="simple", start_sel="«", stop_sel="»", max_words=25, min_words=8, max_fragments=2
    )


def _filtered(qs, time_field, company_id, employee_id, start, end):
    if company_id is not None:
        qs = qs.filter(company_id=company_id)
    if employee_id is not None:
        qs = qs.filter(employee_id=employee_id)
    if start is not None:
        qs = qs.filter(**{f"{time_field}__gte": start})
    if end is not None:
        qs = qs.filter(**{f"{time_field}__lt": end})
    return qs


def search(user, q, *, kinds=KINDS, company_id=None, employee_id=None, start=None, end=None, limit=50):
    """Full-text search over OCR screen text and keystrokes visible to `user`, newest first.

    `q` uses web-search syntax (see web_query). `start` is inclusive and `end` exclusive.
    `company_id` limits the results to one company. The dashboard always passes it, because a super
    admin's scope is every company.
    """
    q = (q or "").strip()
    if not q:
        return []
    limit = max(1, min(int(limit), MAX_RESULTS))
    query = web_query(q)
    hits = []

    if "screen" in kinds:
        qs = _filtered(
            scope_for_user(ScreenText.objects.defer("tsv"), user), "captured_at", company_id, employee_id, start, end
        )
        for row in qs.filter(tsv=query).annotate(snippet=_headline(query)).order_by("-captured_at", "-pk")[:limit]:
            hits.append(SearchHit("screen", row.pk, row.employee_id, row.session_id, row.captured_at, row.snippet))

    if "keys" in kinds:
        qs = _filtered(
            scope_for_user(KeystrokeBlock.objects.defer("tsv"), user), "start", company_id, employee_id, start, end
        )
        for row in qs.filter(tsv=query).annotate(snippet=_headline(query)).order_by("-start", "-pk")[:limit]:
            hits.append(
                SearchHit("keys", row.pk, row.employee_id, row.session_id, row.start, row.snippet, row.app, row.title)
            )

    hits.sort(key=lambda h: (h.at, h.pk), reverse=True)
    hits = hits[:limit]
    points = [(hit.session_id, hit.at) for hit in hits]
    for hit, shot_pk, (segment_pk, offset) in zip(hits, nearest_screenshots(points), videos_at(points), strict=True):
        hit.screenshot_id = shot_pk
        hit.video_segment_id, hit.video_offset_s = segment_pk, offset
    return hits
