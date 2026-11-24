from contextlib import closing
from pathlib import Path
import io
import sqlite3
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from docx import Document

from coscreen import appraisal, db, review_analysis as analysis
from coscreen.models import Article
from custom_backend import tables_api as tables


@pytest.fixture
def fixture(tmp_path):
    path = tmp_path / 'owner.db'
    db.init_db(path)
    db.upsert_articles(path, [Article(zotero_key='A', title='First'),
                              Article(zotero_key='B', title='Second')], [])
    analysis.save_study(path, 'S', 'One study', ['A', 'B'])
    analysis.save_effect(path, 'S', 'C', 'O', 'T', 'MD', 0.5, 0.2, 'A')
    return SimpleNamespace(dir=tmp_path, db_files=[path], db=path)


def record(path, key, overall):
    with closing(sqlite3.connect(path)) as conn:
        appraisal.ensure_appraisal_storage(conn)
        appraisal.save_record(conn, key, 'rob2', responses={}, comments={},
                              variant=None, overall=overall)
        conn.commit()


def render(fixture, judgments=None):
    return tables._sof_rows(fixture.db, fixture, tables.SofIn(rob_tool='rob2'), judgments)


def test_related_report_not_adopted_and_gradeability_distinct(fixture):
    record(fixture.db, 'B', {'mode':'rob2_domains', 'judgement':'high'})
    rows, _, _ = render(fixture)
    row = rows[0]
    related = row['detail']['rob']['related_reports']
    assert related == {'status':'present', 'has_gradable_record':True,
                       'has_ungradable_record':False, 'incomplete':False}
    assert row['detail']['rob']['counts'] == {}
    assert row['detail']['rob']['n_rated'] == 0
    assert row['cells']['rob'] == ''
    assert any('关联报告有评价记录' in note and '未自动纳入' in note for note in row['footnotes'])
    record(fixture.db, 'B', {})
    row = render(fixture)[0][0]
    assert row['detail']['rob']['related_reports']['has_ungradable_record'] is True
    assert row['detail']['rob']['related_reports']['has_gradable_record'] is False
    assert any('不能转换为风险档位' in note for note in row['footnotes'])


def test_other_report_flag_even_when_source_rated_and_no_selected_variant(fixture):
    record(fixture.db, 'A', {'mode':'rob2_domains', 'judgement':'low'})
    record(fixture.db, 'B', {'mode':'rob2_domains', 'judgement':'high'})
    row = render(fixture)[0][0]
    assert row['detail']['rob']['counts'] == {'low':1}
    assert row['detail']['rob']['related_reports']['status'] == 'present'
    with closing(sqlite3.connect(fixture.db)) as conn:
        conn.execute('UPDATE review_effects SET selected=0')
        conn.commit()
    row = render(fixture)[0][0]
    assert row['detail']['rob']['related_reports']['status'] == 'present'
    assert any('未能确定已选效应来源' in n for n in row['footnotes'])


def test_no_other_report_and_unreadable_member_is_unknown(fixture):
    record(fixture.db, 'A', {'mode':'rob2_domains', 'judgement':'low'})
    assert render(fixture)[0][0]['detail']['rob']['related_reports']['status'] == 'none'
    damaged = fixture.dir / 'peer.db'
    damaged.write_bytes(b'not a database')
    fixture.db_files.append(damaged)
    row = render(fixture)[0][0]
    assert row['detail']['rob']['related_reports']['status'] == 'unknown'
    assert any('未能完整读取' in n for n in row['footnotes'])


def test_judgment_preserves_warning_and_csv_docx_exports(fixture):
    record(fixture.db, 'B', {'mode':'rob2_domains', 'judgement':'high'})
    judgment = {'components':dict.fromkeys(('rob','inconsistency','imprecision','publication_bias'), 'none'),
                'overall':'high', 'source':'manual'}
    rows, notes, _ = render(fixture, {('C','O','T','MD'):judgment})
    warning = next(n for n in rows[0]['footnotes'] if '关联报告有评价记录' in n)
    all_notes = notes + rows[0]['footnotes']
    assert warning in tables._sof_csv(rows, all_notes).decode('utf-8-sig')
    document = Document(io.BytesIO(tables._sof_docx(rows, all_notes)))
    assert warning in [paragraph.text for paragraph in document.paragraphs]
    assert rows[0]['cells']['rob'].endswith('（已判定）')


def test_http_permission_and_no_tool(fixture):
    record(fixture.db, 'B', {'mode':'rob2_domains', 'judgement':'high'})
    app = FastAPI()
    def user():
        return {'username':'owner', 'user_id':1}
    def deny(_task, _user):
        raise HTTPException(403, 'denied')
    tables.register_tables_routes(app, user, lambda _:fixture, lambda *_: True,
                                  lambda *_args, **_kwargs:fixture.db, 'unavailable',
                                  arbitration_read_store=deny)
    with TestClient(app) as client:
        url = '/api/tasks/test/tables/sof?detail=1'
        denied = client.post(url, json={'rob_tool':'rob2'})
        assert denied.status_code == 403
        assert '关联报告' not in denied.text
        allowed = client.post(url, json={})
        assert allowed.status_code == 200
        assert 'related_reports' not in allowed.text


def test_multiple_raters_ungradable_and_gradable_are_both_reported(fixture):
    record(fixture.db, 'B', {'mode':'rob2_domains', 'judgement':'high'})
    peer = fixture.dir / 'peer.db'
    with closing(sqlite3.connect(peer)) as conn:
        appraisal.ensure_appraisal_storage(conn)
        appraisal.save_record(conn, 'B', 'rob2', responses={}, comments={},
                              variant=None, overall={})
        conn.commit()
    fixture.db_files.append(peer)
    related = render(fixture)[0][0]['detail']['rob']['related_reports']
    assert related['has_gradable_record'] is True
    assert related['has_ungradable_record'] is True


def test_authorized_http_detail_csv_and_docx(fixture):
    record(fixture.db, 'B', {'mode':'rob2_domains', 'judgement':'high'})
    app = FastAPI()
    def user():
        return {'username':'owner', 'user_id':1}
    tables.register_tables_routes(app, user, lambda _:fixture, lambda *_: True,
                                  lambda *_args, **_kwargs:fixture.db, 'unavailable',
                                  arbitration_read_store=lambda *_: None)
    with TestClient(app) as client:
        url = '/api/tasks/test/tables/sof'
        detail = client.post(url + '?detail=1', json={'rob_tool':'rob2'})
        assert detail.status_code == 200, detail.text
        payload = detail.json()
        related = payload['rows'][0]['detail']['rob']['related_reports']
        assert related['status'] == 'present'
        assert set(related) == {'status','has_gradable_record','has_ungradable_record','incomplete'}
        assert any('关联报告有评价记录' in n for n in payload['footnotes'])
        csv = client.post(url, json={'rob_tool':'rob2','format':'csv'})
        assert csv.status_code == 200
        assert '关联报告有评价记录' in csv.content.decode('utf-8-sig')
        docx = client.post(url, json={'rob_tool':'rob2','format':'docx'})
        assert docx.status_code == 200
        assert any('关联报告有评价记录' in p.text for p in Document(io.BytesIO(docx.content)).paragraphs)
