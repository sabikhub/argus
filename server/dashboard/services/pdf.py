"""PDF reports with WeasyPrint.

The HTML is our own template with inline CSS. Any URL in it (an image, a stylesheet) is refused, so a value
that ended up in the HTML can never make the server fetch a URL or read a local file.
"""


def _refuse(url, *args, **kwargs):
    raise ValueError(f"PDF reports load nothing from outside the document ({url!r})")


def html_to_pdf(html):
    # Imported here: loading pango takes a moment, and only exports need it.
    from weasyprint import HTML

    return HTML(string=html, base_url=None, url_fetcher=_refuse).write_pdf()
