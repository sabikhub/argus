import pytest

from dashboard.services.csv_export import BOM, csv_response, csv_rows, safe_cell


@pytest.mark.parametrize("text", ["=1+1", "+1", "-1", "@SUM(A1)", "\tcmd", "\rcmd"])
def test_cells_that_spreadsheets_would_run_get_a_quote_in_front(text):
    assert safe_cell(text) == "'" + text


def test_plain_text_numbers_and_empty_cells_are_kept():
    assert safe_cell("chrome.exe") == "chrome.exe"
    assert safe_cell("রহিম") == "রহিম"
    assert safe_cell(-5) == -5 and safe_cell(1.25) == 1.25
    assert safe_cell(None) == ""
    assert safe_cell("a=b") == "a=b"


def test_rows_start_with_a_bom_and_quote_every_cell():
    lines = list(csv_rows(["Name", "Note"], [["Rahim", "a, b"], ["=HYPERLINK(\"x\")", "two\nlines"], [None, 1.5]]))
    assert lines[0] == BOM + '"Name","Note"\r\n'
    assert lines[1] == '"Rahim","a, b"\r\n'
    assert lines[2] == "\"'=HYPERLINK(\"\"x\"\")\",\"two\nlines\"\r\n"
    assert lines[3] == '"","1.5"\r\n'


def test_response_streams_utf8_with_bom_as_an_attachment():
    response = csv_response("argus-test.csv", ["Name"], [["রহিম"]])
    assert response.streaming
    assert response["Content-Type"] == "text/csv; charset=utf-8"
    assert response["Content-Disposition"] == 'attachment; filename="argus-test.csv"'
    body = b"".join(response.streaming_content)
    assert body.startswith(b'\xef\xbb\xbf"Name"\r\n')
    assert body.decode("utf-8-sig") == '"Name"\r\n"রহিম"\r\n'
