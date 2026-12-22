<div align="center">
  <h1>木笔 ReviewFlow</h1>
  <p><img src="custom_frontend/assets/icon_writelab_budnib_20260824.svg" alt="木笔 WriteLab 标识" width="96"></p>
  <p><strong>系统综述与 Meta 分析工作台 · Systematic review and meta-analysis workspace</strong></p>
  <p><a href="#中文">中文</a> · <a href="#english">English</a> · <a href="#français">Français</a> · <a href="#русский">Русский</a> · <a href="#español">Español</a> · <a href="#日本語">日本語</a> · <a href="#português">Português</a> · <a href="#deutsch">Deutsch</a> · <a href="#српски">Српски</a> · <a href="#한국어">한국어</a></p>
  <p><a href="https://github.com/RUCbookshelf/mubi-reviewflow">GitHub</a> · <a href="https://github.com/RUCbookshelf/mubi-reviewflow/releases">Releases</a> · <a href="CHANGELOG.md">更新日志 / Changelog</a> · <a href="https://github.com/RUCbookshelf/mubi-reviewflow/issues">Issues</a></p>
</div>

**v2.2.0** · [下载 / Downloads](https://github.com/RUCbookshelf/mubi-reviewflow/releases/tag/v2.2.0) · [更新日志 / Changelog](https://github.com/RUCbookshelf/mubi-reviewflow/blob/v2.2.0/CHANGELOG.md)

v2.2.0 面向 Windows x64、macOS Apple Silicon（arm64）和 Linux x86_64。请从发布页选取对应平台的安装包，核对 `SHA256SUMS.txt`。从源码使用同一版本时，请检出 `v2.2.0` 标签。

[导入文献](https://github.com/RUCbookshelf/mubi-reviewflow/blob/v2.2.0/docs/IMPORT_LITERATURE_USER_GUIDE.zh-CN.md) · [报告关联与证据](https://github.com/RUCbookshelf/mubi-reviewflow/blob/v2.2.0/docs/REPORT_LINKS_AND_EVIDENCE.zh-CN.md) · [主动学习、中文特征与停止规则](#主动学习排序与中文特征) · [Screening methods and exports](#active-learning-and-chinese-text-features)

## 中文

木笔 ReviewFlow 将文献导入、筛选、编码、数据分析与研究过程记录放在同一个工作台中，避免来回调动软件。
个人可以在本机离线使用；团队可以部署到服务器，共享任务文献和进度，同时独立保存各自的筛选决定。

支持导入身份核验、按来源撤回与恢复、同一研究多份报告关联，以及初筛与复筛的组合筛选和个人笔记。分析页可导出 R 复算脚本与数据，检索质检可用基准集评估检索词；PRISMA 流程图可选紧凑或扩展版式，图有中文、英文两种语言。

复筛和编码可直接阅读 PDF。ReviewFlow 内置 PdfCraft 和 PDF.js，打开本地全文无需另外下载阅读器。可以从编码依据返回原文位置。若全文已更换，请核对来源后再引用。

**任务交接与完整备份。** [交接包](docs/FULLTEXT_ARCHIVE_PACKAGE.zh-CN.md)保留已提交的判断和研究证据，移除个人笔记、私人标记及未提交草稿。请勿用它向盲筛成员分发文献。完整备份含私人资料，请限制访问。服务器默认关闭完整备份。

**导入核验。** 启用可选的 AI 辅助后，生成建议会向配置的服务发送必要的题录字段，可能包含摘要。请先确认材料允许发送。核对建议后由用户选择和确认。

应用采用 FastAPI 后端、浏览器前端和 Python 计算模块。桌面安装包包含 Python 与运行依赖，通过浏览器打开界面；使用者无需自行配置 Python 或 WSL。您可以直接前往Releases下载Linux、Windows、macOS对应安装包进行体验。

本页只介绍产品本身；各版本的更新内容见[更新日志](CHANGELOG.md)（中文与 English 双语）。

### 主要功能

| 功能 | 内容 |
| --- | --- |
| 文献导入 | RIS 导入、重复记录处理、导入历史与原始数据追溯 |
| 文献筛选 | 标题/摘要初筛、PDF 全文复筛、常用与自定义排除理由，正式决定由筛选员保存 |
| 主动学习排序 | 基于已保存决定训练朴素贝叶斯或线性 SVM，用稀疏 TF-IDF 对待筛题录排序，支持中英混排 |
| 停止规则与召回证书 | 在预设检查点随机抽验，以超几何分布评估指定召回目标，置信度随抽验条件而变 |
| 数据提取与编码 | 提取研究信息、记录编码内容与全文依据 |
| AI 抽取建议（BYOK） | 可选的编码辅助，默认关闭：成员自带钥匙或任务共享钥匙双模式（兼容 OpenAI 协议端点，支持本地 Ollama 零出网）；建议附服务端核验的原文引文可溯源（正文来源附页码、摘要来源标注摘要），采纳逐条人工确认；决策可导出审计 CSV 并生成 Methods 报告段落 |
| 数据分析 | 效应量计算、固定与随机效应合并、异质性、亚组、Meta 回归、敏感性与小研究效应分析 |
| 扩展分析 | 诊断准确性、网络 Meta 分析、剂量反应、IPD、贝叶斯与多层模型等模块；使用前请确认各模块的输入与适用条件 |
| 偏倚风险 | 记录 RoB 2、ROBINS-I、QUADAS-2 等工具的人工判断 |
| 文献计量 | 文献计量分析与证据图探索 |
| 研究轨迹 | 默认开启，可关闭；记录初筛、复筛和编码操作，预览并导出过程材料与多语言图表 |
| 团队协作 | 受邀成员共享任务目录、查看团队进度；支持离线决策导出、合并与仲裁 |
| 研究材料导出 | PRISMA 流程图，以及对应模块提供的 DOCX、PPTX、LaTeX 等材料 |

分析模块的实现不代表所有研究设计均已充分验证。方法前提、验证范围和限制见[分析能力评估](REVIEW_DATA_ANALYSIS_ASSESSMENT.md#zh-cn)。发表时请核对方法来源并引用相应文献；软件结果仍需研究者检查。

### 流程控制与研究依据

- **首页与设置：** 可管理任务与团队、筛选、机器学习、编码证据及外观与存储。初筛支持导入顺序、机器学习顺序和随机顺序。随机顺序按用户、任务与来源范围保存。
- **导入来源与去重：** 来源名称直接使用导入文件的完整文件名（例如 `01-Wiley.ris`），不再从 RIS 数据库元数据推断。精确匹配与待人工核验的标题/模糊候选分开处理。按来源筛选或编码时，多来源文献在总体队列中只出现一次。
- **保护既有工作：** 已有保存决定或编码后，追加导入的新记录先暂存，负责人核验重复及元数据差异后激活；保留既有标识、决定与证据。
- **筛选决定与原因：** 初筛、全文筛选分别保存常用排除原因。正式两阶段（初筛与复筛）全程二选一（纳入/排除）；「暂不确定」只保留在筛选训练中，正式筛选保存时会收到结构化拒绝（`maybe_disabled`）。初筛纳入的文献进入复筛。
- **数据提取与编码：** 每个维度可添加文字、页码和 PNG/JPEG/WebP 图片证据。负责人可要求指定维度提供证据；不完整内容可保存为草稿，不计为完成。
- **撤销与轨迹回溯：** 初筛、全文筛选、编码支持受保护的撤销。可从轨迹打开文献修改当前结果；只有满足条件的最近保存可直接撤销，不能任意恢复旧快照。
- **团队管理：** 在同一区域管理成员与进度、阶段来源权限、筛选选项及导入来源。任务负责人、筛选与编码员、裁决员有角色标识与成员操作菜单；负责人可为各阶段设置全部来源、指定来源或暂停，成员列表及任务变更自动刷新。
- **PRISMA：** 保留独立手动填数与选择性导入任务指标，支持更新综述和其他来源分支及指标依据 CSV。未知数值需要确认；研究数与报告数独立，“每份报告对应一项研究”须主动选择。

### 主动学习排序与中文特征

在「首页与设置 → 机器学习」选择模型预设、查询策略与更新间隔，再在初筛的「筛选顺序」开启机器学习排序。算法在运行 ReviewFlow 的本机或团队服务器上训练，不需要模型服务、API 密钥或外部推理。模型拼接**标题、摘要、作者、期刊**作为文本输入，以当前筛选员已保存的纳入（`1`）和排除（`0`）决定作为训练标签，对剩余候选打分。跳过以及旧库中的 `maybe` 不算训练标签。至少需要 **5 条**有效标签。SVM 有待排候选时还需要两类各至少一条。单类下朴素贝叶斯可返回常数分，直到出现另一类标签才有能力区分候选。

| 预设 | 分类器 | 特征与样本权重 |
| --- | --- | --- |
| 经典 `legacy` | 多项式朴素贝叶斯（`alpha=1.0`） | 基础词元、原始词频、`max_df=1.0`。不加权，兼容空预设和旧任务 |
| 优化 `tuned` | 多项式朴素贝叶斯（`alpha=3.822`） | 基础词元与相邻词元二元组、对数词频、`max_df=0.95`、类别权重 |
| SVM `svm` | scikit-learn `LinearSVC`（`C=0.11`、squared hinge） | 与 `tuned` 同一特征参数与样本权重，使用 CSR 稀疏矩阵 |
| 中文优化 `cjk` | 同 `svm` | 与 `svm` 的运行行为相同，保留名称以读取既有任务配置 |

两类标签都存在时，每条纳入的初始权重为 `1`，每条排除为 `n_include / (9.8 × n_exclude)`。两类总样本权重之比为 9.8∶1，再把权重总和归一到训练样本数。SVM 将间隔分数经 sigmoid 映射到 0–1，供排序使用。分数未经概率校准，不能据此自动排除或估算召回率。预设的历史验证条件和结果见[模拟验证报告](https://github.com/RUCbookshelf/mubi-reviewflow/blob/v2.1.6/docs/methodology/results/al_upgrade_verification/REPORT.md)。

**中文处理。** 所有预设默认使用同一支持中英混排的分词器。先做 Unicode NFC 规范化和小写转换，删除标点与符号，按空白和 CJK/非 CJK 交界切分。连续汉字段以滑窗提取重叠的字符二元组，例如「系统综述」形成「系统」「统综」「综述」，单字独立成词元。汉字会阻断跨段的英文词二元组。非 CJK 路径保留字母和数字，剔除内置的小型英文停用词表，保留非停用词及相邻的非停用词组合（如 `systematic_review`）。这一处理无需中文词典、分词模型或语种设置。它使用字形，而非词义，简繁写法没有专门归并，翻译等价也不会自动共享特征。[分词与向量器源码](https://github.com/RUCbookshelf/mubi-reviewflow/blob/v2.1.6/coscreen/al/features.py)

**稀疏 TF-IDF。** 每轮仅用已标注题录拟合按字典序排列的词表和文档频数。经典模式用原始词频 `count`，其余预设用 `1 + ln(count)`，并过滤出现在超过 95% 训练题录中的特征。设 `n` 为训练题录数、`df` 为含该特征的训练题录数，则 `IDF = ln((1+n)/(1+df)) + 1`。每份题录的 TF×IDF 向量按 L2 归一化，预测时忽略词表外词元。只有在所用预设开启额外 n-gram 时，才在已有词元序列上再拼相邻词元。

**查询策略。** `max`（默认）按分数降序，`uncertainty` 按 `abs(score−0.5)` 升序，二者同分保持基准顺序。`mixed` 从降序开始，以种子驱动的 5% 逐位置抽取概率交换随机候选，保持候选集合不变。默认种子为 `42`。另有不依赖人工标签的 `cluster`，按标题和摘要的词法相似度相邻排列，API 分数为 `null`。预设与更新间隔按成员、任务保存。系统默认每 **20 篇**发生变更的决定重排（可设 **1–1000**），每个决定仍即时保存。[策略代码](https://github.com/RUCbookshelf/mubi-reviewflow/blob/v2.1.6/coscreen/al/strategies.py) · [主题聚类说明](https://github.com/RUCbookshelf/mubi-reviewflow/blob/v2.1.6/docs/TOPIC_CLUSTER_ORDER.md)

### 召回证书与停止规则

初筛「停止建议」使用该筛选员的任务进度。达到 **50%、70%、85%、95%** 已筛比例时，界面可以随机选取未判读题录置顶，再由筛选员逐条判读。统计模型设抽样前未筛池大小为 `N`，已发现相关数为 `F`，目标召回为 `R = 0.95`。名义抽验量为 `m = ceil(0.30 × N)`，容许剩余相关数为 `k = floor(F × (1−R) / R)`。开始前应确认抽验覆盖的候选池与进度口径一致，尤其是限定来源的任务。

实际完成足量随机抽验且新纳入为 0 时，对最小违例（池内有 `k+1` 条相关）计算零命中的概率，即 `choose(N−k−1, m) / choose(N, m)`。单次检查的置信度是 1 减去该概率。比如 `N=100、m=30` 且 `k=0` 时，置信度仅为 **30%**。95% 指召回目标，界面说明置信度并非固定 95%，暂不显示具体数值。发现新的相关题录时应继续筛选。重复检查暂无序贯 α 校正，多个检查点的结果不能当作同一个整体置信水平解释。

抽验及其结果由浏览器保存。界面提供停止参考，由研究者决定是否停止。「连续排除 N 条」默认关闭，启用时仅提示进度，不提供召回或置信度依据。[召回证书方法学与验证数据](docs/methodology/recall_certificate.md)

### 排序日志与导出

| 需要留存的材料 | v2.2.0 的获取方式与范围 |
| --- | --- |
| 当前排序快照 | 用登录账号请求 `GET /api/tasks/{task_id}/al/rank`，将返回的 JSON 保存到研究材料。数组 `order` 的顺序就是该次响应的名次，每项含 `zotero_key` 与 `score`。同时返回 `strategy`、`seed`、`n_labeled`、`min_labeled`、`reorder_interval` 等。另存 `GET /al/profiles` 与 `GET /al/settings`（均使用同一任务 API 前缀）可以保留当时的模型预设及设置 |
| 人工筛选决定和变更 | 「导出结果」提供初筛决定 CSV，「轨迹」可导出筛选、编码等已记录的操作。两类文件用于核对人工判断历程，不含每轮机器学习的候选名次和分数 |
| 历史重排批次 | SQLite 库层提供 `rankings` 表以及按候选写入批次的函数，可记录时间、策略、种子、标签数、模型元数据、文献键、从 0 开始的位置和分数。v2.1.6 桌面界面的重排请求只返回当前排序，不调用该写入路径，也没有历史排序 CSV/ZIP 的内置下载入口。需逐轮留档时，应在当轮保存 API 响应 |

为便于复核，可把排序快照、导出时间、ReviewFlow 版本、筛选员及来源范围与同一时点的筛选决定和题录保存到同一研究档案。重新请求接口会用当前标签计算，因此留档时应保存当轮响应。还原浏览器里实际呈现的阅读顺序，还需保留当时的来源筛选和排序覆盖（如抽验置顶）。[筛选排序 API](https://github.com/RUCbookshelf/mubi-reviewflow/blob/v2.1.6/docs/API_REFERENCE.md#active-learning-al-ranking) · [SQLite 批次实现](https://github.com/RUCbookshelf/mubi-reviewflow/blob/v2.1.6/coscreen/db.py#L2316)

### 统计方法验证

统计内核与 R 社区（metafor / meta / metadat）公开发表值做过逐位数值对拍：10 个经典数据集、204 项检查，159 项直接通过，11 项差异经三方对拍全部归因于参考材料本身（内核算术无误），其余 31 项为设计内未运行、3 项只记录无判定参照。夹具、逐项明细、原始语料来源与复现命令见[统计方法验证材料](docs/benchmark/README.md)。

**升级：** 从 [最新 Release](https://github.com/RUCbookshelf/mubi-reviewflow/releases/latest) 获取安装包，升级前备份整个数据目录；各版本的变更与升级注意事项见[更新日志](CHANGELOG.md)。

### 快速开始

**使用安装包**

在 [Releases](https://github.com/RUCbookshelf/mubi-reviewflow/releases) 查看已发布文件；若尚无适合系统的安装包，请按下方说明构建。Windows 安装后从快捷方式启动，程序会检查依赖；缺失或损坏时先询问是否修复，同意后优先使用离线依赖文件。启动不依赖 VBS 脚本引擎。

**从源码运行（Ubuntu / macOS）**

准备 Python 3.12 和 Git。Linux 的 SVG 渲染需要系统 Cairo 库；Ubuntu 可先安装 `python3-venv`、`libcairo2`。随后运行：

```bash
git clone --branch v2.2.0 https://github.com/RUCbookshelf/mubi-reviewflow.git
cd mubi-reviewflow
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r build/requirements-app.txt
python build/launcher.py
```

启动器同时提供页面与 API，并打开浏览器。默认本机端口为 `8613`；端口被占用时尝试其他空闲端口，以实际打开的地址为准。

### 数据存储与协作

| 运行方式 | 默认数据位置 |
| --- | --- |
| 源码运行 | 仓库内 `data/` |
| Windows 安装版 | `%LOCALAPPDATA%\ReviewFlow` |
| macOS 安装版 | `~/Library/Application Support/ReviewFlow` |
| Linux 安装版 | `~/.local/share/ReviewFlow`，或 `XDG_DATA_HOME` 下的 `ReviewFlow` |

上传的 PDF 位于数据目录中的 `tasks/<任务标识>/pdfs`，占用磁盘空间。安装版可在「首页 & 设置 → 外观与存储 → 数据存放位置」迁移到其他目录，**重启应用后生效**。迁移完成前保留原数据；确认新目录正常后再使用清理功能。卸载保留个人研究数据。请另行备份重要材料。

本机使用的数据保存在本机。AI 抽取建议为可选功能且默认关闭：启用后可使用自带钥匙（BYOK）或任务负责人配置的共享钥匙，请求仅发往用户自行配置的服务端点（填本地模型地址即可零出网）；钥匙以明文 JSON 保存在数据目录 `.ai_keys/`（一期不加密；文件权限尽力而为，Windows 下不保证系统级隔离。真正的防线是：界面永不回显明文、无读取他人钥匙的功能、钥匙不进任何导出包）。服务器模式下 AI 请求由服务器发出，成员配置的端点可访问服务器所在内网，详见《AI 抽取建议说明与治理边界》（docs/AI_SUGGESTIONS.zh-CN.md）；每条建议均附原文引文，逐条人工确认后仅填入表单，全程留痕并可通过轨迹与审计导出复查。服务器模式将任务数据持久保存到服务器；同一服务器的任务成员能查看彼此进度，但不能修改他人的个人筛选决定。

团队服务器请按[Ubuntu 服务器部署指南](docs/deployment/UBUNTU_SERVER.md#zh-cn)配置。团队协作必须设置 `REVIEWFLOW_MODE=server`；不要用桌面启动器启动团队服务。账户、任务、导入原件、PDF 和决定保存在服务器数据目录，请备份整个目录。协作与离线合并说明见应用左下角「帮助」及[协作指南](docs/handoff/2026-09-30-cloud-collaboration.md#zh-cn)。

### 构建安装包

请在对应系统上构建；构建需要联网下载运行时和依赖。

| 平台 | 操作 | 输出 |
| --- | --- | --- |
| Windows 10/11 x64 | 安装 Inno Setup 6/7 或 NSIS 3 与 Node.js（运行 JavaScript 静态校验器所需），运行 `build\build_windows.bat` | `build/Output/ReviewFlow-Setup-x64.exe` |
| macOS | 安装 Node.js（三平台本地构建都会运行与 CI 相同的静态校验器与产物核对），`bash build/build_macos.sh` | `build/dist/ReviewFlow.dmg` |
| Linux x86_64 | 安装 Node.js（同上），`bash build/build_linux.sh` | `build/dist/ReviewFlow-x86_64.AppImage` |

macOS 的 Intel 与 Apple Silicon 包应分别在对应架构构建。构建脚本存在不代表最新源码已有对应发布包；请检查发布时间与版本。Windows 详细步骤见[构建与验收说明](build/WINDOWS_TRANSFER.md#zh-cn)。机器可读 API 契约 `docs/openapi.json` 由离线脚本生成：`python build/scripts/export_openapi.py`（运行时仍不暴露 `/openapi.json`）；稳定核心子集的手写[接口参考](docs/API_REFERENCE.md)随源码维护。

本地构建与 CI 一致：四个静态校验器与发布产物核对（`build/verify_release_payload.py`）都会运行；构建期下载的引导文件（嵌入式 Python、固定版本的 pip／setuptools／wheel／packaging wheel、appimagetool）逐一做 sha256 校验后才使用（Windows 侧用 `certutil`），下载缓存也会在每次构建时重新校验——下载失败与校验不符会给出不同提示。引导 wheel 发布后不可变，不再使用滚动的 `get-pip.py`；旧构建留下的 `build/downloads/get-pip.py` 已不再使用，可安全删除。同一检出目录同时只允许一个打包构建（锁目录 `build/.build-dist.lock` / `build/.build-windows.lock`；脚本不会自动接管别人创建的锁，异常退出留下的陈锁会报出持有进程并停止构建，确认没有构建在运行后再手动删除，Linux/macOS 可用 `REVIEWFLOW_BUILD_LOCK_FORCE=1`）。根目录的 `SHA256SUMS.initial-release-snapshot.json` 是首次公开发布时的源码哈希存档（此后不再更新，发布包校验以 Release 附带的 `SHA256SUMS.txt` 为准）。

### 常见问题

- **无法连接 8613**：8613 是默认端口，不是错误代码。登录页提供「连接诊断与修复」。Windows 页面打不开时，可从开始菜单运行「检查与修复 ReviewFlow」，或运行安装目录的 `repair_reviewflow.bat`。
- **依赖修复失败**：查看 `%LOCALAPPDATA%\ReviewFlow\startup_diagnostic.log`。若自带 Python 被删除，重新运行安装 EXE。修复不删除研究数据。
- **反馈问题**：请在 [Issues](https://github.com/RUCbookshelf/mubi-reviewflow/issues) 提供系统、应用版本、复现步骤及已去除个人信息的日志。

### 开发与贡献

```bash
python -m pip install -r build/requirements-app.txt
python -m pip install pytest httpx
python -m pytest build/tests -q
```

| 目录 | 用途 |
| --- | --- |
| `custom_frontend/` | 页面、交互、多语言与 PDF 阅读器 |
| `custom_backend/` | API、认证、任务与文件处理 |
| `coscreen/` | 文献处理、统计计算与导出 |
| `build/` | 启动器与各平台构建脚本 |
| `build/tests/` | 自动化测试 |
| `docs/` | 方法、设计与部署说明 |

欢迎通过 Issue 或 Pull Request 提交问题与改进。统计方法变更请附方法来源、适用条件及可复现的参考结果。请勿提交账号、密钥、研究数据库或未获授权的全文文件。

### 许可证与联系

本项目采用 MIT 许可证，详见根目录 [`LICENSE`](LICENSE)。第三方组件遵循各自许可证，见[第三方许可](THIRD_PARTY_NOTICES.md)与[发布准备说明](OPEN_SOURCE_RELEASE.md#zh-cn)。

作者：**Kang Tairong** · [bookshelf@ruc.edu.cn](mailto:bookshelf@ruc.edu.cn)

---

## English

ReviewFlow is a workspace for systematic reviews and meta-analysis, covering reference import, screening, coding, analysis and records of the research process. Individuals can work locally offline. Teams can deploy it on a server to share references and progress while keeping each reviewer's decisions separate.

Import identity review, withdrawal and restoration by source, links between reports of the same study, and combined filters and personal notes in both screening stages are available. The analysis page can export R reproduction scripts and data, and search terms can be evaluated against a reference set. The PRISMA flow figure comes in a compact and an extended layout, in Chinese or English.

Read PDFs directly during screening and coding. ReviewFlow bundles PdfCraft and PDF.js. Local reading requires no extra downloads. Use the citation link to return to the original passage. Check the source if the document has changed.

**Handing off a task.** A handoff includes submitted decisions and research evidence. It excludes private notes, personal marks and unfinished drafts. Avoid distributing it to blinded reviewers. Full backups contain private data and are disabled by default on servers.

**Import review.** When you request AI suggestions, the configured service can receive bibliographic fields including abstracts. Check permission to share this material first. Review and confirm any changes yourself.

The application uses FastAPI, a browser interface and Python calculation modules. Desktop packages bundle Python and runtime dependencies; users do not need to install Python or WSL. The [Releases](https://github.com/RUCbookshelf/mubi-reviewflow/releases) page lists the current version and available desktop installers.

This page describes the product; per-version changes live in the [Changelog](CHANGELOG.md) (Chinese and English).

### Features

- **Reference import:** RIS files, duplicate handling, import history and original import data.
- **Screening:** title/abstract and PDF full-text screening, with standard or custom exclusion reasons.
- **Active learning:** a naïve Bayes or linear SVM model uses sparse TF-IDF features to prioritize pending records. The reviewer saves each screening decision.
- **Stopping rules and recall certificate:** random sampling at screening checkpoints supports a specified recall target, with a confidence level that varies with the sample and the number of relevant records found.
- **Data extraction & coding:** study information extraction and supporting full-text evidence.
- **AI extraction suggestions (BYOK):** optional coding assistance, off by default; bring your own key or use a task-shared key (OpenAI-compatible endpoints, local Ollama supported for zero outbound traffic); every suggestion carries a server-verified source quote for tracing (full-text quotes carry page numbers; abstract-sourced quotes are labelled as such), adoption is confirmed item by item, and decisions support audit CSV export and Methods report generation.
- **Analysis:** effect sizes, fixed and random effects, heterogeneity, subgroups, meta-regression, sensitivity and small-study effects.
- **Extended methods:** diagnostic accuracy, network meta-analysis, dose–response, IPD, Bayesian and multilevel modules, each with its own input requirements.
- **Risk of bias:** manual assessments using tools such as RoB 2, ROBINS-I and QUADAS-2.
- **Bibliometrics:** bibliometric analysis and evidence map exploration.
- **Research trace:** enabled by default and optional; screening and coding activity records, previews and multilingual exports.
- **Collaboration:** shared task references and team progress, plus offline decision export, merging and adjudication.
- **Exports:** PRISMA diagrams and module-specific DOCX, PPTX and LaTeX materials.

Implementation does not establish validation for every study design. Consult the [analysis assessment](REVIEW_DATA_ANALYSIS_ASSESSMENT.md#en) for assumptions and validation limits. Check results and cite the original methods when publishing.

### Workflow controls and research evidence

- **Home & Settings:** manage tasks, teams, screening, machine learning, coding evidence, appearance and storage. Initial-screening order offers Import, Machine Learning and Random. Random order persists per user, task and source scope.
- **Sources and deduplication:** Source names use the complete imported filename (for example, `01-Wiley.ris`), without inferring names from RIS database metadata. Exact matches are separate from title/fuzzy candidates requiring human review. Multi-source articles appear once in the overall queue when screening or coding by source.
- **Protect existing work:** once decisions or coding have been saved, additional new records are staged for owner review of duplicates and metadata differences before activation. Existing identities, decisions and evidence are retained.
- **Decisions and reasons:** save reusable exclusion reasons separately for initial and full-text screening. Both formal stages are strictly binary (include/exclude); Not Sure Now lives only in pilot screening, and formal saves are rejected with a structured `maybe_disabled` error. Initial Include advances to full-text screening.
- **Data extraction & coding:** add text, page references and PNG/JPEG/WebP evidence per dimension. Owners may require evidence for selected dimensions; incomplete work can be saved as a draft and is not counted as complete.
- **Undo and Trace:** guarded Undo is available in initial screening, full-text screening and coding. Open linked articles from Trace to correct current results; only an eligible latest save can be undone directly, rather than restoring arbitrary historical snapshots.
- **Team management:** one panel contains members/progress, stage source permissions, screening options and imported sources. Task owner / Coder / Adjudicator badges and member action menus identify responsibilities. Owners choose All / Selected / Paused per stage; membership and task lists refresh automatically.
- **PRISMA:** preserve standalone manual entry and selective task-metric import, with updated-review and other-source branches and metric-provenance CSV. Unknown values need confirmation. Study and report counts are independent; one report per study is an explicit shortcut.

### Active learning and Chinese text features

Choose a model profile, query strategy and refresh interval under **Home & Settings → Machine Learning**, then select **Machine Learning** in the initial-screening order menu. Training runs on the machine or server hosting ReviewFlow, with no model service or API key required. The input to the model is the concatenated **title, abstract, authors and journal**. It learns from the current reviewer's saved include (`1`) and exclude (`0`) decisions and scores pending candidates. Skips and legacy `maybe` decisions do not supply training labels. The minimum is **five** labels. With candidates to rank, SVM also needs both classes. The naïve Bayes profiles can return constant scores when only one class is present.

| Profile | Classifier | Features and sample weighting |
| --- | --- | --- |
| Classic `legacy` | Multinomial naïve Bayes (`alpha=1.0`) | Base tokens, raw term frequency, `max_df=1.0`, no reweighting. Matches the fallback when no profile is set |
| Tuned `tuned` | Multinomial naïve Bayes (`alpha=3.822`) | Base tokens and adjacent token pairs, log term frequency, `max_df=0.95`, class reweighting |
| SVM `svm` | scikit-learn `LinearSVC` (`C=0.11`, squared hinge) | Same feature parameters and weighting as `tuned`, with a sparse CSR matrix |
| Chinese-optimized `cjk` | Same as `svm` | Identical runtime behavior. The name is retained for existing configurations |

With both classes present, each inclusion starts with weight `1` and each exclusion with `n_include / (9.8 × n_exclude)`. This sets the ratio of total include to exclude weight to 9.8:1. The weights are then scaled to sum to the number of training records. The SVM applies a sigmoid to its decision margin for a 0–1 ranking score. The resulting score is uncalibrated and supplies no recall guarantee. The historical validation report gives the tested datasets and conditions. [Simulation and validation report](https://github.com/RUCbookshelf/mubi-reviewflow/blob/v2.1.6/docs/methodology/results/al_upgrade_verification/REPORT.md)

**Chinese and mixed-language records.** Every profile uses the same default tokenizer. It applies Unicode NFC normalization and lowercasing, removes punctuation and symbols, and separates spans at whitespace and CJK/non-CJK transitions. A contiguous Han-character span yields overlapping character bigrams, such as 系统, 统综 and 综述 from 系统综述. An isolated character is retained. A CJK span interrupts English word pairs. The non-CJK path keeps letters and numbers, drops a small English stopword list and emits the remaining words and adjacent non-stopword pairs such as `systematic_review`. This uses written forms without a dictionary or language setting. Simplified and traditional spellings and translation equivalents have no dedicated normalization. [Tokenizer and vectorizer](https://github.com/RUCbookshelf/mubi-reviewflow/blob/v2.1.6/coscreen/al/features.py)

**Sparse TF-IDF.** At each training round, the vectorizer fits a lexicographically ordered vocabulary on the labelled records. Classic uses raw frequency `count`. The other profiles use `1 + ln(count)` and drop features occurring in more than 95% of training records. For `n` training records and document frequency `df`, `IDF = ln((1+n)/(1+df)) + 1`. TF×IDF is L2-normalized per record. Prediction ignores out-of-vocabulary tokens. Additional n-grams, when enabled by the profile, are formed over the existing token sequence.

**Query strategies.** `max` (the default) sorts by descending score. `uncertainty` sorts by ascending `abs(score−0.5)`. Both retain base order for ties. `mixed` starts from descending scores and uses seeded swaps with a 5% trigger probability per position, preserving the candidate set. The default seed is `42`. `cluster` needs no labels or trained classifier and puts lexically similar titles and abstracts near each other. Its API scores are `null`. The model profile and refresh interval are saved per member and task. The default is to re-rank after **20** changed article decisions (configurable from **1 to 1000**). Decisions are saved immediately. [Query strategy implementation](https://github.com/RUCbookshelf/mubi-reviewflow/blob/v2.1.6/coscreen/al/strategies.py) · [Topic-cluster ordering](https://github.com/RUCbookshelf/mubi-reviewflow/blob/v2.1.6/docs/TOPIC_CLUSTER_ORDER.md)

### Recall certificate and stopping rules

The initial-screening **Stopping guidance** panel uses the reviewer's task progress. At **50%, 70%, 85% or 95%** screened, it can move a random sample of pending records to the top for human review. With `N` pending records before sampling, `F` relevant records already found and recall target `R = 0.95`, the nominal sample size is `m = ceil(0.30 × N)` and the largest tolerable number of relevant records left is `k = floor(F × (1−R) / R)`. Check that the sampled pool matches the progress denominator, especially when screening selected sources.

After a sufficient random sample has been reviewed with zero new inclusions, the hypergeometric calculation considers the smallest violation, in which the pool has `k+1` relevant records. The probability of zero hits under that condition is `choose(N−k−1, m) / choose(N, m)`. The single-check confidence is one minus this probability. With `N=100`, `m=30` and `k=0`, for example, confidence is only **30%**. The 95% figure is the recall target. The UI says that confidence is not a fixed 95% and does not yet show the numeric value. A new relevant record in the sample calls for continued screening. The product does not yet apply sequential alpha adjustment, so several checkpoint results do not jointly carry one stated confidence level.

The browser stores the sample and its outcome. The reviewer decides when to stop. The consecutive-exclusion threshold is off by default and serves as a progress reminder when enabled. [Recall certificate methodology and validation data](docs/methodology/recall_certificate.md)

### Ranking logs and exports

| Material | How to capture it in v2.2.0 |
| --- | --- |
| Current ranking snapshot | Save the authenticated JSON response from `GET /api/tasks/{task_id}/al/rank`. The array `order` records the rank of each pending `zotero_key` and its `score`. The response includes `strategy`, `seed`, `n_labeled`, `min_labeled` and `reorder_interval`. Save `GET /al/profiles` and `GET /al/settings` under the same task API prefix to capture the active profile and settings |
| Screening decisions and changes | **Export results** provides the initial-screening decisions CSV. **Trace** exports recorded screening and coding actions. These exports document human actions and omit the per-round model ranks and scores |
| Historical ranking batches | The SQLite layer has a `rankings` table and a writer for timestamp, strategy, seed, label count, model metadata, candidate key, zero-based position and score. The v2.1.6 desktop ranking request returns the current order without calling that writer. There is no built-in CSV/ZIP download for ranking history. Capture the response during each round if a chronological record is needed |

For a reproducible record, save the ranking response, timestamp, software version, reviewer and source scope alongside the decisions and references from the same point in time. A fresh API request recalculates with the current labels, so capture the response for the round of interest. The browser's actual reading order also depends on source filtering and overrides such as sampled records promoted to the top. [Ranking API](https://github.com/RUCbookshelf/mubi-reviewflow/blob/v2.1.6/docs/API_REFERENCE.md#active-learning-al-ranking) · [SQLite batch implementation](https://github.com/RUCbookshelf/mubi-reviewflow/blob/v2.1.6/coscreen/db.py#L2316)

### Statistical method validation

The statistical kernel was compared value by value against published results from the R ecosystem (metafor / meta / metadat): 10 classic datasets and 204 checks, 159 direct matches, 11 differences all traced to the reference material itself (no algorithmic error in the kernel), with the remaining 31 not run by design and 3 recorded as informational without a reference verdict. Fixtures, per-check details, source of the raw corpora and reproduction commands are in the [statistical validation dossier](docs/benchmark/README.md).

**Upgrading:** download from the [latest Release](https://github.com/RUCbookshelf/mubi-reviewflow/releases/latest) and back up the complete data directory first; per-version changes and upgrade notes live in the [Changelog](CHANGELOG.md).

### Getting started

Check [Releases](https://github.com/RUCbookshelf/mubi-reviewflow/releases) for available packages. If no suitable package is available, build one using the instructions below. Windows checks dependencies at startup and asks before repairing missing or damaged dependencies, using bundled offline files where available. VBScript is not required.

For source use on Ubuntu or macOS, install Python 3.12 and Git. Linux SVG rendering requires Cairo; on Ubuntu install `python3-venv` and `libcairo2` as needed.

```bash
git clone --branch v2.2.0 https://github.com/RUCbookshelf/mubi-reviewflow.git
cd mubi-reviewflow
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r build/requirements-app.txt
python build/launcher.py
```

The launcher serves the UI and API together and opens a browser. The default local port is `8613`; another available port is used if needed. Use the address opened by the launcher.

### Storage and collaboration

Source runs use the repository's `data/` folder. Installed applications default to:

- Windows: `%LOCALAPPDATA%\ReviewFlow`
- macOS: `~/Library/Application Support/ReviewFlow`
- Linux: `~/.local/share/ReviewFlow`, or `ReviewFlow` under `XDG_DATA_HOME`.

Uploaded PDFs are stored under `tasks/<task-id>/pdfs` inside the data folder. In installed applications, use **Home & Settings → Appearance & storage → Data location** to migrate data. **Restart the application to apply the change.** The original data is retained until you confirm the new location and use the cleanup option. Uninstalling retains personal research data; keep separate backups.

Local mode stores research data locally. AI extraction suggestions are optional and off by default: once enabled they run on your own key (BYOK) or a task-shared key configured by the task owner, and requests go only to the endpoint you configure (point it at a local model such as Ollama for zero outbound traffic). Keys are stored as plaintext JSON in the data directory under `.ai_keys/` (not encrypted in phase 1; file permissions are best effort and system-level isolation is not guaranteed on Windows — the real safeguards are: the UI never echoes key plaintext, no feature can read another user's key, and keys never enter any export package). In server mode AI requests are sent by the server, and a member-configured endpoint can reach the server's internal network — see docs/AI_SUGGESTIONS.zh-CN.md (Chinese) for the full disclosure. Every suggestion carries a verbatim source quote, requires per-item human confirmation before filling the form, and is fully traceable with auditable exports. Server mode persists task data on the server. Task members can see each other's progress without changing another reviewer's personal decisions.

For team deployment, follow the [Ubuntu server deployment guide](docs/deployment/UBUNTU_SERVER.md#en). Team collaboration requires `REVIEWFLOW_MODE=server`; do not use the desktop launcher for the team service. Accounts, tasks, imported originals, PDFs, and decisions are stored in the server data directory, which should be backed up in full. See **Help** in the sidebar and the [collaboration guide](docs/handoff/2026-09-30-cloud-collaboration.md#en) for collaboration and offline merging.

### Building packages

Build on the target operating system with an internet connection.

| Platform | Command / preparation | Output |
| --- | --- | --- |
| Windows 10/11 x64 | Install Inno Setup 6/7 or NSIS 3 plus Node.js (required to run the JavaScript static validators); run `build\build_windows.bat` | `build/Output/ReviewFlow-Setup-x64.exe` |
| macOS | Install Node.js, then `bash build/build_macos.sh` | `build/dist/ReviewFlow.dmg` |
| Linux x86_64 | Install Node.js, then `bash build/build_linux.sh` | `build/dist/ReviewFlow-x86_64.AppImage` |

Build Intel and Apple Silicon macOS packages separately on the corresponding architecture. Check release dates and versions: a build script does not imply that an up-to-date binary is published. See the [Windows build guide](build/WINDOWS_TRANSFER.md#en).

A local build matches CI: the four static validators and the release-payload comparison (`build/verify_release_payload.py`) always run. Bootstrap downloads (embedded Python, fixed-version pip / setuptools / wheel / packaging wheels, appimagetool) are sha256-verified before use (via `certutil` on Windows), and the download cache is re-verified on every run - download failures and checksum mismatches produce different messages. The bootstrap wheels are immutable once published and the rolling `get-pip.py` is no longer used; a `build/downloads/get-pip.py` left by an older build can be deleted safely. Only one packaging build may run per checkout at a time (lock folders `build/.build-dist.lock` / `build/.build-windows.lock`; the script never takes over a lock somebody else created - a stale lock from a crashed build reports its owner and stops the build, so delete it manually once you have confirmed no build is running; on Linux/macOS you can use `REVIEWFLOW_BUILD_LOCK_FORCE=1`). The root `SHA256SUMS.initial-release-snapshot.json` is the source-digest archive of the initial public release - it is not updated afterwards; verify release packages against the `SHA256SUMS.txt` published with each Release.

### Troubleshooting and contributing

`8613` is a port, not an error code. Use **Connection diagnostics and repair** on the login page. If the Windows page cannot load, use **检查与修复 ReviewFlow** in the Start menu or `repair_reviewflow.bat` in the installation folder. Dependency logs are in `%LOCALAPPDATA%\ReviewFlow\startup_diagnostic.log`. Reinstall the application if bundled Python is missing.

Report reproducible problems through [Issues](https://github.com/RUCbookshelf/mubi-reviewflow/issues), including your OS, version and sanitized logs. Pull requests are welcome. Statistical changes should include method sources, assumptions and reproducible reference results. Do not commit credentials, research databases or unauthorized full texts.

```bash
python -m pip install -r build/requirements-app.txt
python -m pip install pytest httpx
python -m pytest build/tests -q
```

Code is organized into `custom_frontend/` (UI), `custom_backend/` (API), `coscreen/` (research logic), `build/` (launchers and packaging), `build/tests/` and `docs/`.

### License and contact

This project is licensed under the MIT License; see the root [`LICENSE`](LICENSE). Third-party components retain their respective licenses. See [third-party notices](THIRD_PARTY_NOTICES.md) and [release preparation](OPEN_SOURCE_RELEASE.md#en).

Author: **Kang Tairong** · [bookshelf@ruc.edu.cn](mailto:bookshelf@ruc.edu.cn)

---


## Español

ReviewFlow reúne la importación de referencias, el cribado, la codificación, el análisis y el registro del proceso de revisión sistemática y metaanálisis. Puede utilizarse sin conexión en un ordenador personal o desplegarse en un servidor para colaborar, manteniendo separadas las decisiones de cada revisor.

### Funciones

- Importación RIS, detección y gestión de duplicados, historial y trazabilidad de los archivos originales.
- Cribado de título/resumen y de texto completo en PDF; motivos de exclusión estándar o personalizados.
- Ordenación asistida por aprendizaje automático; las decisiones de inclusión, duda y exclusión siguen correspondiendo al usuario.
- Codificación de estudios con evidencia del texto completo; análisis de tamaños del efecto, heterogeneidad, subgrupos, metarregresión y sensibilidad.
- Evaluación manual del riesgo de sesgo, bibliometría, mapas de evidencia, colaboración y diagramas PRISMA.
- Registro de investigación opcional y exportación de materiales, según el módulo, a DOCX, PPTX o LaTeX.

La disponibilidad de un método no significa que esté validado para todos los diseños. Consulte la [evaluación de análisis](REVIEW_DATA_ANALYSIS_ASSESSMENT.md#es), compruebe los resultados y cite las fuentes metodológicas.

### Controles del flujo de trabajo y evidencia

- **Inicio y configuración:** seis pestañas reúnen Resumen, Tareas y equipo, Cribado, Aprendizaje automático, Extracción y codificación de datos, Apariencia y almacenamiento. Orden inicial: Importación / Aprendizaje automático / Aleatorio; el orden aleatorio persiste por usuario, tarea y conjunto de fuentes.
- **Fuentes y duplicados:** Las fuentes usan el nombre completo del archivo importado (por ejemplo, `01-Wiley.ris`), sin inferirlo de metadatos RIS. Las coincidencias exactas se separan de candidatos por título/similitud para revisión humana. Una referencia de varias fuentes aparece una sola vez en la cola global.
- **Trabajo existente:** tras guardar decisiones o codificación, los nuevos registros de importaciones adicionales quedan pendientes de revisión de duplicados y diferencias de metadatos por el propietario antes de activarse. Se conservan identidades, decisiones y evidencia.
- **Decisiones y motivos:** bibliotecas de motivos reutilizables separadas para ambos cribados. No estoy seguro aún se configura por etapa. Incluir y No estoy seguro aún iniciales avanzan al texto completo; la incertidumbre en texto completo queda sin resolver y no permite pasar a codificación. Las rondas opcionales 2, 3, 4 o posteriores revisan solo registros aún inciertos; al detenerlas pasan al texto completo.
- **Extracción y codificación:** texto, páginas e imágenes PNG/JPEG/WebP por dimensión. El propietario puede exigir evidencia; un borrador incompleto se guarda sin contarse como finalizado.
- **Deshacer y trazabilidad:** deshacer protegido en las tres etapas; abrir un artículo vinculado desde el registro para corregir sus valores actuales. Solo se deshace directamente el último guardado admisible, no cualquier instantánea histórica.
- **Equipo:** un panel integra miembros/progreso, fuentes permitidas por etapa, opciones de cribado y fuentes importadas. Insignias Responsable de la tarea / Revisor y codificador / Adjudicador y menús de miembros indican responsabilidades. El propietario elige Todas / Seleccionadas / En pausa; miembros y tareas se actualizan automáticamente.
- **PRISMA:** entrada manual independiente o importación selectiva de métricas, revisiones actualizadas/otras fuentes y CSV de procedencia. Los valores desconocidos necesitan confirmación; estudios e informes son independientes, con un atajo explícito de un informe por estudio.
- **Certificado de recall y reglas de detención:** en los puntos de control (50/70/85/95 %), una muestra aleatoria del material sin cribar, evaluada manualmente sin nuevos hallazgos, permite declarar un recall total ≥ 95 % según el límite superior hipergeométrico; la interfaz indica que la confianza no es un 95 % fijo (tabla exacta en el informe) y las rachas de exclusiones son solo un aviso de progreso, sin garantía de seguridad. Metodología y datos: [certificado de recall](docs/methodology/recall_certificate.md).
- **Validación de métodos estadísticos:** el núcleo estadístico se contrastó valor por valor con resultados publicados del ecosistema R (metafor / meta / metadat): 10 conjuntos de datos clásicos y 204 comprobaciones, 159 coincidencias directas, 11 diferencias atribuidas por completo al material de referencia (ningún error algorítmico en el núcleo), 31 no ejecutadas por diseño y 3 solo informativas sin veredicto de referencia. Fixtures, detalle por comprobación y comandos de reproducción: [materiales de validación estadística](docs/benchmark/README.md).

**Actualización:** descargue la [última versión](https://github.com/RUCbookshelf/mubi-reviewflow/releases/latest) y respalde toda la carpeta de datos. El cliente 2.0.5 puede no avisar de 2.0.5.1; descargue el parche directamente. El comprobador corregido admite versiones de cuatro componentes.

### Inicio y datos

Descargue el instalador disponible para su sistema desde [Releases](https://github.com/RUCbookshelf/mubi-reviewflow/releases). Los instaladores de escritorio incluyen Python y sus dependencias. Para ejecutar el código fuente en Ubuntu o macOS, prepare Python 3.12 y Git; en Linux instale Cairo y `python3-venv` si son necesarios, y siga los comandos de la sección [English](#english).

Los datos se guardan localmente de forma predeterminada: Windows `%LOCALAPPDATA%\ReviewFlow`, macOS `~/Library/Application Support/ReviewFlow` y Linux `~/.local/share/ReviewFlow` o `XDG_DATA_HOME`. Los PDF ocupan espacio dentro de la carpeta de datos. La ubicación puede migrarse desde Inicio y configuración; reinicie la aplicación para aplicar el cambio y mantenga copias de seguridad. El modo servidor conserva los datos en el servidor; use almacenamiento persistente y HTTPS para el acceso externo. Las funciones de IA en línea envían las solicitudes pertinentes al servicio configurado. Para el despliegue de equipos, consulte la [guía de servidor Ubuntu](docs/deployment/UBUNTU_SERVER.md#es).

### Compilación, ayuda y licencia

Las instrucciones para Windows, macOS y Linux están en [Construir paquetes](#building-packages). Consulte la ayuda de la barra lateral y la [guía de colaboración](docs/handoff/2026-09-30-cloud-collaboration.md#es). Para informar un problema, abra un [Issue](https://github.com/RUCbookshelf/mubi-reviewflow/issues) con el sistema, la versión y los pasos para reproducirlo; quite los datos personales de los registros. Las contribuciones pueden enviarse mediante Pull Request. Licencia MIT: [`LICENSE`](LICENSE). Autor: **Kang Tairong** · [bookshelf@ruc.edu.cn](mailto:bookshelf@ruc.edu.cn).

## 日本語

ReviewFlowは、文献の取り込み、スクリーニング、コーディング、分析、研究過程の記録をまとめたシステマティックレビュー／メタ分析用ワークスペースです。個人はローカルでオフライン利用でき、チームはサーバーに配置して進捗を共有しながら、各レビュアーの判断を分けて保存できます。

### 主な機能

- RIS取り込み、重複候補の確認、インポート履歴、元ファイルの追跡。
- タイトル／抄録スクリーニング、PDF全文スクリーニング、標準またはカスタムの除外理由。
- 機械学習による閲覧順の補助。採用・保留・除外の判断はユーザーが行います。
- 全文根拠を伴う研究情報のコーディング、効果量、異質性、サブグループ、メタ回帰、感度分析。
- バイアスリスクの評価、文献計量、エビデンスマップ、チーム共同作業、PRISMAフロー図。
- 研究履歴の記録と、各モジュールに応じたDOCX／PPTX／LaTeX出力。

機能が実装されていることは、すべての研究デザインで妥当性が確認されたことを意味しません。[分析機能の評価](REVIEW_DATA_ANALYSIS_ASSESSMENT.md#ja)を確認し、結果を検証して方法論の原典を引用してください。

### ワークフロー管理と研究の根拠

- **ホームと設定：** 概要、タスクとチーム、スクリーニング、機械学習、データ抽出とコーディング、外観と保存先の6タブ。初期スクリーニング順は取り込み順／機械学習／ランダムで、ランダム順はユーザー・タスク・対象ソースごとに保持します。
- **ソースと重複：** ソース名は取り込んだファイル名全体（例：`01-Wiley.ris`）を使用し、RISのデータベースメタデータから推測しません。完全一致と、手動確認が必要なタイトル・類似候補を区別し、複数ソースの文献は全体キューに一度だけ表示します。
- **既存作業の保護：** 判断やコーディングを保存した後の追加取り込みは、新規記録を一時保留し、所有者が重複・メタデータ差異を確認して有効化します。識別子、判断、根拠は保持します。
- **判断と除外理由：** 初期／全文の理由ライブラリを別々に保存します。今は判断できないは各段階で設定できます。初期の採用・今は判断できないは全文へ進み、全文の今は判断できないは未解決のままでコーディング対象にはなりません。 第2、第3、第4以降の選別を任意で行い、判断できない文献だけを再確認できます。続けない場合は全文選別へ進みます。
- **データ抽出とコーディング：** 各項目に文章、ページ、PNG/JPEG/WebP画像を添付できます。所有者は根拠を必須にでき、不完全な内容は下書きとして保存し、完了には数えません。
- **取り消しと履歴：** 3段階で保護付き取り消しを利用できます。履歴から文献を開いて現在値を修正できますが、直接取り消せるのは条件を満たす直近の保存のみです。
- **チーム：** メンバーと進捗、段階別ソース、判断設定、取り込み済みソースを一つのパネルにまとめます。タスク所有者／スクリーニング・コーディング担当／判定担当者のバッジと操作メニューを表示し、所有者は全ソース／選択／一時停止を設定します。メンバーとタスク一覧は自動更新します。
- **PRISMA：** 独立した手入力と選択的なタスク指標取り込みを維持し、更新レビュー・その他ソースと指標の由来CSVに対応します。不明値は確認が必要です。研究数と報告数は独立し、1報告＝1研究は明示的に選択します。
- **リコール証明と停止ルール：** チェックポイント（50/70/85/95%）到達時に未スクリーニングのプールから無作為抽出して手動判定し、新規関連文献が0件なら、超幾何上界に基づく「総合リコール≥95%」の停止提案を出します。界面は信頼度が固定95%ではないことを明示し（正確な数値表はレポート参照）、連続除外は進捗のヒントのみで安全保証はありません。方法論とデータ：[リコール証明書](docs/methodology/recall_certificate.md)。
- **統計手法の検証：** 統計カーネルを R コミュニティ（metafor / meta / metadat）の公開値と数値単位で照合しました。古典的な 10 データセット・204 項目の検査で 159 項目が直接一致し、11 項目の差異はすべて参照資料側に帰属（カーネルにアルゴリズム誤りなし）、残る 31 項目は設計上未実行、3 項目は参照判定なしの記録のみです。フィクスチャ、項目別の明細と再現コマンド：[統計検証資料](docs/benchmark/README.md)。

**更新：** データフォルダー全体をバックアップしてから[最新版](https://github.com/RUCbookshelf/mubi-reviewflow/releases/latest)を取得してください。2.0.5は2.0.5.1を自動通知しない場合があるため、直接ダウンロードしてください。修正版は4要素のバージョンに対応します。

### はじめに・データ保存

対応するデスクトップ版を[Releases](https://github.com/RUCbookshelf/mubi-reviewflow/releases)から入手してください。インストーラーにはPythonと実行依存関係が含まれます。Ubuntu／macOSでソースから実行する場合はPython 3.12とGitを用意し、Linuxでは必要に応じてCairoと`python3-venv`をインストールして、[English](#english)の手順を実行してください。

データは既定でローカルに保存されます。Windowsは`%LOCALAPPDATA%\ReviewFlow`、macOSは`~/Library/Application Support/ReviewFlow`、Linuxは`~/.local/share/ReviewFlow`または`XDG_DATA_HOME`配下です。PDFはデータフォルダー内に保存されます。保存先を移行した後はアプリを再起動し、別途バックアップを保管してください。サーバーモードではデータはサーバーに保存されます。外部公開には永続ストレージとHTTPSを使用してください。オンラインAI機能では設定したサービスに該当するリクエストが送信されます。チームサーバーの手順は[Ubuntuサーバー構築ガイド](docs/deployment/UBUNTU_SERVER.md#ja)を参照してください。

### ビルド・サポート・ライセンス

Windows、macOS、Linuxのビルド方法は[パッケージのビルド](#building-packages)を参照してください。サイドバーのヘルプと[共同作業ガイド](docs/handoff/2026-09-30-cloud-collaboration.md#ja)も利用できます。不具合は、OS、バージョン、再現手順を添えて[Issue](https://github.com/RUCbookshelf/mubi-reviewflow/issues)へ報告してください。ログから個人情報を削除してください。ライセンスはMIT（[`LICENSE`](LICENSE)）。作者：**Kang Tairong** · [bookshelf@ruc.edu.cn](mailto:bookshelf@ruc.edu.cn)。

## Português

O ReviewFlow reúne importação de referências, triagem, codificação, análise e registro do processo de revisão sistemática e meta-análise. Pode ser usado offline localmente ou implantado em um servidor para colaboração, mantendo separadas as decisões de cada revisor.

### Recursos

- Importação RIS, identificação e revisão de duplicatas, histórico e rastreabilidade dos arquivos originais.
- Triagem de título/resumo e de texto completo em PDF, com motivos de exclusão padrão ou personalizados.
- Ordenação de leitura assistida por aprendizado de máquina; as decisões de incluir, deixar em dúvida ou excluir pertencem ao usuário.
- Codificação de estudos com evidências do texto completo; tamanhos de efeito, heterogeneidade, subgrupos, meta-regressão e análises de sensibilidade.
- Avaliação manual de risco de viés, bibliometria, mapas de evidências, colaboração e diagramas PRISMA.
- Registro da pesquisa e exportação, conforme o módulo, para DOCX, PPTX ou LaTeX.

A implementação de um método não comprova sua validação para todos os delineamentos. Consulte a [avaliação dos recursos de análise](REVIEW_DATA_ANALYSIS_ASSESSMENT.md#pt), confira os resultados e cite as fontes metodológicas.

### Controles do fluxo de trabalho e evidências

- **Início e configurações:** seis abas organizam Visão geral, Tarefas e equipe, Triagem, Aprendizado de máquina, Extração e codificação de dados, Aparência e armazenamento. Ordem inicial: Importação / Aprendizado de máquina / Aleatória; a ordem aleatória persiste por usuário, tarefa e conjunto de fontes.
- **Fontes e duplicatas:** Os nomes das fontes usam o nome completo do arquivo importado (por exemplo, `01-Wiley.ris`), sem inferência pelos metadados RIS. Correspondências exatas são separadas de candidatos por título/similaridade para revisão humana. Um artigo de várias fontes aparece uma vez na fila global.
- **Trabalho existente:** após salvar decisões ou codificação, novos registros de importações adicionais ficam aguardando revisão de duplicatas e diferenças de metadados pelo proprietário antes da ativação. Identidades, decisões e evidências são mantidas.
- **Decisões e motivos:** bibliotecas reutilizáveis separadas para triagem inicial e texto completo. Ainda não tenho certeza é configurável por etapa. Incluir e Ainda não tenho certeza iniciais avançam ao texto completo; a incerteza no texto completo continua pendente e não autoriza codificação. Rodadas opcionais 2, 3, 4 ou posteriores revisam apenas os registros ainda incertos; ao parar, seguem para o texto completo.
- **Extração e codificação:** texto, páginas e imagens PNG/JPEG/WebP por dimensão. O proprietário pode exigir evidências; rascunhos incompletos são salvos sem contar como concluídos.
- **Desfazer e histórico:** desfazer protegido nas três etapas; abrir artigos vinculados ao histórico para corrigir valores atuais. Apenas o último salvamento elegível pode ser desfeito diretamente, sem restaurar instantâneos históricos arbitrários.
- **Equipe:** um painel reúne membros/progresso, fontes por etapa, opções de triagem e fontes importadas. Insígnias Responsável pela tarefa / Revisor e codificador / Adjudicador e menus de membros indicam responsabilidades. O proprietário escolhe Todas / Selecionadas / Pausada; membros e tarefas atualizam automaticamente.
- **PRISMA:** entrada manual independente ou importação seletiva de métricas, revisões atualizadas/outras fontes e CSV de procedência. Valores desconhecidos exigem confirmação; estudos e relatórios são independentes, com atalho explícito de um relatório por estudo.
- **Certificado de recall e regras de parada:** nos pontos de verificação (50/70/85/95%), uma amostra aleatória do acervo não triado, julgada manualmente sem novos achados, sustenta a declaração de recall total ≥ 95% com base no limite hipergeométrico; a interface indica que a confiança não é um 95% fixo (tabela exata no relatório) e sequências de exclusões são apenas aviso de progresso, sem garantia de segurança. Metodologia e dados: [certificado de recall](docs/methodology/recall_certificate.md).
- **Validação de métodos estatísticos:** o núcleo estatístico foi conferido valor a valor com resultados publicados do ecossistema R (metafor / meta / metadat): 10 conjuntos de dados clássicos e 204 verificações, 159 concordâncias diretas, 11 diferenças integralmente atribuídas ao material de referência (nenhum erro algorítmico no núcleo), 31 não executadas por decisão de projeto e 3 apenas informativas sem veredito de referência. Fixtures, detalhe por verificação e comandos de reprodução: [materiais de validação estatística](docs/benchmark/README.md).

**Atualização:** baixe a [versão mais recente](https://github.com/RUCbookshelf/mubi-reviewflow/releases/latest) e faça backup de toda a pasta de dados. O cliente 2.0.5 pode não avisar sobre 2.0.5.1; baixe o corretivo diretamente. A verificação corrigida aceita versões com quatro componentes.

### Como começar e onde ficam os dados

Baixe o instalador disponível para seu sistema em [Releases](https://github.com/RUCbookshelf/mubi-reviewflow/releases). Os instaladores incluem Python e as dependências. Para executar o código-fonte no Ubuntu ou macOS, instale Python 3.12 e Git; no Linux, instale Cairo e `python3-venv` se necessário e siga os comandos na seção [English](#english).

Por padrão, os dados ficam no computador: Windows `%LOCALAPPDATA%\ReviewFlow`, macOS `~/Library/Application Support/ReviewFlow` e Linux `~/.local/share/ReviewFlow` ou em `XDG_DATA_HOME`. PDFs ficam na pasta de dados. A migração do local de armazenamento é feita em Início e configurações e requer reiniciar o aplicativo. Mantenha cópias de segurança. No modo servidor, os dados ficam no servidor; use armazenamento persistente e HTTPS para acesso externo. Recursos de IA online enviam as solicitações pertinentes ao serviço configurado. Para implantação em equipe, consulte o [guia de servidor Ubuntu](docs/deployment/UBUNTU_SERVER.md#pt).

### Compilação, suporte e licença

As instruções para Windows, macOS e Linux estão em [Build packages](#building-packages). Consulte a ajuda na barra lateral e o [guia de colaboração](docs/handoff/2026-09-30-cloud-collaboration.md#pt). Para relatar um problema, abra um [Issue](https://github.com/RUCbookshelf/mubi-reviewflow/issues) com sistema, versão e etapas para reproduzi-lo; remova dados pessoais dos registros. Contribuições são bem-vindas por Pull Request. Licença MIT: [`LICENSE`](LICENSE). Autor: **Kang Tairong** · [bookshelf@ruc.edu.cn](mailto:bookshelf@ruc.edu.cn).

## Deutsch

ReviewFlow bündelt Literaturimport, Screening, Kodierung, Analyse und die Dokumentation des Forschungsprozesses für systematische Reviews und Metaanalysen. Einzelpersonen können lokal offline arbeiten. Teams können die Anwendung auf einem Server betreiben und Fortschritte teilen, während die Entscheidungen der einzelnen Reviewer getrennt bleiben.

### Funktionen

- RIS-Import, Erkennung und Prüfung von Duplikaten, Importverlauf und Rückverfolgbarkeit der Originaldateien.
- Titel-/Abstract-Screening und PDF-Volltextscreening mit standardisierten oder eigenen Ausschlussgründen.
- Lesereihenfolge mit maschinellem Lernen; über Einschluss, Unsicherheit und Ausschluss entscheidet weiterhin der Nutzer.
- Studienkodierung mit Volltextbelegen; Effektgrößen, Heterogenität, Subgruppen, Metaregression und Sensitivitätsanalysen.
- Manuelle Bewertung des Verzerrungsrisikos, Bibliometrie, Evidenzkarten, Zusammenarbeit und PRISMA-Flussdiagramme.
- Forschungsprotokoll und je nach Modul Export als DOCX, PPTX oder LaTeX.

Eine implementierte Methode ist nicht automatisch für jedes Studiendesign validiert. Lesen Sie die [Bewertung der Analysefunktionen](REVIEW_DATA_ANALYSIS_ASSESSMENT.md#de), prüfen Sie die Ergebnisse und zitieren Sie die methodischen Originalquellen.

### Workflow-Steuerung und Forschungsbelege

- **Startseite und Einstellungen:** sechs Register für Übersicht, Aufgaben und Team, Screening, Maschinelles Lernen, Datenextraktion und Kodierung, Darstellung und Speicherung. Erstscreening-Reihenfolge: Import / Maschinelles Lernen / Zufällig; die Zufallsreihenfolge bleibt je Nutzer, Aufgabe und Quellenumfang erhalten.
- **Quellen und Duplikate:** Quellennamen entsprechen dem vollständigen importierten Dateinamen (z. B. `01-Wiley.ris`), ohne Ableitung aus RIS-Metadaten. Exakte Treffer werden von manuell zu prüfenden Titel-/Ähnlichkeitskandidaten getrennt. Artikel mit mehreren Quellen erscheinen einmal in der Gesamtwarteschlange.
- **Bestehende Arbeit:** nach gespeicherten Entscheidungen oder Kodierungen bleiben neue zusätzliche Importdatensätze zunächst vorgemerkt. Der Eigentümer prüft Duplikate und Metadatenunterschiede vor der Aktivierung; Identitäten, Entscheidungen und Belege bleiben erhalten.
- **Entscheidungen und Gründe:** getrennte wiederverwendbare Ausschlussgründe für Erst- und Volltextscreening. Im Moment unsicher ist je Phase konfigurierbar. Einschluss und Im Moment unsicher im Erstscreening führen zum Volltext; Im Moment unsicher im Volltext bleibt ungeklärt und berechtigt nicht zur Kodierung. Optionale zweite, dritte, vierte und weitere Runden prüfen nur verbleibende unsichere Datensätze; beim Beenden gehen diese zum Volltext-Screening.
- **Datenextraktion und Kodierung:** Text, Seitenangaben und PNG/JPEG/WebP-Bilder je Dimension. Der Eigentümer kann Belege verlangen; unvollständige Entwürfe sind speicherbar, zählen aber nicht als abgeschlossen.
- **Rückgängig und Protokoll:** geschütztes Rückgängigmachen in allen drei Phasen; verknüpfte Artikel aus dem Protokoll zur Korrektur aktueller Werte öffnen. Nur die letzte zulässige Speicherung lässt sich direkt rückgängig machen, kein beliebiger historischer Stand.
- **Team:** ein Bereich enthält Mitglieder/Fortschritt, Quellen je Phase, Screening-Optionen und importierte Quellen. Aufgabeninhaber / Screening- und Kodierperson / Entscheidungsperson werden durch Symbole und Mitgliedermenüs gekennzeichnet. Der Eigentümer wählt Alle / Ausgewählte / Pausiert; Mitglieder- und Aufgabenlisten aktualisieren sich automatisch.
- **PRISMA:** unabhängige manuelle Eingabe oder selektiver Kennzahlenimport, aktualisierte Reviews/andere Quellen und Herkunfts-CSV. Unbekannte Werte müssen bestätigt werden; Studien und Berichte werden getrennt gezählt, ein Bericht pro Studie ist eine ausdrückliche Auswahl.
- **Recall-Zertifikat und Stoppregeln:** an Prüfpunkten (50/70/85/95 %) stützt eine zufällige, manuell bewertete Stichprobe aus dem ungescreenten Pool ohne neue relevante Funde die Angabe „Gesamt-Recall ≥ 95 %“ nach der hypergeometrischen Schranke; die Oberfläche weist darauf hin, dass die Konfidenz kein fester 95-%-Wert ist (genaue Tabelle im Bericht), und Ausschlussserien sind nur ein Fortschrittshinweis ohne Sicherheitsgarantie. Methodik und Daten: [Recall-Zertifikat](docs/methodology/recall_certificate.md).
- **Validierung der statistischen Methoden:** Der Statistik-Kern wurde Wert für Wert gegen veröffentlichte Ergebnisse aus dem R-Ökosystem (metafor / meta / metadat) geprüft: 10 klassische Datensätze und 204 Prüfungen, 159 direkte Übereinstimmungen, 11 Abweichungen vollständig auf das Referenzmaterial zurückgeführt (kein Algorithmusfehler im Kern), 31 planmäßig nicht ausgeführt und 3 nur informativ ohne Referenzurteil. Fixtures, Einzelnachweise und Reproduktionsbefehle: [Unterlagen zur statistischen Validierung](docs/benchmark/README.md).

**Aktualisierung:** laden Sie die [neueste Version](https://github.com/RUCbookshelf/mubi-reviewflow/releases/latest) und sichern Sie vorher den gesamten Datenordner. Version 2.0.5 meldet 2.0.5.1 möglicherweise nicht automatisch; laden Sie den Hotfix direkt. Die korrigierte Prüfung unterstützt vierteilige Versionen.

### Einstieg und Datenspeicherung

Laden Sie ein verfügbares Installationspaket für Ihr System unter [Releases](https://github.com/RUCbookshelf/mubi-reviewflow/releases) herunter. Desktop-Pakete enthalten Python und Laufzeitabhängigkeiten. Für die Ausführung aus dem Quellcode unter Ubuntu oder macOS benötigen Sie Python 3.12 und Git; unter Linux bei Bedarf Cairo und `python3-venv`. Die Befehle stehen im Abschnitt [English](#english).

Standardmäßig werden Daten lokal gespeichert: Windows `%LOCALAPPDATA%\ReviewFlow`, macOS `~/Library/Application Support/ReviewFlow` und Linux `~/.local/share/ReviewFlow` oder unter `XDG_DATA_HOME`. PDFs liegen im Datenordner. Nach einer Änderung des Speicherorts muss die Anwendung neu gestartet werden. Erstellen Sie zusätzliche Sicherungskopien. Im Servermodus liegen Aufgabendaten auf dem Server; für externen Zugriff sind dauerhafter Speicher und HTTPS erforderlich. Online-KI-Funktionen senden die betreffenden Anfragen an den konfigurierten Dienst. Für die Teambereitstellung siehe den [Ubuntu-Serverleitfaden](docs/deployment/UBUNTU_SERVER.md#de).

### Pakete, Hilfe und Lizenz

Die Bauanleitungen für Windows, macOS und Linux stehen unter [Pakete erstellen](#building-packages). Nutzen Sie die Hilfe in der Seitenleiste und den [Leitfaden zur Zusammenarbeit](docs/handoff/2026-09-30-cloud-collaboration.md#de). Melden Sie Probleme unter [Issues](https://github.com/RUCbookshelf/mubi-reviewflow/issues) mit Betriebssystem, Version und Reproduktionsschritten; entfernen Sie persönliche Daten aus Protokollen. Beiträge sind als Pull Request willkommen. MIT-Lizenz: [`LICENSE`](LICENSE). Autor: **Kang Tairong** · [bookshelf@ruc.edu.cn](mailto:bookshelf@ruc.edu.cn).

## Српски

ReviewFlow objedinjuje uvoz literature, skrining, kodiranje, analizu i beleženje istraživačkog procesa za sistematske preglede i meta-analize. Može se koristiti lokalno bez interneta ili postaviti na server radi timskog rada, uz odvojeno čuvanje odluka svakog recenzenta.

### Funkcije

- RIS uvoz, otkrivanje i provera duplikata, istorija uvoza i praćenje izvornih datoteka.
- Skrining naslova/apstrakta i punog teksta PDF-a, uz standardne ili prilagođene razloge za isključivanje.
- Mašinsko učenje za pomoć pri određivanju redosleda čitanja; korisnik donosi odluke o uključivanju, neizvesnosti ili isključivanju.
- Kodiranje studija uz dokaze iz punog teksta; veličine efekta, heterogenost, podgrupe, meta-regresija i analize osetljivosti.
- Ručna procena rizika od pristrasnosti, bibliometrija, mape dokaza, saradnja i PRISMA dijagrami toka.
- Beleženje istraživačkog procesa i izvoz u DOCX, PPTX ili LaTeX, u zavisnosti od modula.

Dostupnost metode ne znači da je ona validirana za svaki dizajn istraživanja. Pogledajte [procenu analitičkih mogućnosti](REVIEW_DATA_ANALYSIS_ASSESSMENT.md#sr), proverite rezultate i citirajte izvorne metodološke radove.

### Kontrole toka rada i istraživački dokazi

- **Početna i podešavanja:** šest kartica — Pregled, Zadaci i tim, Skrining, Mašinsko učenje, Ekstrakcija i kodiranje podataka, Izgled i skladištenje. Početni redosled: Uvoz / Mašinsko učenje / Nasumično; nasumični redosled se čuva po korisniku, zadatku i skupu izvora.
- **Izvori i duplikati:** Izvori koriste puno ime uvezene datoteke (npr. `01-Wiley.ris`), bez zaključivanja iz RIS metapodataka. Tačna podudaranja se odvajaju od kandidata po naslovu/sličnosti za ljudsku proveru. Članak iz više izvora pojavljuje se jednom u ukupnom redu.
- **Postojeći rad:** posle sačuvanih odluka ili kodiranja, novi zapisi dodatnog uvoza čekaju vlasničku proveru duplikata i razlika metapodataka pre aktiviranja. Identiteti, odluke i dokazi se čuvaju.
- **Odluke i razlozi:** odvojene biblioteke čestih razloga za oba skrininga. Trenutno nisam siguran se podešava po fazi. Uključiti i Trenutno nisam siguran u početnoj fazi vode ka punom tekstu; neizvesnost u punom tekstu ostaje nerešena i ne omogućava kodiranje. Opcioni drugi, treći, četvrti i naredni krugovi obrađuju samo preostale neizvesne zapise; prekid vodi na puni tekst.
- **Ekstrakcija i kodiranje:** tekst, stranice i PNG/JPEG/WebP slike po dimenziji. Vlasnik može zahtevati dokaze; nepotpun nacrt se čuva, ali ne računa kao završen.
- **Opoziv i trag:** zaštićeni opoziv u tri faze; otvaranje povezanog članka iz traga radi ispravke trenutnih vrednosti. Direktno se opoziva samo poslednje dozvoljeno čuvanje, ne proizvoljan istorijski snimak.
- **Tim:** jedan panel sadrži članove/napredak, izvore po fazama, opcije skrininga i uvezene izvore. Oznake Vlasnik zadatka / Pregledač i koder / Arbitar i meniji članova prikazuju uloge. Vlasnik bira Svi / Izabrani / Pauzirano; članstvo i liste zadataka se automatski osvežavaju.
- **PRISMA:** samostalan ručni unos ili selektivan uvoz pokazatelja, ažurirani pregledi/drugi izvori i CSV porekla. Nepoznate vrednosti zahtevaju potvrdu; studije i izveštaji se broje odvojeno, jedan izveštaj po studiji je izričit izbor.
- **Sertifikat recall-a i pravila zaustavljanja:** na kontrolnim tačkama (50/70/85/95%) slučajni uzorak nepregledanog fonda, ručno ocenjen bez novih relevantnih nalaza, podržava tvrdnju da je ukupni recall ≥ 95% prema hipergeometrijskoj gornjoj granici; interfejs navodi da pouzdanost nije fiksnih 95% (tačna tabela u izveštaju), a nizovi isključenja su samo napomena o napretku, bez bezbednosne garancije. Metodologija i podaci: [sertifikat recall-a](docs/methodology/recall_certificate.md).
- **Validacija statističkih metoda:** statističko jezgro upoređeno je vrednost po vrednost sa objavljenim rezultatima iz R ekosistema (metafor / meta / metadat): 10 klasičnih skupova podataka i 204 provere, 159 direktnih poklapanja, 11 razlika u potpunosti pripisano referentnom materijalu (nema algoritamske greške u jezgru), 31 planski nije izvršeno i 3 su samo informativne bez referentne ocene. Fiksture, pojedinačni nalazi i komande za reprodukciju: [materijali za statističku validaciju](docs/benchmark/README.md).

**Ažuriranje:** preuzmite [najnovije izdanje](https://github.com/RUCbookshelf/mubi-reviewflow/releases/latest) i prvo kopirajte ceo direktorijum podataka. Klijent 2.0.5 možda neće automatski najaviti 2.0.5.1; preuzmite ispravku direktno. Ispravljena provera podržava četiri dela verzije.

### Početak rada i čuvanje podataka

Preuzmite odgovarajući instalacioni paket sa stranice [Releases](https://github.com/RUCbookshelf/mubi-reviewflow/releases). Paketi uključuju Python i zavisnosti. Za pokretanje izvornog koda na Ubuntu ili macOS-u instalirajte Python 3.12 i Git; na Linuxu po potrebi instalirajte Cairo i `python3-venv`, a zatim pratite komande u odeljku [English](#english).

Podaci se podrazumevano čuvaju lokalno: Windows `%LOCALAPPDATA%\ReviewFlow`, macOS `~/Library/Application Support/ReviewFlow`, Linux `~/.local/share/ReviewFlow` ili u okviru `XDG_DATA_HOME`. PDF datoteke su u direktorijumu sa podacima. Posle migracije lokacije ponovo pokrenite aplikaciju i čuvajte zasebne rezervne kopije. U serverskom režimu podaci zadataka ostaju na serveru; za spoljašnji pristup koristite trajno skladište i HTTPS. Mrežne AI funkcije šalju odgovarajuće zahteve podešenom servisu. Za timsku instalaciju pogledajte [Ubuntu vodič za server](docs/deployment/UBUNTU_SERVER.md#sr).

### Paketi, podrška i licenca

Uputstva za Windows, macOS i Linux nalaze se u odeljku [Building packages](#building-packages). Pogledajte pomoć u bočnoj traci i [vodič za saradnju](docs/handoff/2026-09-30-cloud-collaboration.md#sr). Problem prijavite preko [Issues](https://github.com/RUCbookshelf/mubi-reviewflow/issues) uz sistem, verziju i korake za reprodukciju; uklonite lične podatke iz evidencije. Doprinosi su dobrodošli kroz Pull Request. MIT licenca: [`LICENSE`](LICENSE). Autor: **Kang Tairong** · [bookshelf@ruc.edu.cn](mailto:bookshelf@ruc.edu.cn).

## 한국어

ReviewFlow는 체계적 문헌고찰과 메타분석을 위한 문헌 가져오기, 선별, 코딩, 분석 및 연구 과정 기록을 한곳에 제공합니다. 개인은 로컬에서 오프라인으로 사용할 수 있고, 팀은 서버에 배포해 진행 상황을 공유하면서 검토자별 판단을 분리해 보관할 수 있습니다.

### 주요 기능

- RIS 가져오기, 중복 탐지 및 검토, 가져오기 기록과 원본 파일 추적.
- 제목/초록 선별 및 PDF 전문 선별, 기본 또는 사용자 지정 제외 사유.
- 머신러닝 읽기 순서 지원. 포함·보류·제외 결정은 사용자가 내립니다.
- 전문 근거를 포함한 연구 코딩, 효과크기, 이질성, 하위그룹, 메타회귀 및 민감도 분석.
- 비뚤림 위험 수동 평가, 서지계량, 근거 지도, 팀 협업 및 PRISMA 흐름도.
- 연구 과정 기록과 모듈별 DOCX, PPTX, LaTeX 내보내기.

기능이 구현되어 있다고 해서 모든 연구 설계에서 검증되었다는 뜻은 아닙니다. [분석 기능 평가](REVIEW_DATA_ANALYSIS_ASSESSMENT.md#ko)를 확인하고 결과를 검토하며 방법론 원문을 인용하세요.

### 워크플로 제어와 연구 근거

- **홈 및 설정:** 개요, 작업 및 팀, 선별, 머신러닝, 데이터 추출 및 코딩, 화면 및 저장소의 6개 탭으로 구성됩니다. 초기 선별 순서는 가져오기 / 머신러닝 / 무작위이며, 무작위 순서는 사용자·작업·출처 범위별로 유지됩니다.
- **출처와 중복:** 출처 이름은 가져온 파일명 전체(예: `01-Wiley.ris`)를 사용하며 RIS 데이터베이스 메타데이터에서 추론하지 않습니다. 정확한 일치와 사람이 검토할 제목·유사 후보를 구분하며, 여러 출처의 문헌도 전체 대기열에는 한 번만 나타납니다.
- **기존 작업 보호:** 판단이나 코딩을 저장한 뒤의 추가 가져오기는 신규 기록을 임시 보관합니다. 소유자가 중복·메타데이터 차이를 검토한 후 활성화하며, 식별자·판단·근거는 유지됩니다.
- **판단과 사유:** 초기·전문 선별의 재사용 제외 사유를 각각 저장합니다. 아직 확신 없음는 단계별로 설정합니다. 초기 포함·아직 확신 없음는 전문 선별로 진행하며, 전문의 아직 확신 없음는 미해결 상태로 코딩 대상이 되지 않습니다. 선택적으로 2·3·4차 이상의 초기 선별을 진행해 불확실한 문헌만 다시 검토하며, 중단하면 전문 선별로 진행합니다.
- **데이터 추출 및 코딩:** 차원별로 텍스트, 페이지, PNG/JPEG/WebP 이미지를 첨부합니다. 소유자는 근거를 필수로 설정할 수 있고, 불완전한 내용은 초안으로 저장하되 완료로 계산하지 않습니다.
- **실행 취소 및 기록:** 세 단계에 보호된 실행 취소를 제공합니다. 기록에서 연결 문헌을 열어 현재 값을 수정할 수 있지만 직접 취소는 조건을 충족하는 최근 저장만 가능합니다.
- **팀:** 구성원·진행률, 단계별 출처, 선별 옵션, 가져온 출처를 한 패널에 모읍니다. 작업 소유자 / 선별 및 코딩 담당자 / 판정자 표시와 구성원 메뉴로 역할을 구분합니다. 소유자는 전체 / 선택 / 일시 중지를 설정하며 구성원과 작업 목록은 자동 갱신됩니다.
- **PRISMA:** 독립 수동 입력과 선택적 작업 지표 가져오기, 갱신 고찰·기타 출처 분기, 지표 출처 CSV를 지원합니다. 미상 값은 확인해야 합니다. 연구 수와 보고서 수는 별개이며 보고서 1개당 연구 1개는 명시적으로 선택합니다.
- **리콜 증명서와 정지 규칙:** 검사 지점(50/70/85/95%) 도달 시 미선별 풀에서 무작위 표본을 수동 판정하고 새 관련 문헌이 없으면, 초기하 상계에 따라 "전체 리콜 ≥95%" 정지 제안을 제공합니다. 화면은 신뢰도가 고정 95%가 아님을 밝히며(정확한 수치표는 보고서 참조), 연속 제외는 진행 알림일 뿐 안전 보장이 아닙니다. 방법론과 데이터: [리콜 증명서](docs/methodology/recall_certificate.md).
- **통계 방법 검증:** 통계 커널을 R 생태계(metafor / meta / metadat)의 공개 결과와 값 단위로 대조했습니다. 고전 데이터셋 10개·검사 204항목 가운데 159항목이 직접 일치했고, 11항목의 차이는 모두 참조 자료 쪽으로 귀속되었으며(커널의 알고리즘 오류 없음) 나머지 31항목은 설계상 실행하지 않았고 3항목은 참조 판정 없이 기록만 했습니다. 픽스처, 항목별 명세와 재현 명령: [통계 검증 자료](docs/benchmark/README.md).

**업데이트:** 전체 데이터 폴더를 백업한 뒤 [최신 릴리스](https://github.com/RUCbookshelf/mubi-reviewflow/releases/latest)를 받으세요. 2.0.5는 2.0.5.1을 자동 알리지 않을 수 있으므로 직접 내려받으세요. 수정된 검사기는 네 부분 버전을 지원합니다.

### 시작하기와 데이터 저장

[Releases](https://github.com/RUCbookshelf/mubi-reviewflow/releases)에서 운영체제에 맞는 설치 파일을 받으세요. 데스크톱 설치 파일에는 Python과 실행 종속성이 포함됩니다. Ubuntu 또는 macOS에서 소스 코드를 실행하려면 Python 3.12와 Git을 준비하세요. Linux에서는 필요에 따라 Cairo와 `python3-venv`를 설치하고 [English](#english) 안내의 명령을 실행하세요.

데이터는 기본적으로 로컬에 저장됩니다. Windows는 `%LOCALAPPDATA%\ReviewFlow`, macOS는 `~/Library/Application Support/ReviewFlow`, Linux는 `~/.local/share/ReviewFlow` 또는 `XDG_DATA_HOME`을 사용합니다. PDF는 데이터 폴더에 저장됩니다. 저장 위치를 옮긴 뒤에는 앱을 재시작하고 별도 백업을 보관하세요. 서버 모드의 작업 데이터는 서버에 저장됩니다. 외부 접속에는 영구 저장소와 HTTPS를 사용하세요. 온라인 AI 기능은 설정된 서비스로 관련 요청을 전송합니다. 팀 서버 배포는 [Ubuntu 서버 배포 안내](docs/deployment/UBUNTU_SERVER.md#ko)를 참고하세요.

### 빌드, 도움말 및 라이선스

Windows, macOS, Linux 빌드 방법은 [Building packages](#building-packages)를 참고하세요. 사이드바 도움말과 [협업 안내](docs/handoff/2026-09-30-cloud-collaboration.md#ko)도 확인할 수 있습니다. 문제를 보고할 때는 [Issues](https://github.com/RUCbookshelf/mubi-reviewflow/issues)에 운영체제, 버전, 재현 단계를 적고 로그에서 개인정보를 삭제하세요. Pull Request를 통한 기여를 환영합니다. MIT 라이선스: [`LICENSE`](LICENSE). 작성자: **Kang Tairong** · [bookshelf@ruc.edu.cn](mailto:bookshelf@ruc.edu.cn).

## Русский

ReviewFlow — рабочая среда для систематических обзоров и метаанализа: импорт литературы, отбор, кодирование, анализ и регистрация исследовательского процесса. Можно работать локально без интернета или развернуть приложение на сервере для команды. Участники видят общую литературу и прогресс, а решения каждого рецензента сохраняются отдельно.

Приложение использует FastAPI, интерфейс в браузере и вычислительные модули Python. Установочные пакеты содержат Python и зависимости; пользователям не нужно устанавливать Python или WSL. Актуальные версии и установочные пакеты доступны в [Releases](https://github.com/RUCbookshelf/mubi-reviewflow/releases/latest).

### Возможности

- Импорт RIS, обработка дубликатов, история импорта и сохранение исходных данных.
- Отбор по заголовку/аннотации и полному тексту PDF; стандартные и собственные причины исключения.
- Машинное обучение для определения порядка чтения; решения принимает пользователь.
- Кодирование характеристик исследований с опорой на полный текст.
- Размеры эффекта, модели фиксированного и случайных эффектов, гетерогенность, подгруппы, метарегрессия, анализ чувствительности и эффектов малых исследований.
- Модули диагностической точности, сетевого метаанализа, зависимости «доза–ответ», IPD, байесовских и многоуровневых моделей.
- Ручная оценка риска систематической ошибки с помощью RoB 2, ROBINS-I, QUADAS-2 и других инструментов.
- Библиометрический анализ и изучение карт доказательств.
- Журнал исследовательского процесса: включён по умолчанию, может быть отключён; записи отбора и кодирования, предварительный просмотр и многоязычный экспорт.
- Командный прогресс, экспорт автономных решений, объединение и разрешение разногласий.
- Диаграммы PRISMA и экспорт DOCX, PPTX, LaTeX в соответствующих модулях.

Наличие метода в программе не означает его полную проверку для всех дизайнов исследований. Условия применения и границы проверки описаны в [оценке аналитических возможностей](REVIEW_DATA_ANALYSIS_ASSESSMENT.md#ru). Проверяйте результаты и цитируйте первоисточники методов при публикации.

### Управление процессом и подтверждающие материалы

- **Главная и настройки:** шесть вкладок — Обзор, Задачи и команда, Отбор, Машинное обучение, Извлечение и кодирование данных, Оформление и хранение. Порядок первичного отбора: Импорт / Машинное обучение / Случайный; случайный порядок сохраняется для пользователя, задачи и набора источников.
- **Источники и дубликаты:** Название источника — полное имя импортированного файла (например, `01-Wiley.ris`), без вывода из метаданных RIS. Точные совпадения отделены от кандидатов по названию/сходству для ручной проверки. Запись из нескольких источников появляется один раз в общей очереди.
- **Сохранность работы:** после сохранения решений или кодирования новые записи дополнительных импортов ожидают проверки владельцем дубликатов и различий метаданных перед активацией. Идентификаторы, решения и материалы сохраняются.
- **Решения и причины:** отдельные библиотеки повторно используемых причин исключения для двух этапов. Пока не уверен включается отдельно для каждого этапа. Включить и Пока не уверен на первом этапе ведут к полному тексту; неопределённость при полном тексте остаётся нерешённой и не допускает запись к кодированию. Дополнительные второй, третий, четвёртый и последующие раунды пересматривают только неопределённые записи; при остановке они переходят к полному тексту.
- **Извлечение и кодирование:** текст, страницы и изображения PNG/JPEG/WebP для каждого поля. Владелец может требовать подтверждение отдельных полей; неполный черновик сохраняется, но не считается завершённым.
- **Отмена и журнал:** защищённая отмена в трёх этапах; открытие связанной записи из журнала для исправления текущих значений. Напрямую отменяется только последнее допустимое сохранение, а не произвольный старый снимок.
- **Команда:** общая панель участников/прогресса, источников по этапам, вариантов решений и импортированных источников. Значки Владелец задачи / Специалист по отбору и кодированию / Арбитр и меню участников показывают роли. Владелец выбирает Все / Выбранные / Приостановлено; состав и списки задач обновляются автоматически.
- **PRISMA:** независимый ручной ввод и выборочный импорт показателей задачи, обновлённые обзоры/другие источники и CSV происхождения показателей. Неизвестные значения требуют подтверждения; исследования и отчёты считаются отдельно, «один отчёт на исследование» — явный выбор.
- **Сертификат полноты и правила остановки:** в контрольных точках (50/70/85/95 %) случайная выборка из неотобранного пула, вручную оценённая без новых релевантных находок, подтверждает заявление «общая полнота ≥ 95 %» по гипергеометрической верхней границе; интерфейс указывает, что уверенность не является фиксированными 95 % (точная таблица — в отчёте), а серии исключений — лишь подсказка о прогрессе без гарантии безопасности. Методология и данные: [сертификат полноты](docs/methodology/recall_certificate.md).
- **Проверка статистических методов:** статистическое ядро сопоставлено значение за значением с опубликованными результатами экосистемы R (metafor / meta / metadat): 10 классических наборов данных и 204 проверки, 159 прямых совпадений, 11 расхождений полностью отнесены к самому эталонному материалу (алгоритмических ошибок в ядре нет), 31 проверка не выполнялась по замыслу, 3 зафиксированы только как информационные без эталонного вердикта. Фикстуры, построчные результаты и команды воспроизведения: [материалы статистической проверки](docs/benchmark/README.md).

**Обновление:** скачайте [последний выпуск](https://github.com/RUCbookshelf/mubi-reviewflow/releases/latest), предварительно скопировав весь каталог данных. Клиент 2.0.5 может не сообщить о 2.0.5.1 автоматически; скачайте исправление напрямую. Исправленная проверка поддерживает четыре компонента версии.

### Начало работы

Доступные пакеты смотрите в [Releases](https://github.com/RUCbookshelf/mubi-reviewflow/releases). Если подходящего пакета нет, соберите его по инструкции ниже. В Windows при запуске проверяются зависимости; перед восстановлением программа запрашивает согласие и по возможности использует локальные файлы. VBScript не требуется.

Для запуска из исходников в Ubuntu или macOS нужны Python 3.12 и Git. Для SVG в Linux нужна библиотека Cairo; в Ubuntu при необходимости установите `python3-venv` и `libcairo2`.

```bash
git clone --branch v2.2.0 https://github.com/RUCbookshelf/mubi-reviewflow.git
cd mubi-reviewflow
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r build/requirements-app.txt
python build/launcher.py
```

Запускатель обслуживает интерфейс и API и открывает браузер. Порт по умолчанию — `8613`; если он занят, выбирается другой свободный порт. Используйте открытый программой адрес.

### Хранение данных и совместная работа

При запуске из исходников данные находятся в `data/` внутри репозитория. Для установленного приложения:

- Windows: `%LOCALAPPDATA%\ReviewFlow`
- macOS: `~/Library/Application Support/ReviewFlow`
- Linux: `~/.local/share/ReviewFlow` или каталог `ReviewFlow` в `XDG_DATA_HOME`.

PDF хранятся в `tasks/<task-id>/pdfs` внутри каталога данных. Перенос доступен в Главная и настройки → Оформление и хранение → Расположение данных. **Изменение применяется после перезапуска приложения.** Исходные данные сохраняются до проверки нового каталога и запуска очистки. Удаление приложения сохраняет исследовательские данные; создавайте отдельные резервные копии.

При локальной работе данные остаются на компьютере. Онлайн-функции ИИ/API отправляют соответствующие запросы настроенному сервису. В серверном режиме данные задач постоянно хранятся на сервере. Участники задачи видят прогресс друг друга, но не могут изменять личные решения другого участника.

Для развёртывания команды следуйте [руководству по серверной установке Ubuntu](docs/deployment/UBUNTU_SERVER.md#ru). Для совместной работы требуется `REVIEWFLOW_MODE=server`; не запускайте командный сервис через настольный загрузчик. Аккаунты, задачи, исходные импорты, PDF и решения хранятся в каталоге данных сервера — резервируйте его целиком. Правила сотрудничества и офлайн-объединения описаны в [руководстве](docs/handoff/2026-09-30-cloud-collaboration.md#ru) и в справке боковой панели.

### Сборка установочных пакетов

Сборка выполняется на целевой ОС и требует интернета.

| Платформа | Действие | Результат |
| --- | --- | --- |
| Windows 10/11 x64 | Установить Inno Setup 6/7 или NSIS 3 и Node.js (нужен для запуска JavaScript-статических валидаторов); запустить `build\build_windows.bat` | `build/Output/ReviewFlow-Setup-x64.exe` |
| macOS | Установить Node.js, затем `bash build/build_macos.sh` | `build/dist/ReviewFlow.dmg` |
| Linux x86_64 | Установить Node.js, затем `bash build/build_linux.sh` | `build/dist/ReviewFlow-x86_64.AppImage` |

Пакеты macOS для Intel и Apple Silicon собираются отдельно на соответствующей архитектуре. Проверяйте дату и версию выпуска: наличие скрипта сборки не означает наличие актуального опубликованного пакета. Подробнее: [сборка для Windows](build/WINDOWS_TRANSFER.md#ru).

### Помощь и участие в разработке

`8613` — номер порта, а не код ошибки. На странице входа есть диагностика подключения и восстановление. Если страница в Windows не открывается, запустите **检查与修复 ReviewFlow** из меню «Пуск» или `repair_reviewflow.bat` из каталога установки. Журнал: `%LOCALAPPDATA%\ReviewFlow\startup_diagnostic.log`. Если встроенный Python удалён, переустановите приложение.

Сообщайте о проблемах в [Issues](https://github.com/RUCbookshelf/mubi-reviewflow/issues): ОС, версия, шаги воспроизведения и журнал без личных данных. Приветствуются Pull Request. Для изменений статистических методов приложите источники, условия применения и воспроизводимые эталонные результаты. Не публикуйте пароли, базы исследований или полные тексты без разрешения.

```bash
python -m pip install -r build/requirements-app.txt
python -m pip install pytest httpx
python -m pytest build/tests -q
```

Основные каталоги: `custom_frontend/` — интерфейс, `custom_backend/` — API, `coscreen/` — исследовательская логика, `build/` — запуск и сборка, `build/tests/` — тесты, `docs/` — документация.

### Лицензия и контакты

Проект распространяется по лицензии MIT; см. корневой файл [`LICENSE`](LICENSE). Сторонние компоненты распространяются по собственным лицензиям. См. [уведомления](THIRD_PARTY_NOTICES.md) и [подготовку выпуска](OPEN_SOURCE_RELEASE.md#ru).

Автор: **Kang Tairong** · [bookshelf@ruc.edu.cn](mailto:bookshelf@ruc.edu.cn)

---

## Français

ReviewFlow est un espace de travail pour les revues systématiques et les méta-analyses : importation des références, sélection, codage, analyse et suivi du processus de recherche. Il peut être utilisé localement hors ligne ou déployé sur un serveur pour une équipe. Les membres partagent les références et consultent leur progression, tout en conservant leurs décisions individuelles.

L'application repose sur FastAPI, une interface dans le navigateur et des modules de calcul Python. Les paquets de bureau incluent Python et les dépendances nécessaires ; les utilisateurs n'ont pas besoin d'installer Python ou WSL. Les versions et paquets actuels sont disponibles dans [Releases](https://github.com/RUCbookshelf/mubi-reviewflow/releases/latest).

### Fonctionnalités

- Importation RIS, traitement des doublons, historique des imports et données originales.
- Sélection sur titre/résumé et texte intégral PDF, avec motifs d'exclusion prédéfinis ou personnalisés.
- Apprentissage automatique pour organiser la lecture ; les décisions restent celles de l'utilisateur.
- Codage des caractéristiques des études et enregistrement des éléments du texte intégral qui les justifient.
- Tailles d'effet, modèles à effets fixes et aléatoires, hétérogénéité, sous-groupes, méta-régression, analyses de sensibilité et effets liés aux petites études.
- Modules de précision diagnostique, méta-analyse en réseau, dose–réponse, IPD, modèles bayésiens et multiniveaux.
- Évaluation manuelle du risque de biais avec RoB 2, ROBINS-I, QUADAS-2 et d'autres outils.
- Analyse bibliométrique et exploration de cartes des données probantes.
- Traçabilité : activée par défaut et désactivable ; activités de sélection et de codage, aperçu et exports multilingues.
- Progression de l'équipe, export des décisions hors ligne, fusion et arbitrage.
- Diagrammes PRISMA et documents DOCX, PPTX ou LaTeX selon le module.

La présence d'une méthode ne signifie pas qu'elle a été entièrement validée pour tous les plans d'étude. Consultez l'[évaluation des analyses](REVIEW_DATA_ANALYSIS_ASSESSMENT.md#fr) pour les hypothèses et limites de validation. Vérifiez les résultats et citez les sources des méthodes lors de la publication.

### Contrôles du flux de travail et éléments justificatifs

- **Accueil et paramètres :** six onglets regroupent Vue d’ensemble, Tâches et équipe, Sélection, Apprentissage automatique, Extraction et codage des données, Apparence et stockage. L’ordre initial propose Importation / Apprentissage automatique / Aléatoire ; l’ordre aléatoire est conservé par utilisateur, tâche et périmètre de sources.
- **Sources et doublons :** Le nom de source est le nom complet du fichier importé (par exemple `01-Wiley.ris`), sans déduction à partir des métadonnées RIS. Les correspondances exactes sont distinguées des candidats par titre/similarité à vérifier manuellement ; une référence multisource apparaît une seule fois dans la file globale.
- **Travail existant :** après un enregistrement de décisions ou de codage, les nouveaux imports restent en attente. Le propriétaire vérifie doublons et différences de métadonnées avant activation ; identités, décisions et justificatifs sont conservés.
- **Décisions et motifs :** conserver des motifs d’exclusion réutilisables séparés pour les deux étapes. L’option Incertain pour l’instant est configurable par étape. Inclure et Incertain pour l’instant au premier tri conduisent au texte intégral ; Incertain pour l’instant au texte intégral reste non résolu et ne donne pas accès au codage. Les cycles facultatifs 2, 3, 4 et suivants réévaluent seulement les notices encore incertaines ; arrêter les cycles les dirige vers le texte intégral.
- **Extraction et codage :** notes, pages et images PNG/JPEG/WebP par dimension ; le propriétaire peut exiger des justificatifs. Un brouillon incomplet peut être enregistré sans être compté comme terminé.
- **Annulation et traçabilité :** annulation protégée dans les trois étapes ; ouvrir une référence liée au journal pour corriger sa valeur actuelle. Seul le dernier enregistrement admissible peut être annulé directement, sans restauration arbitraire d’anciens instantanés.
- **Équipe :** un panneau réunit membres/progression, sources autorisées par étape, options de sélection et sources importées. Les badges Responsable de la tâche / Responsable du dépistage et du codage / Arbitre et menus des membres précisent les rôles. Le propriétaire choisit Toutes / Sélectionnées / En pause ; listes et adhésions sont actualisées automatiquement.
- **PRISMA :** saisie manuelle indépendante ou import sélectif des indicateurs d’une tâche, branches de revue actualisée/autres sources et CSV de provenance. Les valeurs inconnues doivent être confirmées ; études et rapports sont distincts, avec un raccourci explicite « un rapport par étude ».
- **Certificat de rappel et règles d'arrêt :** aux points de contrôle (50/70/85/95 %), un échantillon aléatoire du pool non trié, évalué manuellement sans nouvelle référence pertinente, étaye la déclaration « rappel global ≥ 95 % » selon la borne supérieure hypergéométrique ; l'interface précise que la confiance n'est pas un 95 % fixe (table exacte dans le rapport) et les séries d'exclusions ne sont qu'un indicateur d'avancement, sans garantie de sécurité. Méthodologie et données : [certificat de rappel](docs/methodology/recall_certificate.md).
- **Validation des méthodes statistiques :** le noyau statistique a été confronté valeur par valeur aux résultats publiés de l'écosystème R (metafor / meta / metadat) : 10 jeux de données classiques et 204 vérifications, 159 concordances directes, 11 écarts tous attribués au matériel de référence (aucune erreur algorithmique du noyau), 31 non exécutées par conception et 3 seulement informatives sans verdict de référence. Fixtures, détail par vérification et commandes de reproduction : [dossier de validation statistique](docs/benchmark/README.md).

**Mise à niveau :** utilisez la [dernière version](https://github.com/RUCbookshelf/mubi-reviewflow/releases/latest) et sauvegardez tout le dossier de données. Le client 2.0.5 peut ne pas signaler automatiquement 2.0.5.1 ; téléchargez ce correctif directement. La vérification corrigée prend en charge quatre composantes.

### Prise en main

Consultez les paquets disponibles dans [Releases](https://github.com/RUCbookshelf/mubi-reviewflow/releases). En l'absence de paquet adapté, utilisez les instructions de compilation ci-dessous. Sous Windows, les dépendances sont vérifiées au démarrage ; une réparation nécessite votre accord et utilise de préférence les fichiers fournis hors ligne. VBScript n'est pas nécessaire.

Pour utiliser les sources sous Ubuntu ou macOS, installez Python 3.12 et Git. Le rendu SVG sous Linux nécessite Cairo ; sous Ubuntu, installez `python3-venv` et `libcairo2` si nécessaire.

```bash
git clone --branch v2.2.0 https://github.com/RUCbookshelf/mubi-reviewflow.git
cd mubi-reviewflow
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r build/requirements-app.txt
python build/launcher.py
```

Le lanceur sert l'interface et l'API et ouvre le navigateur. Le port local par défaut est `8613` ; un autre port libre est choisi si nécessaire. Utilisez l'adresse ouverte par le lanceur.

### Stockage et collaboration

Depuis les sources, les données sont dans `data/` à la racine du dépôt. Pour l'application installée :

- Windows : `%LOCALAPPDATA%\ReviewFlow`
- macOS : `~/Library/Application Support/ReviewFlow`
- Linux : `~/.local/share/ReviewFlow`, ou `ReviewFlow` dans `XDG_DATA_HOME`.

Les PDF sont stockés dans `tasks/<task-id>/pdfs` sous le dossier de données. Dans Accueil et paramètres → Apparence et stockage → Emplacement des données, vous pouvez migrer ce dossier. **Redémarrez l'application pour appliquer le changement.** Les données originales restent disponibles jusqu'à la vérification du nouveau dossier et l'utilisation de l'option de nettoyage. La désinstallation conserve les données de recherche ; prévoyez des sauvegardes séparées.

En mode local, les données restent sur l'ordinateur. Les fonctions IA/API en ligne envoient les requêtes correspondantes au service configuré. En mode serveur, les données des tâches sont conservées sur le serveur. Les membres voient leur progression respective sans pouvoir modifier les décisions personnelles d'un autre membre.

Pour déployer l’équipe, suivez le [guide de déploiement serveur Ubuntu](docs/deployment/UBUNTU_SERVER.md#fr). La collaboration exige `REVIEWFLOW_MODE=server` ; n’utilisez pas le lanceur de bureau pour le service d’équipe. Les comptes, tâches, imports originaux, PDF et décisions sont conservés dans le répertoire serveur, à sauvegarder intégralement. Consultez aussi l’aide latérale et le [guide de collaboration](docs/handoff/2026-09-30-cloud-collaboration.md#fr) pour le travail hors ligne et la fusion.

### Création des paquets

Compilez sur le système cible avec une connexion Internet.

| Plateforme | Commande / préparation | Résultat |
| --- | --- | --- |
| Windows 10/11 x64 | Installer Inno Setup 6/7 ou NSIS 3 et Node.js (requis pour les validateurs statiques JavaScript) ; lancer `build\build_windows.bat` | `build/Output/ReviewFlow-Setup-x64.exe` |
| macOS | Installer Node.js, puis `bash build/build_macos.sh` | `build/dist/ReviewFlow.dmg` |
| Linux x86_64 | Installer Node.js, puis `bash build/build_linux.sh` | `build/dist/ReviewFlow-x86_64.AppImage` |

Les paquets macOS Intel et Apple Silicon doivent être créés séparément sur l'architecture correspondante. Vérifiez la date et la version : un script de compilation ne garantit pas l'existence d'un paquet publié à jour. Voir le [guide Windows](build/WINDOWS_TRANSFER.md#fr).

### Dépannage et contributions

`8613` est un port, pas un code d'erreur. Utilisez le diagnostic et la réparation sur la page de connexion. Si la page Windows ne s'ouvre pas, lancez **检查与修复 ReviewFlow** depuis le menu Démarrer ou `repair_reviewflow.bat` depuis le dossier d'installation. Journal : `%LOCALAPPDATA%\ReviewFlow\startup_diagnostic.log`. Réinstallez l'application si Python intégré a été supprimé.

Signalez les problèmes dans [Issues](https://github.com/RUCbookshelf/mubi-reviewflow/issues), avec le système, la version, les étapes de reproduction et des journaux sans données personnelles. Les Pull Request sont bienvenues. Toute modification statistique doit préciser les sources, les conditions d'application et des résultats de référence reproductibles. N'ajoutez pas d'identifiants, de bases de recherche ou de textes intégraux non autorisés.

```bash
python -m pip install -r build/requirements-app.txt
python -m pip install pytest httpx
python -m pytest build/tests -q
```

Organisation : `custom_frontend/` pour l'interface, `custom_backend/` pour l'API, `coscreen/` pour les traitements scientifiques, `build/` pour le lancement et les paquets, `build/tests/` et `docs/`.

### Licence et contact

Ce projet est distribué sous licence MIT ; voir le fichier [`LICENSE`](LICENSE) à la racine. Les composants tiers conservent leurs licences respectives. Voir les [mentions tierces](THIRD_PARTY_NOTICES.md) et la [préparation de publication](OPEN_SOURCE_RELEASE.md#fr).

Auteur : **Kang Tairong** · [bookshelf@ruc.edu.cn](mailto:bookshelf@ruc.edu.cn)
