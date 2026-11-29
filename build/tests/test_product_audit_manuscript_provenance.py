import io
from docx import Document
from coscreen import manuscript_builder as mb


def data(identified, duplicates, other, complete):
    return {'prisma':{'identified':identified,'duplicates_removed':0,
                      'verified_duplicates_removed':duplicates,
                      'identification_complete':complete,'identified_other':other,
                      'personal_decisions':True,'screening_incomplete':True,
                      'records_screened':0,'records_excluded':0,'records_included':0,
                      'stage2_assessed':0,'stage2_included':0}}


def test_unknown_provenance_does_not_render_zero():
    d=data(None,None,None,False)
    methods=mb._section_methods_screening(d)['paragraphs'][0]
    result=mb._section_results_flow(d)
    assert 'require source confirmation' in methods
    assert 'Database searching identified 0' not in methods
    rows=dict(result['table']['rows'])
    assert rows['Database/register records identified']=='—'
    assert rows['Database/register duplicate records removed']=='—'
    assert rows['Other-source records identified']=='—'
    assert 'Screening summary (identification pathways omitted)' in result['figure']['svg']
    assert 'Database/register records identified' not in result['figure']['svg']


def test_verified_zero_is_not_unknown_and_mixed_source_is_explicit():
    d=data(0,0,1,True)
    methods=mb._section_methods_screening(d)['paragraphs'][0]
    assert 'identified 0 records' in methods
    assert '0 database/register duplicate' in methods
    assert 'Other sources identified 1 records' in methods
    result=mb._section_results_flow(d)
    assert dict(result['table']['rows'])['Database/register records identified']==0
    assert 'Screening summary (identification pathways omitted)' in result['figure']['svg']
    assert 'Database/register records identified' not in result['figure']['svg']


def test_all_renderers_keep_unknown_and_scope_notice():
    m=mb.build_manuscript(data(None,None,None,False),sections=['methods_screening','results_flow'],include_figures=False)
    for rendered in (mb.render_markdown(m),mb.render_latex(m)):
        assert 'require source confirmation' in rendered
        assert "current reviewer" in rendered
        assert '—' in rendered
    doc=Document(io.BytesIO(mb.render_docx(m)))
    text='\n'.join(p.text for p in doc.paragraphs)
    cells=[cell.text for table in doc.tables for row in table.rows for cell in row.cells]
    assert 'require source confirmation' in text
    assert "current reviewer" in text
    assert '—' in cells


def test_owner_provenance_with_separate_reviewer_decisions(tmp_path, monkeypatch):
    from contextlib import closing
    from coscreen import db, review_workflow as wf, import_sources, review_imports
    from coscreen.models import Article
    from coscreen.tasks import TaskInfo
    import custom_backend.main as backend
    monkeypatch.setattr(backend, '_server_mode', lambda: False)
    owner, reviewer = tmp_path/'owner.db', tmp_path/'reviewer.db'
    for p in (owner,reviewer):
        db.init_db(p)
        db.upsert_articles(p,[Article(zotero_key='K1',title='Study')],[])
    wf.migrate(owner)
    import_sources.migrate(owner)
    review_imports.migrate(owner)
    with closing(wf.connect(owner)) as conn, conn:
        for source in ('s1','s2'):
            conn.execute('INSERT INTO workflow_sources(id,name,normalized_name,active,created_at) VALUES(?,?,?,?,?)',(source,source,source,1,'now'))
            conn.execute('INSERT INTO workflow_source_details(source_id,identification,source_type,provider,suggestion,evidence_json,identity) VALUES(?,?,?,?,?,?,?)',(source,'db','database','','','{}',''))
            conn.execute('INSERT INTO workflow_source_records(id,source_id,digest,row_index,filename,original_json,article_json,incoming_key,staged_key,canonical_key,outcome,state,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',(source,source,source,0,source+'.ris','{}','{}','K1','K1','K1','accepted','active','now'))
    db.save_decision(reviewer,'K1','include')
    monkeypatch.setattr(backend.collaboration_mod,'get_owner',lambda *_args, **_kwargs:{'owner_username':'owner'})
    info=TaskInfo(task_id='t',dir=tmp_path,display_name='t',screeners=['owner','reviewer'])
    p=backend._collect_manuscript_data(info,{'username':'reviewer'},'fixed','normal')['prisma']
    assert p['identified']==2 and p['verified_duplicates_removed']==1
    assert p['records_screened']==1 and p['personal_decisions']


