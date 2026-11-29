"""Selected-study coverage of the actual GRADE recommendation endpoint."""
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from coscreen import db, review_analysis as analysis
from coscreen.models import Article
from custom_backend import main


@pytest.fixture
def evidence(tmp_path, monkeypatch):
    path = tmp_path / 'study.db'
    db.init_db(path)
    db.upsert_articles(path, [Article(zotero_key=k, title=k) for k in 'ABCDE'], [])
    for study, reports in [('S1', ['A', 'E']), ('S2', ['B']), ('S3', ['C']), ('S4', ['D'])]:
        analysis.save_study(path, study, study, reports)
    analysis.save_effect(path, 'S1', 'C', 'O', 'T', 'MD', 0.5, 0.2, 'A')
    analysis.save_effect(path, 'S1', 'C', 'O', 'T', 'MD', 0.8, 0.2, 'E', append=True)
    analysis.save_effect(path, 'S2', 'C', 'O', 'T', 'MD', 0.3, 0.25, 'B')
    analysis.save_effect(path, 'S3', 'different', 'O', 'T', 'MD', 0.3, 0.25, 'C')
    monkeypatch.setattr(main, '_task_or_404',
                        lambda task_id: SimpleNamespace(task_id=task_id, dir=tmp_path))
    monkeypatch.setattr(main, '_screener_db', lambda *_args, **_kwargs: path)
    main.app.dependency_overrides[main.require_user] = lambda: {'username': 'reviewer'}
    try:
        with TestClient(main.app) as client:
            yield path, client
    finally:
        main.app.dependency_overrides.pop(main.require_user, None)


def record(path, study, report, judgement, *, framework='RoB 2', comparison='C', outcome='O', timepoint='T'):
    domains = {name: {'judgement': judgement, 'rationale': 'Evidence'}
               for name in analysis.ROB[framework][0]}
    analysis.save_rob(path, study, outcome, timepoint, framework, 'reviewer', domains,
                      judgement, report, comparison=comparison, overall_rationale='Evidence')


def suggestion(client):
    response = client.get('/api/tasks/example/analysis/grade/auto-suggest',
                          params={'comparison': 'C', 'outcome': 'O', 'timepoint': 'T', 'model': 'fixed'})
    assert response.status_code == 200, response.text
    return response.json()


def test_excluded_studies_do_not_change_selected_recommendation(evidence):
    path, client = evidence
    for study, report, judgement in [('S1', 'E', 'low'), ('S2', 'B', 'low'),
                                     ('S3', 'C', 'high'), ('S4', 'D', 'high')]:
        record(path, study, report, judgement)
    result = suggestion(client)
    risk = result['signal_sources']['rob']
    assert result['synthesis']['n_studies'] == 2
    assert result['downgrades']['rob'] == 'none'
    assert risk['rule'] == 'no_high_risk_studies'
    assert (risk['n_selected_studies'], risk['n_rated_studies'], risk['n_unrated_studies']) == (2, 2, 0)
    assert risk['coverage_complete'] is True


def test_partial_and_missing_coverage_are_explicit(evidence):
    path, client = evidence
    record(path, 'S3', 'C', 'high')
    missing = suggestion(client)
    risk = missing['signal_sources']['rob']
    assert risk['available'] is False
    assert (risk['n_rated_studies'], risk['n_selected_studies'], risk['n_unrated_studies']) == (0, 2, 2)
    assert missing['warnings']
    record(path, 'S1', 'A', 'high')
    partial = suggestion(client)
    risk = partial['signal_sources']['rob']
    assert risk['rule'] == 'majority_high_risk'
    assert risk['n_studies'] == 1
    assert (risk['n_rated_studies'], risk['n_selected_studies'], risk['n_unrated_studies']) == (1, 2, 1)
    assert risk['coverage_complete'] is False
    assert partial['warnings']


def test_recorded_unclear_preserves_existing_judgement_semantics(evidence):
    path, client = evidence
    record(path, 'S1', 'A', 'unclear', framework='QUADAS-2')
    record(path, 'S2', 'B', 'high', comparison='other')
    record(path, 'S2', 'B', 'high', outcome='other')
    record(path, 'S2', 'B', 'high', timepoint='other')
    result = suggestion(client)
    risk = result['signal_sources']['rob']
    assert risk['rule'] == 'no_high_risk_studies'
    assert (risk['n_rated_studies'], risk['n_selected_studies']) == (1, 2)
    assert risk['coverage_complete'] is False


def test_recorded_no_information_is_not_a_missing_assessment(evidence):
    path, client = evidence
    record(path, 'S1', 'A', 'no information', framework='ROBINS-I')
    record(path, 'S2', 'B', 'low')
    risk = suggestion(client)['signal_sources']['rob']
    assert risk['rule'] == 'no_high_risk_studies'
    assert (risk['n_rated_studies'], risk['n_selected_studies']) == (2, 2)
    assert risk['coverage_complete'] is True


def test_incompatible_selected_measures_are_rejected(evidence):
    path, client = evidence
    analysis.save_effect(path, 'S2', 'C', 'O', 'T', 'SMD', 0.3, 0.25, 'B')
    response = client.get('/api/tasks/example/analysis/grade/auto-suggest',
                          params={'comparison': 'C', 'outcome': 'O', 'timepoint': 'T', 'model': 'fixed'})
    assert response.status_code == 400


def test_risk_scope_follows_the_effects_actually_synthesized(evidence, monkeypatch):
    from contextlib import closing
    import sqlite3

    path, client = evidence
    record(path, 'S1', 'A', 'low')
    record(path, 'S2', 'B', 'high')
    record(path, 'S3', 'C', 'low')
    original = analysis.synthesize

    def synthesize_after_selection_change(*args, **kwargs):
        with closing(sqlite3.connect(path)) as conn, conn:
            conn.execute("UPDATE review_effects SET comparison='other' WHERE study_id='S2'")
            conn.execute("UPDATE review_effects SET comparison='C' WHERE study_id='S3'")
        return original(*args, **kwargs)

    monkeypatch.setattr(analysis, 'synthesize', synthesize_after_selection_change)
    result = suggestion(client)
    risk = result['signal_sources']['rob']
    assert result['synthesis']['n_studies'] == 2
    assert risk['rule'] == 'no_high_risk_studies'
    assert (risk['n_selected_studies'], risk['n_rated_studies']) == (2, 2)
