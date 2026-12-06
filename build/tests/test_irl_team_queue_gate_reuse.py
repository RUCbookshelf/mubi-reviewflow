"""The team queue reuses gate facts while retaining per-key decisions."""
from types import SimpleNamespace
from unittest.mock import Mock, patch

from coscreen import review_workflow as store
from coscreen import team_history_guard
from custom_backend import review_workflow_api as workflow
from custom_backend import team_screening_runtime as screening


def test_request_gate_reuse_matches_single_key_and_bounds_reads():
    keys = ["open", "completed", "history", "chain_issue", "open_issue", "outside", "missing"]
    canonical = tuple(key for key in keys if key != "missing")
    scope = SimpleNamespace(canonical_keys=Mock(return_value=canonical), task_id="task",
                            collab_connection=Mock(return_value=object()))
    ctx = SimpleNamespace(info=SimpleNamespace(degraded=False), owner_db="owner.db")
    # The full-text gate also asks which reports are recorded as not retrieved.
    runtime = SimpleNamespace(allowed_sources=Mock(return_value=["allowed"]),
                              _not_retrieved=Mock(return_value=frozenset()))
    links = {key: {"allowed"} for key in canonical}
    links["outside"] = {"other"}
    chain = SimpleNamespace(issues={"chain_issue": SimpleNamespace(reason="chain_error")},
                            chain={key: SimpleNamespace(cleared=True) for key in canonical})
    opened = SimpleNamespace(issues={"open_issue": SimpleNamespace(reason="open_error")},
                             completion={"completed": object()})
    gate = workflow.WorkflowRuntime._team_gate_reason
    state = {"stages": {"fulltext": {"mode": "all"}}}
    with patch.object(store, "settings", return_value=state) as settings, \
         patch.object(store, "source_links", return_value=links) as source_links, \
         patch.object(screening, "team_chain_view", return_value=chain) as chain_view, \
         patch.object(screening, "team_stage_view", return_value=opened) as stage_view, \
         patch.object(team_history_guard, "adjudicated_history_keys_on",
                      return_value=frozenset({"history"})) as history:
        expected = {key: gate(runtime, ctx, scope, "fulltext", key) for key in keys}
        assert expected == {"open": None, "completed": "stage_completed_read_only",
                            "history": "stage_completed_read_only", "chain_issue": "chain_error",
                            "open_issue": "open_error", "outside": "article_outside_scope",
                            "missing": "article_not_eligible"}
        for item in (settings, source_links, chain_view, stage_view, history,
                     scope.canonical_keys, runtime.allowed_sources, runtime._not_retrieved):
            item.reset_mock()
        facts = {"chain_view": chain, "open_view": opened}
        actual = {key: gate(runtime, ctx, scope, "fulltext", key, gate_facts=facts) for key in keys}
        assert actual == expected
        assert (settings.call_count, source_links.call_count, runtime.allowed_sources.call_count,
                history.call_count, scope.canonical_keys.call_count,
                runtime._not_retrieved.call_count) == (1, 1, 1, 1, 1, 1)
        assert chain_view.call_count == stage_view.call_count == 0


def test_reused_gate_preserves_early_failure_order():
    scope = SimpleNamespace(canonical_keys=Mock(return_value=("key",)))
    ctx = SimpleNamespace(info=SimpleNamespace(degraded=True), owner_db="owner.db")
    runtime = SimpleNamespace(allowed_sources=Mock())
    gate = workflow.WorkflowRuntime._team_gate_reason
    with patch.object(store, "settings", return_value={"stages": {"screen": {"mode": "paused"}}}) as settings, \
         patch.object(store, "source_links", side_effect=AssertionError("unexpected source read")):
        assert gate(runtime, ctx, scope, "screen", "key", gate_facts={}) == "task_read_only"
        assert not scope.canonical_keys.called and not settings.called
        ctx.info.degraded = False
        assert gate(runtime, ctx, scope, "screen", "missing", gate_facts={}) == "article_not_eligible"
        assert not settings.called
        assert gate(runtime, ctx, scope, "screen", "key", gate_facts={}) == "stage_paused"