def test_pending_title_makes_screening_provisional_even_if_queues_empty(tmp_path, monkeypatch):
    from contextlib import closing
    from coscreen import db, fulltext, review_workflow as wf, import_sources, review_imports
    from coscreen.models import Article
    from coscreen.tasks import TaskInfo
    import custom_backend.main as backend
    monkeypatch.setattr(backend, '_server_mode', lambda: False)
    p=tmp_path/'alice.db'
    db.init_db(p)
    db.upsert_articles(p,[Article(zotero_key='A',title='Same'),Article(zotero_key='B',title='Same')],[],title_review_groups=[{'normalized_title':'same','members':[{'zotero_key':'A','imported_in_batch':False},{'zotero_key':'B','imported_in_batch':True}]}])
    wf.migrate(p); import_sources.migrate(p); review_imports.migrate(p)
    with closing(wf.connect(p)) as conn, conn:
        conn.execute('INSERT INTO workflow_sources(id,name,normalized_name,active,created_at) VALUES(?,?,?,?,?)',('s','s','s',1,'now'))
        conn.execute('INSERT INTO workflow_source_details(source_id,identification,source_type,provider,suggestion,evidence_json,identity) VALUES(?,?,?,?,?,?,?)',('s','db','database','','','{}',''))
        for i,key in enumerate(('A','B')):
            conn.execute('INSERT INTO workflow_source_records(id,source_id,digest,row_index,filename,original_json,article_json,incoming_key,staged_key,canonical_key,outcome,state,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',(key,'s','d',i,'s.ris','{}','{}',key,key,key,'accepted','active','now'))
    db.save_decision(p,'A','include'); fulltext.save_stage2(p,'A','include')
    assert db.get_progress(p)['remaining']==0 and fulltext.get_stage2_progress(p)['remaining']==0
    info=TaskInfo(task_id='t',dir=tmp_path,display_name='t',screeners=['alice'])
    result=backend._collect_manuscript_data(info,{'username':'alice'},'fixed','normal')['prisma']
    assert result['screening_incomplete'] is True
    assert result['verified_duplicates_removed']==0


def test_unreadable_provenance_returns_503(tmp_path):
    from fastapi import HTTPException
    import pytest
    from custom_backend.prisma_task_metrics import identification_provenance
    broken=tmp_path/'broken.db'
    broken.write_bytes(b'not a database')
    with pytest.raises(HTTPException) as error:
        identification_provenance(broken)
    assert error.value.status_code==503


def test_legacy_builder_keeps_original_full_diagram():
    counts={'identified':4,'duplicates_removed':1,'records_screened':3,
            'records_excluded':2,'records_included':1,'stage2_assessed':None}
    svg=mb.prisma_flow_svg(counts)
    assert 'PRISMA 2020 study flow' in svg
    assert 'Records after duplicates removed' in svg


def test_screening_only_figure_export_preserves_scope():
    import base64, re
    d=data(None,None,None,False)
    m=mb.build_manuscript(d,sections=['results_flow'],include_figures=True)
    md=mb.render_markdown(m)
    encoded=re.search(r'data:image/svg\+xml;base64,([^\"]+)',md).group(1)
    svg=base64.b64decode(encoded).decode('utf-8')
    assert 'Screening summary (identification pathways omitted)' in svg
    assert 'Database/register records identified' not in svg
    assert 'Screening summary diagram' in mb.render_latex(m)
    doc=Document(io.BytesIO(mb.render_docx(m)))
    assert doc.inline_shapes or any('could not be embedded' in p.text for p in doc.paragraphs)
    assert any('identification pathways are not shown' in p.text for p in doc.paragraphs)
