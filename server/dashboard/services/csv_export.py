"""Streaming CSV for Excel.

- UTF-8 with a byte-order mark, so Excel opens Bangla names correctly.
- Every text cell is made safe against formula injection: app names, window titles and audit details can
  come from a monitored PC or another user, and a spreadsheet runs a cell that starts with = + - @ or a
  tab/CR as a formula. Such cells get a leading apostrophe. Numbers are written as numbers.
- Every cell is quoted (csv.QUOTE_ALL), so no cell's own content decides where a field starts or ends.
"""
import csv

from django.http import StreamingHttpResponse

BOM = "﻿"
FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def safe_cell(value):
    if value is None:
        return ""
    if isinstance(value, (int, float)):
        return value
    text = str(value)
    return "'" + text if text.startswith(FORMULA_PREFIXES) else text


class _Echo:
    """A file-like object whose write() returns the line, so csv.writer can feed a generator."""

    def write(self, value):
        return value


def csv_rows(header, rows):
    """CSV lines as strings: the BOM and the header first, then one line per row."""
    writer = csv.writer(_Echo(), quoting=csv.QUOTE_ALL)
    yield BOM + writer.writerow([safe_cell(cell) for cell in header])
    for row in rows:
        yield writer.writerow([safe_cell(cell) for cell in row])


def csv_response(filename, header, rows):
    """A streamed download. `rows` may be any iterable, including a generator over a queryset."""
    response = StreamingHttpResponse(csv_rows(header, rows), content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response
