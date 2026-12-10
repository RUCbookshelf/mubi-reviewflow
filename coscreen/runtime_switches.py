"""让保存和排序不随文献库变慢的几项改动各自的开关。

每个开关在模块首次导入时读一次环境变量 ``REVIEWFLOW_<名称>``，值为 ``off``
才关闭，其余一律开启。``REVIEWFLOW_FAST_PATHS=off`` 一次关掉全部开关，每个
请求都走改动之前的路径。
"""
from __future__ import annotations

import os

_MASTER = "REVIEWFLOW_FAST_PATHS"


def _switch(name: str) -> bool:
    if os.environ.get(_MASTER, "").strip().lower() == "off":
        return False
    return os.environ.get(f"REVIEWFLOW_{name}", "").strip().lower() != "off"


#: 筛选类请求内共用数据库连接（coscreen.request_connections）。
SHARED_CONNECTIONS = _switch("SHARED_CONNECTIONS")
#: 建表自检、账本安装与完整核对、超长键迁移每个库文件只做一次（coscreen.db）。
LIBRARY_CHECK_ONCE = _switch("LIBRARY_CHECK_ONCE")
#: 保存前的来源范围检查只看这条文献自己的来源，不再逐个来源数全库
#: （custom_backend.review_workflow_api.WorkflowRuntime.writable_reason）。
SOURCE_SCOPE_FROM_ARTICLE = _switch("SOURCE_SCOPE_FROM_ARTICLE")
#: 进度只在决定表上数，总数按目录版本记住（coscreen.db.get_progress）。
PROGRESS_FROM_DECISIONS = _switch("PROGRESS_FROM_DECISIONS")
#: 封存表的结构核对在一段读取里每条连接只做一次
#: （coscreen.team_terminal_facts.layout_checked）。
SEAL_LAYOUT_CHECK_ONCE = _switch("SEAL_LAYOUT_CHECK_ONCE")
#: 读取计划里键多时把封存记录按阶段整段读出来再查表，不再逐个按键读
#: （custom_backend.team_keyed_inputs._read_collab_seals、_scan_holder_seals）。
SEAL_READS_IN_BULK = _switch("SEAL_READS_IN_BULK")
#: 团队任务的全队工作域算一次记住，这个任务写过了再重算；保存一个条目只更新
#: 这一条（custom_backend.team_progress.queue_stage_domains，写入的流水在
#: custom_backend.task_writes）。
TEAM_STATE_REMEMBERED = _switch("TEAM_STATE_REMEMBERED")
#: 团队任务按条目读成员的票时，一次调用只用一条语句取回全部要查的条目，不再
#: 每个条目一条语句（coscreen.team_vote_ledger.vote_snapshot_keys_on）。
VOTES_IN_ONE_STATEMENT = _switch("VOTES_IN_ONE_STATEMENT")
#: 一段团队读取里，同一批条目的规范记录只向属主库读一次，再次要同一批时直接
#: 用上一次的结果（custom_backend.team_screening_runtime.TeamReadScope.keyed_canonical_keys）。
CANONICAL_KEYS_ONCE_PER_SCOPE = _switch("CANONICAL_KEYS_ONCE_PER_SCOPE")
#: 筛选类请求里，任务在不在、路径的真实位置、任务的属主这些事查过一次就不再
#: 查第二遍（coscreen.request_memory）。
TASK_FACTS_ONCE_PER_REQUEST = _switch("TASK_FACTS_ONCE_PER_REQUEST")
#: 团队保存前的归属检查只读被保存的那几条文献自己的规范记录，不再把任务里
#: 全部文献的键读一遍（custom_backend.team_write_checks._require_canonical）。
CANONICAL_CHECK_FROM_ARTICLE = _switch("CANONICAL_CHECK_FROM_ARTICLE")
#: 排序模式的重排在后台算、按版本记住；重排的请求立即返回上一次算好的顺序
#: （custom_backend.ranking_jobs）。关掉：请求里现算，等算完才返回。
RANKING_IN_BACKGROUND = _switch("RANKING_IN_BACKGROUND")
#: 排序用按文本记住的分词结果和整批运算来重排，不再每次把全部文献重新分词
#: （coscreen.al.rank_from_counts、coscreen.al.kept_words）；结果与现算逐位相同。
RANKING_FROM_KEPT_WORDS = _switch("RANKING_FROM_KEPT_WORDS")
