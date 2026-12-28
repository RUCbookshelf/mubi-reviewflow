"""Transactional, personal Undo history for review decisions and coding saves."""
from __future__ import annotations

import hashlib
import json
import sqlite3
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from coscreen.research_trace import TraceContext

STAGES = ("screen", "fulltext", "coding")
SUBMISSION_EVIDENCE = 'coding_submission_evidence'
_DECISION_COLUMNS = ("decision", "exclusion_reason", "notes", "screened_at", "updated_at")
_TABLES = {"screen": "decisions", "fulltext": "stage2_decisions"}
# 每篇文章（task+actor+stage+zotero_key）保留的可撤销历史条数；更早条目置
# superseded（不删除，可追溯，但不再参与比较，也不再可能被恢复）。
#
# 【journal 容量与保留策略披露（U3-P5 复审 #24，2.1.4）】
# - 活动窗口：每篇文章每阶段最多 JOURNAL_RETAIN_PER_ARTICLE 条可撤销条目；
#   更早条目置 superseded=1（不参与比较/恢复/latest）。
# - superseded 与 undone 行**有意永久保留**（含完整 before/after_json）：
#   撤销 journal 同时是研究过程审计记录（trace_actions 依赖其历史链接），
#   产品选择"不删历史"，因此 coding journal 容量随保存次数线性增长
#   （复审实测：120 次保存约 2.4MB，其中 superseded 行约占 58%）。
# - 本模块不含任何针对 workspace_undo 表的 DELETE 语句；曾评估的"清理
#   开关（按文章裁剪 superseded 行）"默认关闭、未实装——删除历史属于产品
#   口径变更，需单独立项而非随修复引入。
JOURNAL_RETAIN_PER_ARTICLE = 50
# 维度定义的语义键集（与 coding_evidence.definition / trace_actions 的
# definition_keys 同口径）：布局列 section/position/created_at 不参与守卫比较。
_SEMANTIC_DEFINITION_COLUMNS = ('name', 'dtype', 'options_json', 'multi_select', 'unit', 'description')
_SEMANTIC_DEFINITION_SQL = (
    "SELECT name,dtype,options_json,multi_select,unit,description FROM coding_dimensions WHERE id=?")
# 撤销 journal 无法完整恢复时的明确拒绝文案（U3-P1）。
MISSING_EVIDENCE_FILE = '图片文件已不在当前数据目录，无法完整撤销。'
# 守卫失配且差异仅限字段说明（description）编辑时的区分文案（U3-P3 仲裁案 B，
# R6-U1/#21/#26）：description 仍属语义键集、其编辑仍阻断撤销——只把误导性的
# "下游已变更"细化为具体冲突字段，不改变语义键集、不改变阻断行为。
DESCRIPTION_CHANGED = '字段说明已变更，撤销不能覆盖较新的修改。'


def _ensure_journal_columns(conn: sqlite3.Connection) -> None:
    """旧库自愈：补齐 workspace_undo 的追加列（不重写既有行）。"""
    columns = {r[1] for r in conn.execute('PRAGMA table_info(workspace_undo)')}
    if 'request_id' not in columns:
        conn.execute('ALTER TABLE workspace_undo ADD COLUMN request_id TEXT')
    if 'superseded' not in columns:
        conn.execute('ALTER TABLE workspace_undo ADD COLUMN superseded INTEGER NOT NULL DEFAULT 0')


def begin_save(conn: sqlite3.Connection, *, prepared: bool = False) -> None:
    """Acquire the write lock before reading snapshots; join the caller's transaction.

    S2-A1 borrowed mode (``prepared=True``)：窗口已持 BEGIN IMMEDIATE 事务且
    prepare 阶段（旧签名）已建 journal 表/补列。本分支仅核验事务已在
    （编程违约 RuntimeError），不执行任何语句——无 BEGIN/CREATE/ALTER/
    ``_ensure_journal_columns``（写锁与 schema 均由窗口/prepare 负责，§2.2）。
    """
    if prepared:
        if not conn.in_transaction:
            raise RuntimeError("prepared=True requires an open transaction")
        return
    if not conn.in_transaction:
        conn.execute("BEGIN IMMEDIATE")
    conn.execute(
        "CREATE TABLE IF NOT EXISTS workspace_undo ("
        "id INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT NOT NULL, actor_id TEXT NOT NULL, "
        "stage TEXT NOT NULL, zotero_key TEXT NOT NULL, before_json TEXT NOT NULL, "
        "after_json TEXT NOT NULL, undone INTEGER NOT NULL DEFAULT 0)"
    )
    conn.execute("CREATE INDEX IF NOT EXISTS workspace_undo_latest "
                 "ON workspace_undo(task_id,actor_id,stage,undone,id)")
    _ensure_journal_columns(conn)


def _row(conn: sqlite3.Connection, table: str, key: str) -> list | None:
    # 历史快照的第 4 位是已停用的自由文本标签，保留空位以兼容原有撤销记录。
    # 表名来自模块内固定枚举 _TABLES → 逐条字面量选择（标识符不拼接）。
    if table == "decisions":
        row = conn.execute(
            "SELECT decision,exclusion_reason,notes,'',screened_at,updated_at "
            "FROM decisions WHERE zotero_key=?", (key,)).fetchone()
    else:
        row = conn.execute(
            "SELECT decision,exclusion_reason,notes,'',screened_at,updated_at "
            "FROM stage2_decisions WHERE zotero_key=?", (key,)).fetchone()
    return list(row) if row else None


