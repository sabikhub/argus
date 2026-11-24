"""Keystrokes tab: one employee's typed text for a day, in runs of the same window."""
from dataclasses import dataclass, field

from monitoring.search import web_query

MAX_BLOCKS = 2000


@dataclass
class WindowGroup:
    """Consecutive blocks typed into one window. Times come from the blocks."""

    app: str
    title: str
    url: str
    blocks: list = field(default_factory=list)

    @property
    def start(self):
        return self.blocks[0].start

    @property
    def end(self):
        return max(b.end for b in self.blocks)


def group_by_window(blocks):
    """Consecutive blocks with the same (app, title, url) form one group. Keeps the blocks' order."""
    groups = []
    for block in blocks:
        key = (block.app, block.title, block.url)
        if not groups or (groups[-1].app, groups[-1].title, groups[-1].url) != key:
            groups.append(WindowGroup(*key))
        groups[-1].blocks.append(block)
    return groups


def day_blocks(blocks, start, end, q=""):
    """(blocks that start in [start, end), oldest first, at most MAX_BLOCKS; whether more matched).

    `blocks` must already be scoped and filtered to the employee. `q` uses the Search page's syntax.
    """
    qs = blocks.defer("tsv").filter(start__gte=start, start__lt=end)
    q = (q or "").strip()
    if q:
        qs = qs.filter(tsv=web_query(q))
    rows = list(qs.order_by("start", "pk")[: MAX_BLOCKS + 1])
    return rows[:MAX_BLOCKS], len(rows) > MAX_BLOCKS
