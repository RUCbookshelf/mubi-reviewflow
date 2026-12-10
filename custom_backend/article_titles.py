"""决定列表给每条决定配的标题：只从文献表读文献键和标题两列。

原来为了取标题，把全部文献（连原始 JSON）读出来、逐条解析成对象，十万条时要好几秒。
这里按导入顺序只取这两列：重复的文献也取（后来才被标成重复的决定也要带着标题），
没有标题的当作空字符串——和原来的读法给出同一张表。
"""
from __future__ import annotations

from contextlib import closing

from coscreen import db as db_mod

_TITLES = "SELECT zotero_key,title FROM articles ORDER BY import_order,zotero_key"


def article_titles(db) -> dict[str, str]:
    """{文献键: 标题}，全部文献（重复的也在），按导入顺序读。"""
    titles: dict[str, str] = {}
    with closing(db_mod._connect(db)) as conn:
        for key, title in conn.execute(_TITLES):
            titles[key] = title or ""
    return titles
