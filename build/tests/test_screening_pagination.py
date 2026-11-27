import pytest

from custom_backend.screening_pagination import ExpiredCursor, paginate_projection


def test_quick_search_boolean_groups_doi_presence_and_ranked_previous_page():
    rows = [
        {'key': 'a', 'title': 'Classroom study', 'abstract': 'Piano intervention', 'doi': '10.example/a'},
        {'key': 'b', 'title': 'Classroom study', 'abstract': 'Violin intervention', 'doi': '10.example/b'},
        {'key': 'c', 'title': 'Classroom study', 'abstract': 'Piano pilot only', 'doi': '10.example/c'},
        {'key': 'd', 'title': 'Outdoor study', 'abstract': 'Piano intervention', 'doi': '10.example/d'},
        {'key': 'e', 'title': 'Classroom study', 'abstract': 'Piano intervention', 'doi': None},
    ]
    opts = dict(scope_identity=['t', 1], policy_version=2, page_size=1, text='classroom',
                positive=['piano', 'violin'], negative=['pilot'], filters={'doi_presence': ['present']},
                ranked_keys=['outside-scope', 'b', 'a'])
    first = paginate_projection(rows, **opts)
    assert first['total_matched'] == 2
    assert first['facets']['doi_presence']['values'] == [
        {'value': 'present', 'count': 4}, {'value': 'missing', 'count': 1}]
    assert first['items'][0]['key'] == 'b'
    second = paginate_projection(rows, cursor=first['next_cursor'], **opts)
    assert (second['offset'], second['items'][0]['key']) == (1, 'a')
    assert paginate_projection(rows, cursor=second['previous_cursor'], **opts)['items'] == first['items']
    with pytest.raises(ExpiredCursor):
        paginate_projection(rows, cursor=first['next_cursor'], **{**opts, 'text': 'outdoor'})


def test_full_scope_facets_paging_anchor_and_cursor_staleness():
    rows = [{'key': str(i), 'title': 'topic', 'abstract': 'private text',
             'raw_json': 'private', 'year': 2020 if i % 2 else 2021,
             'authors': ['Li']} for i in range(125)]
    kwargs = dict(scope_identity={'task': 't', 'user': 1, 'stage': 'screen'},
                  policy_version=1, filters={'year': [2020]}, page_size=20)
    first = paginate_projection(rows, **kwargs)
    assert (first['total_scope'], first['total_matched']) == (125, 62)
    assert sum(x['count'] for x in first['facets']['year']['values']) == 125
    assert 'abstract' not in first['items'][0] and 'raw_json' not in first['items'][0]
    seen = [item['key'] for item in first['items']]
    cursor = first['next_cursor']
    while cursor:
        page = paginate_projection(rows, cursor=cursor, **kwargs)
        seen.extend(item['key'] for item in page['items'])
        cursor = page['next_cursor']
    assert len(seen) == len(set(seen)) == 62
    assert paginate_projection(rows, anchor_key='41', **kwargs)['items'][0]['key'] == '41'
    assert paginate_projection(rows, anchor_key='42', **kwargs)['anchor_state'] == 'filtered_out'
    assert paginate_projection(rows, anchor_key='absent', **kwargs)['anchor_state'] == 'absent'
    with pytest.raises(ExpiredCursor):
        paginate_projection(rows[:-1], cursor=first['next_cursor'], **kwargs)
    with pytest.raises(ExpiredCursor):
        paginate_projection(rows, cursor='bogus', **kwargs)
    with pytest.raises(ExpiredCursor):
        paginate_projection(rows, cursor=first['next_cursor'], **{**kwargs, 'policy_version': 2})


def test_facet_search_reaches_values_beyond_display_limit():
    rows = [{'key': str(i), 'authors': [f'Person {i:03d}']} for i in range(150)]
    base = dict(scope_identity=['task', 1, 'screen'], policy_version=1)
    initial = paginate_projection(rows, **base)
    assert initial['facets']['authors']['truncated'] is True
    filtered = paginate_projection(rows, **base, facet_query={'authors': 'PERSON 149'},
                                   filters={'authors': ['Person 149']})
    assert filtered['total_matched'] == 1
    assert filtered['facets']['authors']['values'] == [{'value': 'Person 149', 'count': 1}]