def _without_decision_tags(state: dict) -> dict:
    """只规范两阶段决定快照中的旧标签，保留所有下游编辑守卫。"""
    result = state
    for field in ("record", "fulltext"):
        row = state.get(field)
        if isinstance(row, list) and len(row) == 6 and row[3] != "":
            if result is state:
                result = state.copy()
            result[field] = [*row[:3], "", *row[4:]]
    return result


def _decision_payload(row: list | None) -> dict | None:
    if row is None:
        return None
    return dict(zip(_DECISION_COLUMNS, [*row[:3], *row[4:]], strict=True))


def clear_legacy_undo_tags(conn: sqlite3.Connection, *, dry_run: bool = False) -> int:
    """在调用者的升级事务内清理旧快照。预检找到第一处需要备份的记录即返回。"""
    if not _exists(conn):
        return 0
    updated = 0
    rows = conn.execute(
        "SELECT id,before_json,after_json FROM workspace_undo "
        "WHERE stage IN ('screen','fulltext') ORDER BY id")
    for entry_id, before_json, after_json in rows:
        values = []
        changed = False
        for raw in (before_json, after_json):
            try:
                snapshot_data = json.loads(raw)
            except (ValueError, TypeError) as exc:
                raise sqlite3.DatabaseError("Invalid screening undo snapshot") from exc
            if not isinstance(snapshot_data, dict):
                raise sqlite3.DatabaseError("Invalid screening undo snapshot")
            cleaned = _without_decision_tags(snapshot_data)
            if cleaned is snapshot_data:
                values.append(raw)
            else:
                if dry_run:
                    return 1
                changed = True
                values.append(json.dumps(cleaned, ensure_ascii=False))
        if changed:
            updated += conn.execute(
                "UPDATE workspace_undo SET before_json=?,after_json=? WHERE id=?",
                (*values, entry_id)).rowcount
    return updated


def _criteria_reference(conn: sqlite3.Connection, table: str, key: str) -> str | None:
    side = {'decisions': 'decision_criteria', 'stage2_decisions': 'stage2_decision_criteria'}[table]
    row = conn.execute(f"SELECT reference_json FROM {side} WHERE zotero_key=?", (key,)).fetchone()
    return row[0] if row else None


def snapshot(conn: sqlite3.Connection, stage: str, key: str,
             dimensions: list[int] | None = None, *, evidence: bool = False) -> dict[str, Any]:
    if stage not in STAGES:
        raise ValueError("Unknown Undo stage.")
    if stage in _TABLES:
        state: dict[str, Any] = {"record": _row(conn, _TABLES[stage], key)}
        state['criteria_reference'] = _criteria_reference(conn, _TABLES[stage], key)
        # Do not undo past downstream edits or silently make newly completed work ineligible.
        # 守卫快照只保留实际有数据的编码取值，证据维度以摘要记录——screen/fulltext
        # 撤销不恢复证据，守卫只需精确比较，不必复制备注/OCR 全文（U3-P5）。
        state["coding"] = [list(r) for r in conn.execute(
            "SELECT dimension_id,value,updated_at FROM coding_values WHERE zotero_key=? ORDER BY dimension_id",
            (key,)) if str(r[1] or '').strip()]
        state['coding_evidence'] = evidence_snapshot(conn, key, guard=True)
        if stage == "screen":
            state["fulltext"] = _row(conn, "stage2_decisions", key)
            state['fulltext_criteria_reference'] = _criteria_reference(conn, 'stage2_decisions', key)
        return state
    values, definitions = {}, {}
    for dim in sorted(set(dimensions or [])):
        row = conn.execute("SELECT value,updated_at FROM coding_values WHERE zotero_key=? AND dimension_id=?",
                           (key, dim)).fetchone()
        values[str(dim)] = list(row) if row else None
        # coding 快照是撤销的恢复载荷与精确守卫，定义只取语义键集（U3-P3）。
        definition = conn.execute(_SEMANTIC_DEFINITION_SQL, (dim,)).fetchone()
        definitions[str(dim)] = _definition_view(list(definition)) if definition else None
    result = {"values": values, "definitions": definitions}
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='meta'").fetchone() and \
            conn.execute("SELECT 1 FROM meta WHERE key=?", ("coding_draft:" + key,)).fetchone():
        result["explicit_draft"] = True
    if evidence:
        result['evidence'] = evidence_snapshot(conn, key, dimensions)
        from coscreen.review_workflow import has_table
        result['stable_fields'] = [list(r) for r in conn.execute('SELECT * FROM workflow_coding_fields ORDER BY dimension_id')
                                   if r[0] in (dimensions or [])] if has_table(conn, 'workflow_coding_fields') else []
    return result


def set_coding_draft(conn: sqlite3.Connection, key: str, draft: bool) -> None:
    """Record an explicit draft even when every dimension is already filled."""
    marker = "coding_draft:" + key
    if draft:
        conn.execute("INSERT OR REPLACE INTO meta(key,value) VALUES (?, '1')", (marker,))
    else:
        conn.execute("DELETE FROM meta WHERE key=?", (marker,))


