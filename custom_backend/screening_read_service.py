"""Read-only screening domain construction; no queue synchronization or writes."""
from __future__ import annotations

from contextlib import contextmanager

from fastapi import HTTPException
from coscreen import review_workflow as store


@contextmanager
def authorized_queue_projection(runtime, task_id, user, stage, source_id=None):
    """Yield the existing queue domain under the task's read guard.

    This is an internal work in progress, not an HTTP endpoint. Team results
    stay inside protected_keyed_read_scope; callers must finish reads before
    exiting. No catalog sync, queue-order hook, or random journal writer runs.
    """
    if stage not in ('screen', 'fulltext'):
        raise ValueError('Unsupported screening stage')
    info = runtime.task_lookup(task_id)
    with runtime.lock(info.task_id):
        ctx = runtime.readonly_context(info.task_id, user)
        def load_scope():
            rows, _ = runtime.eligible(ctx, 'screen')
            sources = store.sources(ctx.owner_db)
            allowed = set(runtime.allowed_sources(ctx, stage))
            if source_id is not None:
                if source_id not in {source['id'] for source in sources}:
                    raise HTTPException(400, 'Unknown source ID.')
                allowed &= {source_id}
            links = store.source_links(ctx.owner_db)
            return [row for row in rows if set(links.get(row['zotero_key']) or
                                              {store.UNASSIGNED}) & allowed]

        rows = load_scope()
        if ctx.task_kind != 'team':
            if stage == 'fulltext':
                screen = runtime.saved_rows(ctx.actor_db, 'screen')
                rows = [row for row in rows if screen.get(row['zotero_key'], {}).get('decision') == 'include']
            yield ctx, rows, None
            return
        if not rows:
            yield ctx, [], None
            return
        from coscreen.team_flow_types import TeamOperation
        from custom_backend.team_keyed_reads import protected_keyed_read_scope
        from custom_backend.team_screening_runtime import team_chain_view

        keys = tuple(row['zotero_key'] for row in rows)
        with protected_keyed_read_scope(runtime, info, dict(user),
                operation=TeamOperation(name='work_items_read', stage=stage),
                item_keys=keys) as scope:
            ctx.team_read_scope = scope
            try:
                # Recheck source and lifecycle scope after acquiring the team
                # barrier. Never widen a precomputed keyed plan silently.
                rows = load_scope()
                if not {row['zotero_key'] for row in rows}.issubset(keys):
                    raise HTTPException(409, 'Screening scope changed; retry.')
                canonical = set(scope.canonical_keys())
                rows = [row for row in rows if row['zotero_key'] in canonical]
                if stage == 'fulltext':
                    view = team_chain_view(scope, 'stage2', item_keys=keys)
                    if view.issues:
                        raise HTTPException(503, 'Team screening eligibility is unavailable; retry.')
                    rows = [row for row in rows if view.chain.get(row['zotero_key']) is not None
                            and view.chain[row['zotero_key']].cleared is True]
                yield ctx, rows, scope
            finally:
                ctx.team_read_scope = None
