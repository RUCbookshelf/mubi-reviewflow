import pytest

from custom_backend.screening_filter_logic import matches, validate_terms
from custom_backend.screening_pagination import paginate_projection


def test_empty_author_list_is_counted_and_filterable_as_missing():
    rows = [{'key': 'missing', 'authors': []}, {'key': 'named', 'authors': ['Chen']}]
    result = paginate_projection(rows, scope_identity=['test'], policy_version=1,
                                 filters={'authors': ['']})
    assert result['facets']['authors']['values'] == [
        {'value': '', 'count': 1}, {'value': 'Chen', 'count': 1}]
    assert result['total_matched'] == 1
    assert [row['key'] for row in result['items']] == ['missing']


def test_unicode_words_phrases_and_group_boolean_logic():
    rows = [
        {'title': 'Ａ learning study', 'abstract': 'self regulation improves',
         'year': 2020, 'authors': ['Chen', 'Li'], 'source': ['A', 'B']},
        {'title': 'Deep learning', 'abstract': 'regulation',
         'year': 2021, 'authors': ['Chen'], 'source': ['A']},
        {'title': 'Unlearning', 'abstract': 'self regulation',
         'year': 2020, 'authors': ['Li'], 'source': ['A']},
    ]
    positive = validate_terms(['learning', 'unrelated'])
    negative = validate_terms(['deep learning'])
    filters = {'year': [2020, 2021], 'authors': ['li'], 'source': ['B']}
    assert [i for i, row in enumerate(rows)
            if matches(row, positive=positive, negative=negative, filters=filters)] == [0]
    assert not matches({'title': 'self', 'abstract': 'regulation'},
                       positive=validate_terms(['self regulation']), negative=[], filters={})
    assert not matches({'title': 'unlearning'}, positive=validate_terms(['learning']),
                       negative=[], filters={})
    assert not matches({'source': ['Alpha', 'Beta']},
                       positive=validate_terms(['alpha beta']), negative=[], filters={})
    assert matches({'title': '第二语言自我调节研究'}, positive=validate_terms(['自我调节']),
                   negative=[], filters={})


def test_validate_keyword_bounds_and_unknown_filter():
    with pytest.raises(ValueError):
        validate_terms(['x'] * 21)
    with pytest.raises(ValueError):
        validate_terms(['x' * 121])
    with pytest.raises(ValueError):
        matches({}, positive=[], negative=[], filters={'unknown': ['x']})