def evidence_snapshot(conn: sqlite3.Connection, key: str, dimensions: list[int] | None = None,
                      *, guard: bool = False) -> dict:
    from coscreen import pdf_evidence
    # Undo must preserve existing anchors even if the reader is now disabled.
    anchors = pdf_evidence.read(conn, key)
    dims = dimensions if dimensions is not None else [r[0] for r in conn.execute('SELECT id FROM coding_dimensions')]
    result = {}
    for dim in sorted(set(dims)):
        note = conn.execute(
            "SELECT id,dimension_id,zotero_key,text,created_at,updated_at FROM coding_notes "
            "WHERE zotero_key=? AND dimension_id=?", (key, dim)).fetchone()
        images = [list(r) for r in conn.execute(
            "SELECT id,note_id,path,sha256,ocr_text,ocr_status,created_at FROM coding_note_images "
            "WHERE note_id=? ORDER BY id", (note[0],))] if note else []
        state = {'note': list(note) if note else None, 'images': images}
        if note and note[0] in anchors:
            state['pdf_quotes'] = anchors[note[0]]
        if guard:
            # screen/fulltext 守卫快照：跳过无数据维度，有数据维度只记摘要，
            # 不复制备注/OCR 全文（U3-P5）；比较侧对历史全文快照计算同一摘要。
            if not _dim_has_data(state):
                continue
            result[str(dim)] = {'digest': _evidence_digest(state)}
        else:
            # coding 条目按自身维度精确快照（它是撤销的恢复载荷）。
            result[str(dim)] = state
    return result


def _evidence_digest(state: dict, *, legacy_timestamps: bool = False) -> str:
    """证据维度内容摘要。图片行抹去路径字段、备注行抹去 created_at/updated_at
    参与摘要（R6-U2/#23 + r6 #22）：数据目录迁移会整体改写绝对路径，修复前
    库的同值重存会刷新时间戳——文件位置与时间戳都不是证据内容（图片身份由
    id/sha256/OCR 承载、备注身份由行 id/文本承载），剔除后迁移与时间戳漂移
    不再破坏 screen/fulltext 撤销守卫（A→B→A 改回原文不再被纯时间戳差阻断）。

    旧公式（时间戳入摘要）的存量**摘要形态**条目哈希不可逆——升级迁移 v7
    （coding_evidence._rewrite_legacy_guard_digests）仅重写这批条目的摘要；
    **全文快照形态**条目（v2.1.3 及更早）不改写，由 _guard_state 在比较时按
    当前公式重算，因此时间戳漂移可撤销、升级前真实下游编辑仍阻断。

    ``legacy_timestamps=True`` 按**旧公式**（备注 created_at/updated_at 入
    摘要）计算：仅用于升级迁移判定「旧摘要能否由当前内容按旧公式重现」，
    从而区分「仅公式变更」与「内容真的变了」（见 coding_evidence.
    _rewrite_legacy_guard_digests）。"""
    def without_path(image):
        if not isinstance(image, list):
            return image
        return [field if index != 2 else '' for index, field in enumerate(image)]
    def without_timestamps(note):
        # coding._NOTE_COLUMNS = (id, dimension_id, zotero_key, text, created_at, updated_at)
        if not isinstance(note, list):
            return note
        return [field for index, field in enumerate(note) if index not in (4, 5)]
    note = state.get('note')
    if not legacy_timestamps:
        note = without_timestamps(note)
    normalized = {'note': note,
                  'images': [without_path(image) for image in (state.get('images') or [])]}
    if state.get('pdf_quotes'):
        normalized['pdf_quotes'] = state['pdf_quotes']
    return hashlib.sha256(json.dumps(normalized, ensure_ascii=False, sort_keys=True).encode('utf-8')).hexdigest()


def _dim_has_data(state) -> bool:
    """该维度证据是否含实际数据：任一图片，或非空备注文本（空备注行不算数据）。"""
    if not isinstance(state, dict):
        return False
    images = state.get('images')
    if isinstance(images, list) and images:
        return True
    note = state.get('note')
    return isinstance(note, list) and len(note) > 3 and str(note[3] or '').strip() != ''


def _definition_view(row):
    """维度定义的语义键集视图：name/dtype/options/multi_select/unit/description。

    兼容历史整行快照（``SELECT *`` 含 section/position/created_at 布局列）；
    布局编辑不改变已保存值/备注的语义，不参与守卫比较（U3-P3）。幂等：
    snapshot() 落库前与 _guard_state() 比较前都会经过本函数，对已是语义
    视图（options 为列表）的行不再重复解析（choice 维度 options 必非空，
    json.loads(列表) 会抛 TypeError）。"""
    from coscreen.coding import _DIM_COLUMNS
    if not isinstance(row, list):
        return row
    columns = (_DIM_COLUMNS if len(row) == len(_DIM_COLUMNS) else _SEMANTIC_DEFINITION_COLUMNS)
    dim = dict(zip(columns, row))
    options = dim.get('options_json')
    if isinstance(options, str):
        try:
            options = json.loads(options or '[]')
        except ValueError:
            options = []
    if not isinstance(options, list):
        options = []
    return [dim.get('name') or '', dim.get('dtype') or 'text', [str(o) for o in options],
            bool(dim.get('multi_select')), dim.get('unit') or '', dim.get('description') or '']


