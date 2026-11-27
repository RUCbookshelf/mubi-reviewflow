"""Pure matching helpers for an already-authorized screening projection."""
from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping

SEARCH_FIELDS = ('title', 'abstract', 'authors', 'journal', 'year',
                 'item_type', 'doi', 'source')
FILTER_FIELDS = ('year', 'authors', 'journal', 'item_type', 'doi', 'doi_presence', 'source',
                 'language', 'keywords', 'status', 'exclusion_reason',
                 'attachment_state', 'retrieval_state', 'abstract_state')


def normalized(value) -> str:
    return ' '.join(unicodedata.normalize('NFKC', '' if value is None else str(value)).casefold().split())


def facet_value(row, field):
    if field == 'doi_presence':
        return 'present' if normalized(row.get('doi')) else 'missing'
    value = row.get(field)
    # An empty multi-value field is missing, just like a scalar None.
    return None if isinstance(value, (list, tuple, set)) and not value else value


def validate_terms(terms) -> list[str]:
    if not isinstance(terms, list) or len(terms) > 20:
        raise ValueError('Each keyword group must contain at most 20 terms.')
    if any(not isinstance(term, str) or len(term) > 120 or not normalized(term)
           for term in terms):
        raise ValueError('Each keyword must contain 1 to 120 characters.')
    return [normalized(term) for term in terms]


def _contains(field: str, term: str) -> bool:
    # A word must not match part of a longer word. Phrases stay within one field.
    # CJK scripts often do not use spaces to delimit words; allow substring
    # search for them instead of treating an entire sentence as one word.
    has_cjk = any('\u3400' <= c <= '\u9fff' or '\uf900' <= c <= '\ufaff'
                  or '\u3040' <= c <= '\u30ff' for c in term)
    if not has_cjk and re.fullmatch(r'\w+', term, flags=re.UNICODE):
        return re.search(r'(?<!\w)' + re.escape(term) + r'(?!\w)', field) is not None
    return term in field


def matches(row: Mapping, *, positive: list[str], negative: list[str],
            filters: Mapping[str, list], text: str = '') -> bool:
    """OR within groups, AND between groups. Input terms are prevalidated."""
    fields = []
    for field in SEARCH_FIELDS:
        value = row.get(field)
        values = value if isinstance(value, (list, tuple, set)) else (value,)
        fields.extend(normalized(item) for item in values)
    if text and not any(text in field for field in fields):
        return False
    if positive and not any(_contains(field, term) for term in positive for field in fields):
        return False
    if any(_contains(field, term) for term in negative for field in fields):
        return False
    for field, selected in filters.items():
        if field not in FILTER_FIELDS or not isinstance(selected, list):
            raise ValueError('Invalid filter group.')
        if not selected:
            continue
        raw = facet_value(row, field)
        values = raw if isinstance(raw, (list, tuple, set)) else [raw]
        values = {normalized(value) for value in values}
        if not values.intersection(normalized(value) for value in selected):
            return False
    return True
