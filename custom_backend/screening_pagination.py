"""Deterministic paging over a previously authorized, ordered projection.

This module does not authorize reports or load metadata. Callers must remove
peer-private information before passing rows and must bind scope_identity to
the authenticated user, task, stage, source and order.
"""
from __future__ import annotations

import base64
import hashlib
import json
from collections import Counter

from custom_backend.screening_filter_logic import FILTER_FIELDS, facet_value, matches, normalized, validate_terms

_FACET_LIMIT = 100
_OUTPUT_FIELDS = frozenset(('key', 'zotero_key', 'title', 'authors', 'journal',
    'year', 'doi', 'item_type', 'source', 'language', 'keywords', 'status',
    'writable', 'reason', 'completed', 'position', 'attachment_state', 'retrieval_state',
    'abstract_state', 'can_screen', 'can_edit_retrieval', 'can_open_pdf',
    'decision', 'decision_counted'))


class ExpiredCursor(ValueError):
    pass


def _canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def _cursor(signature, offset):
    return base64.urlsafe_b64encode(_canonical({'v': 1, 's': signature, 'o': offset}).encode()).decode().rstrip('=')


def _offset(cursor, signature, total):
    try:
        if not isinstance(cursor, str) or len(cursor) > 1024:
            raise ValueError()
        value = json.loads(base64.b64decode(cursor + '=' * (-len(cursor) % 4), altchars=b'-_', validate=True))
        offset = value['o']
        if value['v'] != 1 or value['s'] != signature or type(offset) is not int or not 0 <= offset < total:
            raise ValueError()
        return offset
    except (ValueError, TypeError, KeyError, UnicodeError):
        raise ExpiredCursor('Cursor expired or invalid; restart the query.') from None


def paginate_projection(rows, *, scope_identity, policy_version, positive=None,
                        negative=None, filters=None, page_size=60,
                        cursor=None, anchor_key=None, facet_query=None, text='', ranked_keys=(),
                        tag_conditions=None, tag_marks=None, text_tag_keys=None):
    if not isinstance(page_size, int) or isinstance(page_size, bool) or not 1 <= page_size <= 100:
        raise ValueError('page_size must be between 1 and 100')
    if cursor and anchor_key:
        raise ValueError('Use cursor or anchor_key, not both.')
    positive = validate_terms(positive or [])
    negative = validate_terms(negative or [])
    filters = filters or {}
    facet_query = facet_query or {}
    if (not isinstance(facet_query, dict) or any(field not in FILTER_FIELDS or
            not isinstance(term, str) or len(term) > 120 for field, term in facet_query.items())):
        raise ValueError('Invalid facet search.')
    if not isinstance(filters, dict):
        raise ValueError('filters must be an object')
    for field, values in filters.items():
        if field not in FILTER_FIELDS or not isinstance(values, list):
            raise ValueError('Invalid filter group.')
        if any(not isinstance(value, (str, int)) or isinstance(value, bool) for value in values):
            raise ValueError('Invalid filter value.')
    keys = [row['key'] for row in rows]
    if len(set(keys)) != len(keys):
        raise ValueError('Projection contains duplicate keys.')
    text = normalized(text)
    keep_by_tags = None
    if tag_conditions:
        # 标签条件和别的筛选条件并列再取「且」；不带的请求一根手指都不多动。
        from custom_backend.article_tags_api import tag_filter_matches
        keep_by_tags = tag_filter_matches(tag_conditions, tag_marks)
    if text_tag_keys is None:
        matched = [row for row in rows if matches(row, positive=positive, negative=negative, filters=filters, text=text)
                   and (keep_by_tags is None or keep_by_tags(row['key']))]
    else:
        # 搜索的「或」里加了标签名这一边：字段含这段文字，或者打着某个名字含
        # 这段文字的标签（text_tag_keys 由调用方从定义和本人标记算好，这里不再
        # 读库）。筛选条件、positive / negative 仍旧各管各的：标签命中的行还得
        # 过得了它们；contains / omits 不比标签名。
        matched = [row for row in rows
                   if (matches(row, positive=positive, negative=negative, filters=filters, text=text)
                       or row['key'] in text_tag_keys)
                   and (keep_by_tags is None or keep_by_tags(row['key']))
                   and matches(row, positive=positive, negative=negative, filters=filters, text='')]
    if ranked_keys:
        ranks = {key: rank for rank, key in enumerate(ranked_keys)}
        matched.sort(key=lambda row: ranks.get(row['key'], len(ranked_keys)))
    signature_source = {'scope': scope_identity, 'policy': policy_version,
        'positive': positive, 'negative': negative, 'filters': filters, 'page_size': page_size,
        'text': text, 'ranked_keys': ranked_keys, 'rows': rows}
    if tag_conditions:
        # 游标签的签名里带上标签条件：翻页时换了条件签名就对不上，照旧 409。
        # 不带的请求签名和改动前一字不差（旧游标签照通用）。
        signature_source['tags'] = tag_conditions
    signature = hashlib.sha256(_canonical(signature_source).encode()).hexdigest()
    offset = _offset(cursor, signature, len(matched)) if cursor else 0
    anchor_state = None
    if anchor_key is not None:
        matched_keys = [row['key'] for row in matched]
        if anchor_key in matched_keys:
            offset = matched_keys.index(anchor_key) // page_size * page_size
            anchor_state = 'matched'
        else:
            anchor_state = 'filtered_out' if anchor_key in keys else 'absent'
    facets = {}
    for field in FILTER_FIELDS:
        counts = Counter()
        for row in rows:
            value = facet_value(row, field)
            values = value if isinstance(value, (list, tuple, set)) else [value]
            counts.update(set(str(v) if v is not None else '' for v in values))
        options = sorted(counts.items(), key=lambda entry: (-entry[1], entry[0]))
        if facet_query.get(field):
            term = normalized(facet_query[field])
            options = [entry for entry in options if term in normalized(entry[0])]
        facets[field] = {'values': [{'value': key, 'count': count}
                                    for key, count in options[:_FACET_LIMIT]],
                         'truncated': len(options) > _FACET_LIMIT}
    page = matched[offset:offset + page_size]
    next_offset = offset + len(page)
    return {'items': [{k: v for k, v in row.items() if k in _OUTPUT_FIELDS} for row in page],
            'total_scope': len(rows), 'total_matched': len(matched),
            'facets': facets, 'facet_basis': 'scope', 'facet_limit': _FACET_LIMIT,
            'facet_search': 'unicode_normalized_casefold_substring',
            'offset': offset, 'previous_cursor': _cursor(signature, max(0, offset - page_size)) if offset else None,
            'next_cursor': _cursor(signature, next_offset) if next_offset < len(matched) else None,
            'anchor_state': anchor_state, 'policy_version': policy_version}