def _guard_state(stage: str, state: dict) -> dict:
    """守卫比较视图（U3-P2/P7/P3/P5；R6-U2/#23）。

    screen/fulltext 条目：忽略双方均无实际数据的编码取值/证据维度——编码方案
    新增或删除空维度不是下游工作，不触发"下游已变更"误报；有数据的维度以
    摘要精确比较（历史条目存全文快照，此处计算同一摘要）。definitions 归一
    到语义键集，忽略布局列。coding 条目是恢复载荷，保持精确比较。
    coding_values 的 updated_at 是实现细节而非语义状态（同值重存只刷新时间戳
    不构成下游变更）：比较面前后两侧一致剔除；恢复载荷不经过本视图，仍按
    快照原样恢复（含历史时间戳）。"""
    if stage in _TABLES:
        state = _without_decision_tags(state)
    view = {}
    for name, value in state.items():
        if stage in _TABLES and name == 'coding' and isinstance(value, list):
            view[name] = [[row[0], row[1]] for row in value if str(row[1] or '').strip()]
        elif stage in _TABLES and name == 'coding_evidence' and isinstance(value, dict):
            digests = {}
            for dim, snap in value.items():
                if isinstance(snap, dict) and isinstance(snap.get('digest'), str):
                    digests[dim] = {'digest': snap['digest']}
                elif _dim_has_data(snap):
                    digests[dim] = {'digest': _evidence_digest(snap)}
            view[name] = digests
        elif name == 'definitions' and isinstance(value, dict):
            view[name] = {dim: _definition_view(row) for dim, row in value.items()}
        elif name == 'values' and isinstance(value, dict):
            # coding 取值对 [value, updated_at] 的 updated_at 同口径剔除（双保险，
            # 兼容旧版本库已被同值重存刷新过时间戳的存量状态）。
            view[name] = {dim: ([pair[0]] if isinstance(pair, list) else pair)
                          for dim, pair in value.items()}
        else:
            view[name] = value
    return view


def record_save(conn: sqlite3.Connection, context: TraceContext, stage: str, key: str,
                before: dict, after: dict) -> None:
    context = context.normalized()
    if before == after:
        return
    conn.execute(
        "INSERT INTO workspace_undo(task_id,actor_id,stage,zotero_key,before_json,after_json,request_id) VALUES(?,?,?,?,?,?,?)",
        (context.task_id, str(context.actor_id), stage, key, json.dumps(before, ensure_ascii=False),
         json.dumps(after, ensure_ascii=False), context.request_id),
    )
    # 每篇文章只保留最近 N 条历史：更早条目置 superseded（不删除，可追溯，
    # 不再参与比较/恢复），控制 journal 容量随保存次数放大（U3-P5）。
    conn.execute(
        "UPDATE workspace_undo SET superseded=1 WHERE task_id=? AND actor_id=? AND stage=? AND zotero_key=? "
        "AND superseded=0 AND id NOT IN (SELECT id FROM workspace_undo WHERE task_id=? AND actor_id=? "
        "AND stage=? AND zotero_key=? ORDER BY id DESC LIMIT ?)",
        (context.task_id, str(context.actor_id), stage, key,
         context.task_id, str(context.actor_id), stage, key, JOURNAL_RETAIN_PER_ARTICLE),
    )


