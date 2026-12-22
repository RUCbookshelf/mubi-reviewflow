"""让保存和排序不随文献库变慢的几项改动各自的开关（末尾三个：前两个是团队完成记录的修法，
最后一个管页面上决定是先换到下一条再在后台保存、还是等存完再换；放在这里是为了能用同一个
总开关一次退回改动之前的做法）。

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
#: 全队进度的整轮计数只让同任务的其他进度读取等候，写入期间不记住结果。
TEAM_PROGRESS_UNLOCKED = _switch("TEAM_PROGRESS_UNLOCKED")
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
#: 团队任务的完成记录找得到：负责人的库和后来邀请的成员的库都登记进来源清单，
#: 名单变化时先看各间库里已有的记录再补写，登记一间库之前先看它的记录会不会和
#: 已经看得见的对不上（custom_backend.team_source_lifecycle、
#: custom_backend.review_workflow_api、custom_backend.main）。关掉：原来的做法，
#: 记录落在没登记的库里就找不到，名单一变已完成的文献退回待筛。
COMPLETION_RECORDS_FINDABLE = _switch("COMPLETION_RECORDS_FINDABLE")
#: 团队的「全员一致」至少两个人才算把一条文献定下来：应筛人只有一个时不写一致的
#: 完成记录，这样的记录（旧数据里可能有）也不当完成见证
#: （custom_backend.team_source_lifecycle.seal_settles、custom_backend.team_flow_commit、
#: custom_backend.team_keyed_inputs）。关掉：一个人的一致也算定下来。
UNANIMOUS_NEEDS_TWO = _switch("UNANIMOUS_NEEDS_TWO")
#: 导入先收下文件、立刻回一个任务号，解析、查重、写库在后台做，页面按任务号看进度
#: 和结果（custom_backend.import_jobs）。只有请求里明说「用后台的方式」才走这条路；
#: 关掉：这样的请求也照原来的做法在请求里从头做到尾。
IMPORT_IN_BACKGROUND = _switch("IMPORT_IN_BACKGROUND")
#: 服务器模式的团队任务里，负责人可以选「新成员来了，哪些文献算已经定下来」的三档
#: 之一（连一个人筛过的也算 / 至少两个人意见一致才算 / 只认裁决过的）；
#: 设置存在任务文件里，接口和团队面板上的一行都在这里
#: （custom_backend.team_source_lifecycle.settled_rule_of、custom_backend.main、
#: custom_frontend/index.html）。关掉：所有任务都按「至少两个人意见一致才算」，
#: 接口和页面上没有这一项。
SETTLED_RULE_SETTING = _switch("SETTLED_RULE_SETTING")
#: 属主库里只跟文献目录有关的那部分（不是重复、没归档、标题复核没拦住的文献的紧凑行、
#: 来源关联、带计数的来源清单）按目录版本记住，用之前核对版本、这个任务写过了就重算；
#: 决定不记，每次从决定表只读文献键和结论两列（custom_backend.article_catalog、
#: custom_backend.review_workflow_api.WorkflowRuntime.eligible / scoped / allowed_sources）。
ARTICLE_DOMAIN_REMEMBERED = _switch("ARTICLE_DOMAIN_REMEMBERED")
#: 裁决页的列表要用的数据：裁决会话的每一条带作者、类型，以及裁决员本人的结论和时间
#: （coscreen.arbitration_session）；保存一条裁决时页面明说「只回这一条」就只回这一条和
#: 汇总；「暂未生效」的补签报告按原因分组；筛选没全部暂停的拒绝说清还差哪些阶段、
#: 谁能暂停；团队进度里带「暂未生效」的条数（custom_backend.arbitration_session_api、
#: custom_backend.main、custom_backend.team_progress）。关掉：条目还是原来那几个字段，
#: 保存照旧回整份会话，补签报告没有分组，拒绝还是原来那一句话，团队进度没有这个数。
ARBITRATION_PAGE_LIST_DATA = _switch("ARBITRATION_PAGE_LIST_DATA")
#: 一次导入里查重每样只算一遍：同一个标题只规范化一次，标题的两两比较整个只做一遍，
#: 各次查重从这一份里各取各的；结果和各次各算各的逐条相同（coscreen.dedup.TitleComparisons、
#: coscreen.review_imports.prepare、custom_backend.review_imports_api.ImportRuntime）。
IMPORT_DEDUP_ONCE = _switch("IMPORT_DEDUP_ONCE")
#: 往已有文献的库里再导入时，模糊查重只比「这次新进的 × 库里已有的」：库里已有文献之间
#: 哪些标题相似是上一次导入写库时记在属主库 meta 表里的，这一次直接拿来用；结果和全量
#: 重算逐对相同。记录对不上（文献行被改过、删过，上次没记成）就照旧全量比
#: （coscreen.import_title_pairs）。要 IMPORT_DEDUP_ONCE 也开着才起作用。
IMPORT_DEDUP_NEW_ONLY = _switch("IMPORT_DEDUP_NEW_ONLY")
#: 查重的标题两两比较在显卡上算：这一次没有 DOI 的候选满五万条、装着能用的显卡计算库时才用，
#: 结果和处理器逐对、按顺序相同；显卡库是可选的，没装、用不了都自动走处理器
#: （coscreen.dedup_gpu、coscreen.dedup）。关掉：一律用处理器。
FUZZY_SCAN_ON_GPU = _switch("FUZZY_SCAN_ON_GPU")
#: 文献标签：按标签组给文献打轻量记号。标签组和标签的定义放在任务属主的文献库，每个人
#: 打的标签放在本人的文献库（custom_backend.article_tags_api）。关掉：标签接口回
#: 「不可用」，不建表，已有数据不动。
ARTICLE_TAGS = _switch("ARTICLE_TAGS")
#: 团队进度里「暂未生效」的条数要读裁决员的归档记录并解析，页面每 15 秒读一次。
#: 解析出来的结果记住（coscreen.arbitration_session）：这位裁决员在这一阶段的记录
#: 多了一条才重新解析，同一个库里别的写入不让它作废。关掉：每次都重新读、重新
#: 解析；数不变。
ARBITRATION_ARCHIVE_ROWS_REMEMBERED = _switch("ARBITRATION_ARCHIVE_ROWS_REMEMBERED")
#: 初筛、复筛点了「纳入 / 排除」先换到下一条，决定在后台一条一条保存；「暂时跳过」就地换到下一条，
#: 不再重取整条队列（页面进来时从 /api/runtime 读一次，custom_backend.main.runtime）。关掉：页面走
#: 改动之前的做法，等服务器存完再换到下一条，「暂时跳过」以后重取整条队列。
DECISION_SAVE_IN_BACKGROUND = _switch("DECISION_SAVE_IN_BACKGROUND")
#: 更正已生效裁决：第一步是「看清楚」的只读部分——谁能让这条裁决生效的判断、
#: 这篇文献在后面的阶段已经留下的数据逐类清点（custom_backend.arbitration_correction、
#: custom_backend.arbitration_session_api）。关掉：清点接口按「不可用」回（503，
#: 错误码 adjudication_correction_unavailable）；后面的更正接口关掉时回同一个
#: 状态码和错误码。
ADJUDICATION_CORRECTION = _switch("ADJUDICATION_CORRECTION")
#: 文献列表的筛选（初筛 / 复筛的列表、全文获取清单）按版本记住：文献里只跟目录有关的那部分
#: 按目录版本记住，列表的行和分面的计数按（目录版本、本人的决定版本）记住，游标签改成
#: 版本签名，不再把全部行拼进去算摘要（custom_backend.list_projection）。关掉：每次请求
#: 把范围内的全部文献从头过一遍，游标签是原来的格式。
LIST_PROJECTION_REMEMBERED = _switch("LIST_PROJECTION_REMEMBERED")
#: 服务器模式的团队任务里，负责人可以清点「记录打架」（同一条文献有两份都算数、
#: 互相矛盾的完成记录）并确认以哪份为准，没保留的那些按「作废留痕」退场
#: （custom_backend.team_record_conflicts、coscreen.team_terminal_facts.void_seal_on）。
#: 关掉：两个接口都回「不可用」（404），已有数据不动。
RECORD_CONFLICTS_SETTING = _switch("RECORD_CONFLICTS_SETTING")
#: 决定列表的两条接口（初筛和复筛的「全部决定」）在回话里带上这间筛选员库的决定版本：
#: 票版本账本（coscreen.team_vote_ledger）里两张决定表合用的计数牌，每被写一次就加一。
#: 回话多一项 version（账本读不出来时它是 null，其余照旧）；请求带上一次拿到的版本号
#: （since），和现在相等就不再回决定行，只回总数和版本号（custom_backend.main）。关掉：
#: 回话没有 version，带了 since 也照旧回整份。
DECISIONS_VERSION = _switch("DECISIONS_VERSION")
#: 合并仲裁页要用的三样后端数据：合并表的行里标出裁决已经生效的行（server-merge
#: 与上传合并的回答里，已生效的行多 finalized 和 finalized_decision 两个键）；
#: 两份决策包一模一样被拒时回答带 error_code / message_key / params（coscreen.
#: screening_arbitration、custom_backend.main、custom_backend.arbitration_session_api）；
#: 「够不够裁决的前提」的只读检查接口（GET …/screening-arbitrations/readiness）。
#: 关掉：行里没有这两个键，一模一样的拒绝还是只有 detail 一句话，检查接口回
#: 「不可用」（404）。
ARBITRATION_MERGE_PAGE_DATA = _switch("ARBITRATION_MERGE_PAGE_DATA")
#: 阅读工作区的列表里勾了多篇一起判定时，页面把判定按 50 条一组一次提交
#: （POST /decisions/batch、POST /stage2/decisions/batch），不再一篇一个请求
#: （custom_frontend.reading_workspace）。关掉：页面回到逐条发；两个批量接口本身照常能调。
#: /api/runtime 的回答里报告这个开关（custom_backend.main.runtime）。
DECISION_BATCH_SUBMIT = _switch("DECISION_BATCH_SUBMIT")
#: 图里的中文、日文、韩文用随包带来的字体画（coscreen.svg_render），每台机器结果一致。
#: 关掉：2.1.7 的找字体做法，Windows 用机器上装的中文字体，Linux 和 macOS 用装了的
#: 中日韩字体，都没有时图回退英文。
BUNDLED_FIGURE_FONTS = _switch("BUNDLED_FIGURE_FONTS")
#: 有人的库文件读不出来（不是有效的库文件、损坏、缺表、空文件）时照常回答：团队进度和
#: 工作区总览里这个人给一行零进度并带上标记，别人的照常，不再整个报服务器错误；成员
#: 自己打开自己的库时说「文件坏了，恢复原来的库文件」，不说「可能正被占用，稍后重试」
#: （custom_backend.library_unreadable、team_progress、main、review_workflow_api、
#: workspace_overview_api）。关掉：原来的做法。文件不在了时本来就是零进度，不变。
UNREADABLE_LIBRARIES_ANSWERED = _switch("UNREADABLE_LIBRARIES_ANSWERED")
#: 来源记录激活以后不再把两份大 JSON（工作副本 article_json、原始副本 original_json）
#: 留在库里：一条记录从「暂存」变成「已激活」的那一刻，同一条事务里先按刚建好的文献行
#: 现建一份逐字段核对，两列都对得上的才写成空串（coscreen.review_imports.
#: blank_activated_copies；激活的两个入口：custom_backend.review_imports_api.
#: ImportRuntime.initial_save 和 coscreen.review_imports.activate）。对不上、或者文献行
#: 建不出来的照旧把内容留在两列里，并在服务端日志里记一行（只有记录编号）。暂存的记录
#: 没有文献行，两列照旧存着；读这两列的地方都走取记录入口（record_copies），列空就按
#: 文献行现建。关掉：激活照旧把两份内容写进库里。
ACTIVATED_COPIES_NOT_STORED = _switch("ACTIVATED_COPIES_NOT_STORED")
#: 允许在后台整理任务库（把已激活来源记录的两份大 JSON 一块一块核对后清空；
#: 管理员：custom_backend.library_compaction）。关掉：排不了任何整理作业，
#: 两个接口都回 409 library_compaction_disabled；已经排上的照常做完。
COMPACT_LIBRARY_ON_OPEN = _switch("COMPACT_LIBRARY_ON_OPEN")
#: 重开已经完成（冻结返回）的裁决会话，而且那一回补签一条也没签（返回的报告
#: 完全为空：没有刚生效的、没有待处理的，也没出错），就是一次纯读，不算写入：
#: 冻结的路不碰会话行，按写入失效的记住结果（全队工作域，
#: custom_backend.team_progress）不必为这次打开重算，团队进度的下一次读取也就
#: 不必整个重算（custom_backend.arbitration_session_api）。关掉：冻结的重开照旧
#: 算一次写入，进度在下次读取时整个重算。
ARBITRATION_FROZEN_OPEN_UNTOUCHED = _switch("ARBITRATION_FROZEN_OPEN_UNTOUCHED")
#: 打开进行中的裁决会话时，队列、票面、题录和摘要都没变就不写库，更新时间
#: 只反映实际变化。如果也无需补签，团队进度不必重算。关掉：每次都刷新、记账。
ARBITRATION_OPEN_UNCHANGED = _switch("ARBITRATION_OPEN_UNCHANGED")
#: 邀请时把新建成员库的工作流、二元筛选和编码字段一并准备好。
#: 关掉：仍在成员首次使用时准备。
INVITED_MEMBER_WORKFLOW = _switch("INVITED_MEMBER_WORKFLOW")
#: 往已有大量文献的库里再导入一小批时，「准备」（coscreen.review_imports.prepare）
#: 不再把整个库从头读一遍：来源记录清单只读参与判定的几列（DOI 由 SQLite 的
#: json_extract 从工作副本里取，列空时按文献行取），要全文比对的少数几条才回读；
#: 活动文献的查重索引用轻列入建，规范键到命中才算；期刊样式检查复用已经算好的
#: 规范化结果，同一个 DOI 不再规范化两遍；DOI 规范化对纯 ASCII 输入跳过不可见
#: 字符过滤与 NFKC 折叠（这两步对 ASCII 恒等，coscreen.normalize.normalize_doi）。
#: 结果与改动前逐字相同。关掉：全部回到改动之前的读法与算法。
IMPORT_PREPARE_LEAN = _switch("IMPORT_PREPARE_LEAN")
#: 编码核对台的页面：编码页工具条上的入口按钮和核对台对话框（custom_frontend.
#: coding_review）。只管页面：关掉时没有入口按钮、核对台打不开，取数、核对、冻结的
#: 接口本身照常能调。/api/runtime 的回答里报告这个开关（custom_backend.main.runtime）；
#: 老服务器的回答里没有这一项时页面照显示。
CODING_REVIEW_PAGE = _switch("CODING_REVIEW_PAGE")
#: 团队共评的页面：分析页「数据准备」里的「团队共评」和它的卡片、个人工具「偏倚风险评价」
#: 顶部的提示和跳转按钮、文献评价工作台里的「团队共评」按钮、首页那一步进共评
#: （custom_frontend.analysis_rob_shared、analysis_navigation、appraisal_workspace、index）。
#: 只管页面：关着时这些都不出现，直接访问它的地址改道到「偏倚风险评价」，共评的接口
#: 本身照常能调。/api/runtime 的回答里报告这个开关（custom_backend.main.runtime）；
#: 老服务器的回答里没有这一项时页面照显示。
TEAM_ROB_PAGE = _switch("TEAM_ROB_PAGE")

# The embedded renderer remains opt-in until the offline builds are qualified.
PDFCRAFT = _switch("PDFCRAFT") and os.environ.get("REVIEWFLOW_PDFCRAFT", "").strip().lower() == "on"

#: Combined arbitration overview, reading session and private archive views.
ARBITRATION_HUB = _switch("ARBITRATION_HUB")

# Require a checked, current preview before applying AI suggestions to an import.
IMPORT_AI_BATCH_REVIEW = _switch("IMPORT_AI_BATCH_REVIEW")