def _exists(conn: sqlite3.Connection) -> bool:
    return bool(conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='workspace_undo'").fetchone())


def is_submission_evidence(before: dict, after: dict) -> bool:
    """Only server-marked evidence-only operations can use canonical coding access."""
    return (before.get('access_context') == after.get('access_context') == SUBMISSION_EVIDENCE
            and isinstance(before.get('evidence'), dict) and isinstance(after.get('evidence'), dict)
            and isinstance(before.get('values'), dict)
            and before['values'] == after.get('values')
            and set(before['evidence']) == set(after['evidence']) == set(before['values'])
            and before.get('definitions') == after.get('definitions')
            and before.get('stable_fields') == after.get('stable_fields'))


def snapshot_matches(conn: sqlite3.Connection, stage: str, key: str, before: dict, after: dict) -> bool:
    dims = [int(d) for d in after.get('values', {})]
    current = snapshot(conn, stage, key, dims, evidence='evidence' in after)
    if stage in _TABLES:
        # Six-column historic journals cannot authorize erasing a later reference.
        for field in ('criteria_reference', 'fulltext_criteria_reference'):
            if field not in after and current.get(field) is not None:
                return False
    if stage == 'coding' and current.get('explicit_draft') != after.get('explicit_draft'):
        return False
    if stage == 'coding' and is_submission_evidence(before, after):
        current['access_context'] = SUBMISSION_EVIDENCE
    # Historical entries only protect the state they actually captured.
    return _guard_state(stage, {name: value for name, value in current.items() if name in after}) \
        == _guard_state(stage, after)


def _definition_without_description(view):
    """语义键视图去掉 description 元素（仅用于失配诊断，不改变比较面）。"""
    if not isinstance(view, list) or len(view) != len(_SEMANTIC_DEFINITION_COLUMNS):
        return view
    return view[:-1]


def _stable_fields_equal_modulo_description(a: list, b: list) -> bool:
    """workflow_coding_fields 行（dimension_id,field_id,definition_json）在忽略
    definition_json 内 description 键后是否等价（仅用于失配诊断）。"""
    def normalized(rows):
        out = []
        for row in rows:
            if not isinstance(row, list) or len(row) < 3:
                return None
            try:
                defn = json.loads(row[2] or '{}')
            except ValueError:
                defn = {}
            if not isinstance(defn, dict):
                defn = {}
            defn.pop('description', None)
            out.append([row[0], row[1], json.dumps(defn, ensure_ascii=False, sort_keys=True)])
        return out
    na, nb = normalized(a), normalized(b)
    return na is not None and nb is not None and na == nb


def _description_only_mismatch(stage: str, conn: sqlite3.Connection, key: str,
                               before: dict, after: dict) -> bool:
    """守卫失配是否仅由字段说明（description）编辑引起（U3-P3 仲裁案 B）。

    description 属语义键集（与 coding_evidence.definition 的映射口径一致），
    其编辑仍阻断撤销；本诊断只区分 409 文案（DESCRIPTION_CHANGED），不改变
    阻断行为、不修改语义键集。其余任何差异（取值/备注/其他定义键）都返回
    False，维持泛化的"下游已变更"口径。"""
    if stage != 'coding':
        return False
    dims = [int(d) for d in after.get('values', {})]
    current = snapshot(conn, stage, key, dims, evidence='evidence' in after)
    if is_submission_evidence(before, after):
        current['access_context'] = SUBMISSION_EVIDENCE
    cur = _guard_state(stage, {name: value for name, value in current.items() if name in after})
    old = _guard_state(stage, after)
    if cur == old:
        return False
    for name in set(cur) | set(old):
        a, b = cur.get(name), old.get(name)
        if a == b:
            continue
        if (name == 'definitions' and isinstance(a, dict) and isinstance(b, dict)
                and set(a) == set(b)
                and all(_definition_without_description(a[dim]) == _definition_without_description(b[dim])
                        for dim in a)):
            continue
        if (name == 'stable_fields' and isinstance(a, list) and isinstance(b, list)
                and _stable_fields_equal_modulo_description(a, b)):
            continue
        return False
    return True


def _latest(conn: sqlite3.Connection, context: TraceContext, stage: str) -> dict | None:
    if not _exists(conn):
        return None
    # superseded 条目不再参与比较/恢复（U3-P5）。latest()/状态接口/trace_actions
    # 走只读连接、不经过 begin_save 自愈：旧库缺列时按 PRAGMA 探测回退为不过滤
    # （旧库既有行均视为未 superseded，回退语义安全）。
    columns = {r[1] for r in conn.execute('PRAGMA table_info(workspace_undo)')}
    if 'superseded' in columns:
        row = conn.execute(
            "SELECT id,zotero_key,before_json,after_json FROM workspace_undo "
            "WHERE task_id=? AND actor_id=? AND stage=? "
            "AND undone=0 AND superseded=0 ORDER BY id DESC LIMIT 1",
            (context.task_id, str(context.actor_id), stage),
        ).fetchone()
    else:
        row = conn.execute(
            "SELECT id,zotero_key,before_json,after_json FROM workspace_undo "
            "WHERE task_id=? AND actor_id=? AND stage=? "
            "AND undone=0 ORDER BY id DESC LIMIT 1",
            (context.task_id, str(context.actor_id), stage),
        ).fetchone()
    if not row:
        return None
    canonical = stage == 'coding' and is_submission_evidence(json.loads(row[2]), json.loads(row[3]))
    return {'entry_id': row[0], 'zotero_key': row[1],
            'access_context': SUBMISSION_EVIDENCE if canonical else 'personal'}


def latest(db: str | Path, context: TraceContext, stage: str) -> dict | None:
    """最新可撤销条目（状态接口）。coding 条目附带回滚所需图片的文件存在性
    判定（undo_available，R6-U5/#25）：与 undo() 的 MISSING_EVIDENCE_FILE
    拒绝同口径——文件缺失时调用方不得再把该条目标为可撤销。

    只读连接（R6-U4/#24）：不建库、不跑自愈 DDL——对不存在的库文件返回
    None，DROP 掉的列/表不被顺手补回；DDL 自愈仅保留写路径
    （begin_save/undo）。"""
    from coscreen.review_workflow import connect as _connect_readonly
    if stage not in STAGES:
        raise ValueError("Unknown Undo stage.")
    path = Path(db)
    if not path.is_file():
        return None
    with closing(_connect_readonly(path, read_only=True)) as conn:
        result = _latest(conn, context.normalized(), stage)
        if result is not None and stage == 'coding':
            row = conn.execute('SELECT before_json FROM workspace_undo WHERE id=?',
                               (result['entry_id'],)).fetchone()
            before = json.loads(row[0]) if row else {}
            if isinstance(before.get('evidence'), dict):
                result['undo_available'] = _evidence_files_available(path, before['evidence'])
    return result


def guard_matches(db: str | Path, context: TraceContext, stage: str, entry_id: int) -> bool:
    """只读守卫预检（R6-U5/#23）：与 undo() 的 snapshot_matches 拒绝同口径。

    状态接口据此置 undo_available——下游工作已变更（POST restore 必然 409
    "downstream work has changed"）的条目不再标为可撤销，前端不再可无限重复
    点击。守卫表不可读（旧库缺表等）按不可撤销处理：不把必然失败的条目
    标为可撤销。"""
    from coscreen.review_workflow import connect as _connect_readonly
    path = Path(db)
    if not path.is_file():
        return False
    context = context.normalized()
    with closing(_connect_readonly(path, read_only=True)) as conn:
        if not _exists(conn):
            return False
        row = conn.execute(
            "SELECT zotero_key,before_json,after_json FROM workspace_undo "
            "WHERE id=? AND task_id=? AND actor_id=? AND stage=? AND undone=0",
            (entry_id, context.task_id, str(context.actor_id), stage)).fetchone()
        if row is None:
            return False
        before, after = json.loads(row[1]), json.loads(row[2])
        try:
            return snapshot_matches(conn, stage, row[0], before, after)
        except sqlite3.Error:
            return False


def _evidence_files_available(db: str | Path, evidence: dict) -> bool:
    """只读预检：待恢复图片是否都仍在当前数据目录（与撤销拒绝同口径，U3-P1）。"""
    try:
        _require_restorable_evidence(db, evidence)
    except ValueError:
        return False
    return True


def _require_restorable_evidence(db: str | Path, evidence: dict) -> None:
    """拒绝会产生悬空图片引用的撤销：待恢复图片文件必须仍在当前数据目录（U3-P1）。

    迁移前已 detach 的图片没有 coding_note_images 行可被迁移重写；若其文件已
    不在当前数据目录（被 GC/清理或从未复制），恢复会重新插入指向不存在文件
    的行，/coding/evidence/images/{id} 必然 404。此时明确拒绝而不是产生坏引用。
    目录白名单与 API 的 image_file 守卫一致：本库私有目录与旧公共资产目录。"""
    from coscreen import coding, coding_evidence
    allowed = {coding_evidence.assets_dir(db).resolve(),
               (Path(db).resolve().parent / coding.CODING_ASSETS_DIRNAME).resolve()}
    for state in evidence.values():
        for image in (state or {}).get('images') or []:
            if not isinstance(image, list) or len(image) < 3:
                continue
            path = Path(str(image[2]))
            if (not path.is_absolute() or path.is_symlink() or not path.is_file()
                    or path.resolve().parent not in allowed):
                raise ValueError(MISSING_EVIDENCE_FILE)


def _release_request_summaries(conn: sqlite3.Connection, context: TraceContext, request_id: str) -> None:
    """撤销后清理该保存的幂等摘要，使同一请求重试重新执行而不是返回旧结果（U3-P4）。

    覆盖编码表单（workflow_form_requests）与初筛/复筛决策（trace_write_operations）
    两套请求摘要；撤销已使对应业务状态回退，重放旧结果会谎报"保存成功"。"""
    from coscreen.review_workflow import has_table
    if has_table(conn, 'workflow_form_requests'):
        conn.execute(
            "DELETE FROM workflow_form_requests WHERE task_id=? AND actor_id=? AND request_id=?",
            (context.task_id, str(context.actor_id), request_id))
    if has_table(conn, 'trace_write_operations'):
        conn.execute(
            "DELETE FROM trace_write_operations WHERE task_id=? AND actor_id=? AND request_id=?",
            (context.task_id, str(context.actor_id), request_id))


def _sweep_orphan_request_summaries(conn: sqlite3.Connection, context: TraceContext) -> None:
    """回收没有任何撤销 journal 关联的编码表单请求摘要（r6 #21）。

    修复前的 save_form 在 no-op 保存（record_save 因 before==after 不建
    journal）时也先落了 workflow_form_requests 摘要；撤销业务状态后重放该
    request_id 会命中旧摘要直接返回"成功"，而值并未写回（假成功），且该摘要
    没有任何 journal 条目可关联、撤销自身条目也释放不到它。journal 行从不
    删除（见模块保留策略披露），因此"无 journal 关联的摘要"只可能是 no-op
    摘要——撤销编码条目时一并回收，使重放重新执行保存。"""
    from coscreen.review_workflow import has_table
    if not (has_table(conn, 'workflow_form_requests') and _exists(conn)):
        return
    conn.execute(
        "DELETE FROM workflow_form_requests WHERE task_id=? AND actor_id=? AND request_id IS NOT NULL "
        "AND request_id NOT IN (SELECT request_id FROM workspace_undo WHERE task_id=? AND actor_id=? "
        "AND request_id IS NOT NULL)",
        (context.task_id, str(context.actor_id), context.task_id, str(context.actor_id)))


def release_detached_uploads(conn: sqlite3.Connection, context: TraceContext, key: str) -> None:
    """保存后把不再被引用的证据上传 attached 复位为 0，让 7 天 GC 可回收（U3-P8）。

    仅当该上传的文件已不被任何 coding_note_images 行引用、且未被任何活跃
    （未 superseded、未撤销）coding 撤销快照引用时复位——撤销恢复仍需要该
    文件；已撤销（undone=1）的快照不再可能被恢复，不构成引用（r6 #25：修复
    前保护集未排除 undone 条目，两次撤销回到无图态后 attached 恒为 1，7 天
    GC 永远收不到该上传）。screen/fulltext 快照不恢复图片文件，不构成引用。
    快照 JSON 与上传行存有同一路径字符串，但 JSON 会转义反斜杠/引号，因此按
    json.dumps 后的转义形态做 LIKE 子串判定（路径中的 %/_ 最多造成保守保留，
    不会误回收）。"""
    context = context.normalized()
    from coscreen.review_workflow import has_table
    if not _exists(conn) or not has_table(conn, 'workflow_evidence_uploads'):
        return  # 旧库（无 workflow v3 表）无上传可回收（undo 亦会调到这里）
    # r6 #25×#28：task_id 用 rtrim('. ') 兼容匹配——修复前（R6-C3 之前）以
    # Windows 尾点别名落库的 staged 行属同一物理任务的同一上传；精确匹配会
    # 漏掉这批行，撤销后 attached 恒为 1、7 天 GC 收不到文件。
    task_key = context.task_id.rstrip('. ')
    rows = conn.execute(
        "SELECT id,path FROM workflow_evidence_uploads WHERE rtrim(task_id,'. ')=? AND actor_id=? AND zotero_key=? AND attached=1",
        (task_key, str(context.actor_id), key)).fetchall()
    for uid, raw in rows:
        if conn.execute("SELECT 1 FROM coding_note_images WHERE path=? LIMIT 1", (raw,)).fetchone():
            continue
        pattern = f"%{json.dumps(raw, ensure_ascii=False)[1:-1]}%"
        if conn.execute(
            "SELECT 1 FROM workspace_undo WHERE rtrim(task_id,'. ')=? AND actor_id=? AND stage='coding' "
            "AND superseded=0 AND undone=0 AND (before_json LIKE ? OR after_json LIKE ?) LIMIT 1",
            (task_key, str(context.actor_id), pattern, pattern)).fetchone():
            continue
        conn.execute("UPDATE workflow_evidence_uploads SET attached=0 WHERE id=?", (uid,))


def undo(db: str | Path, context: TraceContext, stage: str, entry_id: int,
         *, conn: sqlite3.Connection | None = None) -> dict:
    """Restore exactly one identified operation; retries never pop the next entry.

    S2-A1 借用写（``conn`` 给定）：任何 SQL 前先核类型与活动事务
    （非法 TypeError／无事务 RuntimeError／关闭连接 ProgrammingError 原样）；
    仅业务语句落 caller conn——不 _connect/close/连接上下文/独立
    ``BEGIN IMMEDIATE``/``_ensure_journal_columns``（prepare 已保证 schema，
    缺列按 fail-closed 由业务 SELECT 自然暴露）；journal/请求摘要/trace 同
    连接；异常原样上抛交窗口回滚，return 不代表提交。缺省（conn=None）
    保留字节级旧 standalone 语义（自建连接＋连接上下文＋独立 BEGIN）。
    """
    # FIX-R1：两 import 恢复在原点位（docstring 后、stage/context 校验与
    # 任何连接**之前**）——research_trace 首导入时序与旧版一致；同一 db
    # import 语句补 `_require_borrowed_write_conn`（borrowed 入口校验，模
    # 块加载时序不变）。共用体顶部的同名 import 为 sys.modules 缓存命中。
    from coscreen.db import _connect, _require_borrowed_write_conn
    from coscreen.research_trace import begin_capture_transaction, capture_event

    if stage not in STAGES:
        raise ValueError("Unknown Undo stage.")
    context = context.normalized()
    if conn is not None:
        _require_borrowed_write_conn(conn)
        return _undo_in_conn(db, conn, context, stage, entry_id, prepared=True)
    with closing(_connect(db)) as own, own:
        own.execute("BEGIN IMMEDIATE")
        return _undo_in_conn(db, own, context, stage, entry_id, prepared=False)


def _undo_in_conn(db: str | Path, conn: sqlite3.Connection, context: TraceContext,
                  stage: str, entry_id: int, *, prepared: bool) -> dict:
    """undo 的共用算法体（standalone/借用同一份，禁止复制两份逻辑，§2.1）。

    standalone 由 ``undo`` 自建连接并 ``BEGIN IMMEDIATE`` 后以
    ``prepared=False`` 调用（含 ``_ensure_journal_columns`` 旧自愈序）；
    借用由窗口事务内以 ``prepared=True`` 调用（跳过 ALTER 自愈）。本函数
    不管理连接/事务/迁移；恢复、journal、请求摘要与 trace 全部落 ``conn``。
    """
    from coscreen.research_trace import begin_capture_transaction, capture_event

    if not _exists(conn):
        raise ValueError("There is no saved operation to undo.")
    if not prepared:
        _ensure_journal_columns(conn)
    row = conn.execute(
        "SELECT zotero_key,before_json,after_json,undone,request_id,superseded FROM workspace_undo "
        "WHERE id=? AND task_id=? AND actor_id=? AND stage=?",
        (entry_id, context.task_id, str(context.actor_id), stage),
    ).fetchone()
    if not row:
        raise ValueError("There is no saved operation to undo.")
    key, before_json, after_json, undone, request_id, superseded = row
    before, after = json.loads(before_json), json.loads(after_json)
    if stage in _TABLES:
        # 旧快照也可以直接回放，原来第 4 位的内容不应被写回。
        before = _without_decision_tags(before)
        after = _without_decision_tags(after)
    # 每个撤销事件都显式链接回其原始保存条目（与 trace_actions 的
    # "Restorations have an explicit server-assigned link" 契约一致，U3-P6）。
    context = replace(context, source_record_id=f'workspace_undo:{entry_id}')
    if not undone:
        if superseded:
            raise ValueError("Undo history changed. Reload and try again.")
        last = _latest(conn, context, stage)
        if not last or last["entry_id"] != entry_id:
            raise ValueError("Undo history changed. Reload and try again.")
        if not conn.execute("SELECT 1 FROM articles WHERE zotero_key=?", (key,)).fetchone():
            raise ValueError("This article is no longer available for Undo.")
        if not snapshot_matches(conn, stage, key, before, after):
            # U3-P3 仲裁案 B：差异仅限字段说明时给出区分文案（仍阻断撤销）。
            if _description_only_mismatch(stage, conn, key, before, after):
                raise ValueError(DESCRIPTION_CHANGED)
            raise ValueError("The saved result or downstream work has changed. Undo cannot overwrite newer changes.")
        if stage == 'coding' and 'evidence' in before:
            _require_restorable_evidence(db, before['evidence'])
        begin_capture_transaction(conn, context, stage, prepared=prepared)
        if stage in _TABLES:
            # 表名来自模块内固定枚举 _TABLES → 逐条字面量选择。
            if stage == 'screen':
                conn.execute("DELETE FROM decisions WHERE zotero_key=?", (key,))
                if before["record"] is not None:
                    conn.execute(
                        "INSERT INTO decisions(zotero_key,decision,exclusion_reason,notes,tags,"
                        "screened_at,updated_at) VALUES(?,?,?,?,?,?,?)",
                        (key, *before["record"]))
                    from coscreen.db import _set_decision_criterion
                    _set_decision_criterion(conn, 'decision_criteria', key, before.get('criteria_reference'))
            else:
                conn.execute("DELETE FROM stage2_decisions WHERE zotero_key=?", (key,))
                if before["record"] is not None:
                    conn.execute(
                        "INSERT INTO stage2_decisions(zotero_key,decision,exclusion_reason,notes,"
                        "tags,screened_at,updated_at) VALUES(?,?,?,?,?,?,?)",
                        (key, *before["record"]))
                    from coscreen.db import _set_decision_criterion
                    _set_decision_criterion(conn, 'stage2_decision_criteria', key, before.get('criteria_reference'))
            capture_event(conn, context, stage=stage, action="decision_undone", subject_id=key,
                          before=_decision_payload(after["record"]),
                          after=_decision_payload(before["record"]))
        else:
            from coscreen.coding import _require_dimension, _trace_dimension
            from coscreen.research_trace import is_recording
            recording = is_recording(conn, context, stage)
            for dim, value in before["values"].items():
                conn.execute("DELETE FROM coding_values WHERE zotero_key=? AND dimension_id=?", (key, int(dim)))
                if value is not None:
                    conn.execute("INSERT INTO coding_values(dimension_id,zotero_key,value,updated_at) VALUES(?,?,?,?)",
                                 (int(dim), key, *value))
                if recording:
                    saved_value = after["values"][dim]
                    capture_event(conn, context, stage=stage, action="coding_values_undone", subject_id=key,
                                  before={"value": saved_value[0] if saved_value else ""},
                                  after={"value": value[0] if value else ""},
                                  field=_trace_dimension(conn, context, _require_dimension(conn, int(dim))))
            if 'evidence' in before:
                from coscreen import pdf_evidence
                for dim, state in before['evidence'].items():
                    note = conn.execute('SELECT id FROM coding_notes WHERE dimension_id=? AND zotero_key=?', (int(dim), key)).fetchone()
                    if note:
                        if after['evidence'][dim].get('pdf_quotes'):
                            pdf_evidence.replace(conn, note[0], [])
                        conn.execute('DELETE FROM coding_note_images WHERE note_id=?', (note[0],))
                        conn.execute('DELETE FROM coding_notes WHERE id=?', (note[0],))
                    if state['note']:
                        conn.execute(
                            "INSERT INTO coding_notes(id,dimension_id,zotero_key,text,created_at,"
                            "updated_at) VALUES(?,?,?,?,?,?)", state['note'])
                        if state.get('pdf_quotes'):
                            pdf_evidence.validate(state['pdf_quotes'], key, state['note'][3])
                            pdf_evidence.replace(conn, state['note'][0], state['pdf_quotes'])
                        for image in state['images']:
                            conn.execute(
                                "INSERT INTO coding_note_images(id,note_id,path,sha256,ocr_text,"
                                "ocr_status,created_at) VALUES(?,?,?,?,?,?,?)", image)
                    # Trace evidence has content hashes, never filesystem paths.
                    def public(value):
                        return {'text': value['note'][3] if value['note'] else '',
                                'images': [{'id': r[0], 'sha256': r[3]} for r in value['images']]}
                    capture_event(conn, context, stage='coding', action='coding_evidence_undone', subject_id=key,
                                  before=public(after['evidence'][dim]), after=public(state),
                                  field=_trace_dimension(conn, context, _require_dimension(conn, int(dim))) if recording else None)
        if stage == "coding" and before.get("explicit_draft") != after.get("explicit_draft"):
            set_coding_draft(conn, key, bool(before.get("explicit_draft")))
        conn.execute("UPDATE workspace_undo SET undone=1 WHERE id=?", (entry_id,))
        # 同请求重试必须重新执行保存，而不是命中幂等摘要返回撤销前的旧结果（U3-P4）。
        if request_id:
            _release_request_summaries(conn, context, request_id)
        if stage == 'coding':
            # r6 #21：回收没有任何 journal 关联的 no-op 请求摘要（修复前
            # save_form 先落摘要后判 no-op，撤销后重放会假成功）。
            _sweep_orphan_request_summaries(conn, context)
            # r6 #25：撤销恢复/删除了证据引用后按当前引用状态补偿复位
            # attached——undo 自身此前从不复位，撤销后不再被引用的上传
            # 永远 attached=1，7 天 staging GC 收不到（文件与行双双滞留）。
            release_detached_uploads(conn, context, key)
    restored = (_row(conn, _TABLES[stage], key) if stage in _TABLES else None)
    return {"undone": True, "zotero_key": key, "latest": _latest(conn, context, stage),
            'access_context': SUBMISSION_EVIDENCE if stage == 'coding' and is_submission_evidence(before, after) else 'personal',
            "decision": _decision_payload(restored)}
