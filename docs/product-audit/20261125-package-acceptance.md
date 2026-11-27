# 2026-11-25 成品验收与旧包身份差异

## Windows 和 Linux 成品

两个本地成品来自 `67928218a845b13a3ca3c6435317290d1f704891`。Windows 使用原生构建脚本和 Inno Setup 6.7.3，复用同一版本的 Windows 依赖轮子及配套源码归档。编译器从经过 SHA-256 校验的安装档解包到 D 盘。Linux 在 WSL Ubuntu 使用同一依赖缓存和已校验的 AppImage 构建工具。构建日志记录了打包工具从 AppImage `continuous` 渠道下载运行时的行为。Windows 工具源见 [编译器资产与摘要](https://github.com/jrsoftware/issrc/releases/expanded_assets/is-6_7_3) 和 [解包工具资产与摘要](https://github.com/jrathlev/InnoUnpacker-Windows-GUI/releases/expanded_assets/oi_2_2_11)。

| 平台 | 文件字节数 | SHA-256 |
|---|---:|---|
| Windows x64 安装包 | 218,670,918 | `7b2ec0554fd0b134257fb837249ad5f696de06b48e5c93cad33cf513c197db47` |
| Linux x64 AppImage | 177,912,312 | `a5cb4bf35a731c0a9740a9deb976e3493e070278fe77e81389edafdfe7de0f17` |

Windows 通过成品构建内依赖检查、前端静态门禁、SVG 栅格化、活动轨迹图以及应用启动探测。安装包解包后比对 493 个文件，全部匹配。复用打包内的 wheelhouse 在空目录完成了离线依赖修复。修复探针替换了确认窗口和最后启动动作。

Linux 在没有系统 Cairo 的断网 Ubuntu 24.04 容器中通过内置 PNG 栅格化探测。两个平台用自身成品启动隔离应用，验证实际事件流换票、RIS 重复导入后题录数、筛选决定、机器学习排序、PDF 字节、统计效应量存储和 DOCX、PPTX、PNG 导出。Linux 工作流运行在断网容器中。

Windows 文件为 `D:/rf-audit-windows-6792821/build/Output/ReviewFlow-Setup-x64.exe`。Linux 文件为 `D:/rf-audit-resume-20261125/ReviewFlow-x86_64.AppImage`。原始证据另存于 `out/product-audit/resumed-20261125/`。Windows 的交互安装、注册与卸载及 macOS arm64 原生成品仍待验证。

## 2.1.5 旧包在目标部署的身份差异

使用同一份合成旧包 `deb3041cec3cd6b34ab2421bfbc5716a07ed36eea0439fe7eec081bf1e16aa40`，其中一个筛选员库包含一条题录、两阶段纳入决定、一个编码值、一份 PDF 和暂停的个人轨迹。所有数据在实际安装包运行时的隔离目录内恢复。

| 导入场景 | API 表现 | 落盘证据 |
|---|---|---|
| 原用户名，目标账号 ID 恰为原 `1` | 题录、两阶段决定、编码、PDF 可读。轨迹仍为 `paused`。 | 原暂停行以目标任务号保存，`actor_id=1`。 |
| 原用户名，目标账号 ID 为 `2` | Windows、Linux 上题录、决定、编码和 PDF 可读。打开轨迹后状态为 `recording`。 | `actor_id=1` 的暂停行仍在。访问设置时为 `actor_id=2` 产生默认录制行。 |
| 换另一用户名导入 | 创建新任务成功。当前工作区的题录查询为 0，指定归档筛选员读取返回 403。 | 归档筛选员库仍在，`SYN1` 题录保留。 |

`custom_backend/task_package_api.py` 中 `_apply_import` 改写导入后的任务编号，保留个人库和历史轨迹的作者 ID。`custom_backend/research_trace_api.py` 从当前认证用户取 ID，`coscreen/research_trace.py` 按任务号和账号 ID 定位轨迹设置。旧部署的成员授权不会随包授予新账号。用户名和数字 ID 各自在不同部署中可能重用，不能据此直接批量改写历史作者。

身份迁移需要明确区分个人备份与团队交接，并为来源身份与目标身份提供明确映射。确定规则后，验证同名同 ID、同名不同 ID、不同名同 ID、多成员归档、目标身份已有本地数据、重复导入及迁移失败回滚。分别比对持久化数据、工作区可见性、录制状态、作者归属和权限。原始结果见 `windows-archive-original-id.log`、`windows-archive-remapped-id.log` 和 `linux-archive-account-mapping.log`。

## 编码字段生命周期修复

同账号的 HTTP 打包往返复验发现 `trace_field_lifecycles` 仍指向源任务。恢复后第一次解析同一活动字段时生成新 UUID。`2f87515` 将生命周期表列入现有任务编号迁移事务，验证了活动 UUID 复用和已停用行保留。相关的旧包、团队重绑、成员库准备、轨迹兼容和静态 SQL 回归为 148 项通过及 22 个子用例通过。日志为 `archive-field-lifecycle-before.log` 和 `archive-field-lifecycle-after.log`。跨部署账号映射仍按上节记录。

## 修复后成品复验

从 `2f8751523a08ae69e4ede4cae9b6b0a373235dc8` 重新构建了两份安装文件。

| 平台 | 文件字节数 | SHA-256 |
|---|---:|---|
| Windows x64 安装包 | 218,667,242 | `0c0fecaedcf058b3a0604f0920a0eacbc4514047e1d01d47c8fc45e20b5c8fae` |
| Linux x64 AppImage | 177,912,312 | `6326e901c437f470f178189bc9a351de8ef91668a616a96ff1bb1a614eba770f` |

从实际 Windows 安装包解出 15,734 个应用文件，合计 594,732,875 字节。发布清单覆盖的 493 个文件与构建目录逐一匹配。Linux 构建的 AppDir 有 6,561 个常规文件，按文件字节合计 448,694,752 字节。两款成品均启动隔离应用并通过通知换票、RIS 导入与重复导入、筛选保存、机器学习排序、PDF 读取、效应量保存及 DOCX、PPTX 和轨迹 PNG 导出。Linux 工作流运行于断网容器。编码字段探针先向隔离任务写入已知 UUID，再用公开 HTTP 入口导出和恢复，经 SQLite 核实字段 UUID 与作者均一致，任务编号已改为目标任务。正式版 2.1.5 的合成旧包在同账号上的题录、决定、编码、PDF 和暂停状态也在此快照通过。

Windows 另以包内运行时和 wheelhouse 在隔离用户目录完成离线修复，依赖覆盖层已创建。探针代替了确认对话和修复后的启动动作。结果见 `windows-repair.log`。

安装文件在 `D:/rf-audit-windows-2f87515/build/Output/ReviewFlow-Setup-x64.exe` 和 `D:/rf-audit-resume-20261125/2f87515/ReviewFlow-x86_64.AppImage`。构建、解包、工作流与 SHA-256 证据在 `out/product-audit/resumed-20261125/2f87515/`。Windows 干净主机图形安装与卸载及 macOS arm64 原生验收仍待验证。

## 列表与筛选训练修复后的成品

重新构建 `b0db4ceceb4f50a7b14b184cff1813bab0fa5668`，使用同一套 Windows 离线依赖与 Linux 构建依赖缓存。两个实际成品通过主要工作流及同账号旧包恢复，保留编码字段身份与暂停状态。Windows 解包后核对清单覆盖的 493 个文件，用包内运行时及 wheelhouse 完成离线修复探针。Linux 成品在断网容器通过栅格化和工作流测试。

| 平台 | 下载字节 | 展开文件字节 | SHA-256 |
|---|---:|---:|---|
| Windows x64 安装包 | 218,664,429 | 594,741,900 | `964d0a3360ca7cebae4ff0278cd8fb614425c19a496d7564b543e32953e7eb71` |
| Linux x64 AppImage | 177,908,216 | 448,695,519 | `c8dbec73c6b122bb7c88304f9cee66382a5c7ea0494abc8ef95802c4adc9e47a` |

展开字节在 Windows 以安装包解出的 15,734 个应用文件计，在 Linux 以构建 AppDir 的 6,561 个常规文件计。结果与 `2f87515` 成品接近。安装文件位于 `D:/rf-audit-windows-b0db4ce/build/Output/ReviewFlow-Setup-x64.exe` 和 `D:/rf-audit-task-visibility-20261125/b0db4ce/ReviewFlow-x86_64.AppImage`。

使用同一 `b0db4ce` 源码和依赖的 WSL Ubuntu 服务端复验通过首页、注册、团队角色、属主和受邀成员列表可见性、未受邀账号隔离及用户数据库、密钥文件权限。运行绑定回环地址，使用隔离的数据目录。此前的 systemd 和 nginx TLS 验收对应较早提交。本快照的 Ubuntu 部署复验限于服务进程和应用行为。

构建、成品运行、文件摘要和服务端日志在 `out/product-audit/resumed-20261125/b0db4ce/`。本节的成品早于 `42da67f` 批次 CSV 修补。Windows 干净主机的图形安装、卸载和 macOS arm64 成品验收待补。

## 批次 CSV 修复后的成品复验

Windows x64 和 Linux x64 从 `42da67f02e4771f07cfda785204f933de157581a` 重新构建。真实成品覆盖改名重传后的批次 CSV、题录去重、筛选、主动学习、PDF、效应量及文档导出、轨迹栅格化与旧包恢复。相同的改名重传探针在 `b0db4ce` Linux 成品上复现旧文件名。Windows 同时通过应用文件清单的 493 项比对及离线依赖修复探针。Linux 工作流运行于断网容器。

| 平台 | 下载字节 | 展开文件字节 | SHA-256 |
|---|---:|---:|---|
| Windows x64 安装包 | 218,672,105 | 594,741,544 | `de6c681973107cd5f6093a137bbc884c772b718fd0d11a34f45a222b9b37ce0e` |
| Linux x64 AppImage | 177,908,216 | 448,696,056 | `b3c11f23cd0f31ccdfabc9e2b82a83e78b7027b30816ac862b47345a3495e815` |

WSL Ubuntu 使用 `42da67f` 的源码和运行依赖，通过隔离的 systemd 用户服务和 nginx TLS 验证健康接口与工作区入口。客户端验证了本次生成证书的信任和主机名。该结果对应当前部署启动与 TLS 接入，团队角色 HTTP 证据见前一节。成品及部署证据在 `out/product-audit/resumed-20261125/42da67f/`。

`df04cf62c552e3a5c7fa60d6583782ba10888251` 只改动 Linux 构建及其回归测试。正式构建入口生成 166,644,216 字节的 Linux x64 AppImage，SHA-256 为 `7349e9a9b25215c01e5dae5398f1e8cc8e5a81e5c08615908bc630e98e005b18`。在断网容器通过同一实际工作流，包含改名重传后的 CSV、旧包恢复及编码字段身份。成品位于 `D:/rf-audit-task-visibility-20261125/df04cf6/ReviewFlow-x86_64.AppImage`，原始运行记录在 `out/product-audit/resumed-20261125/df04cf6/`。裁剪范围和实测字节见[性能与成品体积](performance.md)。

## 剂量反应存储修补后的 Linux 复验

`65d7c7e` 从提交归档重新构建，Linux x64 AppImage 为 166,644,216 字节，SHA-256 为 `a7d063064b90db4a712c6664d1a555904ffdf8ed734bbab8ef40023c42cbd38c`。在断网容器复验 Cairo 栅格化、常规工作流、旧包恢复，并通过成品 HTTP 验证六种异常存储值下的曲线列表、线性合成、非线性合成及 CSV 导出。CSV 保留被排除的记录编号和参与计算的研究来源定位。此成品早于 `9ea6ca2` 的图表提示修补。

成品位于 `D:/rf-audit-task-visibility-20261125/65d7c7e/ReviewFlow-x86_64.AppImage`。构建、校验和及原始日志存于 `out/product-audit/resumed-20261125/analysis-read-and-grouping/linux-65d7c7e/`。

`9ea6ca2` 的 Windows x64 安装包为 218,667,546 字节，SHA-256 为 `1b191f18b6b96d93b1c5010fd686d07ba0bc0e411474ea1c680c4608c61e787a`。展开文件为 594,750,935 字节。应用文件清单比对 493 项通过。安装包内的运行时走通相同的六种异常、正常工作流、旧包恢复及离线依赖修复。校验脚本的最后一步因子进程中找不到 `Get-FileHash` 退出，随后在父进程独立计算 SHA-256、统计展开字节并核对各验收步骤退出码。干净 Windows 系统的图形安装、注册与卸载仍未实测。

安装包位于 `D:/rf-audit-windows-9ea6ca2/build/Output/ReviewFlow-Setup-x64.exe`，原始记录在 `out/product-audit/resumed-20261125/analysis-read-and-grouping/windows-9ea6ca2/`。

## Linux 冻结模块裁剪复验

`8cbc75a` 的 AppImage 为 159,754,744 字节，SHA-256 为 `23f4062580dfdf765d2248495c2074f3ea181b005a50fd7d137ec87befe1afb9`。从 AppImage 读出启动器并与 AppDir 的对应文件核对，确认已去除 1,115 个 pandas 测试模块。绘图模块已显式保留，其余冻结 Python 模块名与 `65d7c7e` 一致。断网成品再次通过栅格化、常规工作流、旧包恢复和六种剂量反应异常场景。

PyInstaller 仍为 1,096 个被排除的 pandas 测试隐藏导入记录找不到模块的诊断。构建退出码为 0，成品已通过上述验证。成品位于 `D:/rf-audit-task-visibility-20261125/8cbc75a/ReviewFlow-x86_64.AppImage`，清单与日志在 `out/product-audit/resumed-20261125/analysis-read-and-grouping/linux-8cbc75a/`。

## 原生安装验收待办

- Windows 当前主机为 Windows 11 家庭中文版，build 26200。本地未找到可直接使用的 Sandbox、Hyper-V、VMware 或 VirtualBox 测试机。DISM 查询返回 740，Windows 功能的启用状态尚未核验。已独立重算上述 `9ea6ca2` 安装包的 SHA-256。后续在干净 x64 图形主机上用普通用户走安装向导，检查默认路径、开始菜单、系统应用注册、安装标记、首次启动、账号注册与重新登录。应用仍在运行时执行卸载，检查进程、快捷方式和安装目录的清理，再安装后验证数据目录和任务保留。桌面快捷方式、旧版升级和修复入口各自记录结果。上述图形操作尚未执行。
- 本地工作流在 `5fb2cf8` 提供手动触发入口，使用 `macos-15` 构建 arm64 DMG，手动运行会上传 Actions 成品且不会创建 GitHub Release。工作流设置 `REVIEWFLOW_CAIRO_LIB_DIR`，构建脚本据此收录 Cairo，并清除动态库环境变量后对冻结 `.app` 运行 SVG→PNG 探测。直接调用脚本时若未设该变量，会跳过这两步。独立核对确认当前载荷校验读取创建 DMG 前的 `.app` 目录。原生验收须从挂载的 DMG 检查应用布局，将应用复制到 Applications 后从 Finder 启动并重启，核对系统应用数据路径、签名与 Gatekeeper 以及没有 Homebrew Cairo 的环境下的业务流程。已核对本地入口，远端分支是否可选尚未查证，本轮未触发构建。见 [发布工作流](../../.github/workflows/release.yml) 与 [macOS 构建脚本](../../build/build_macos.sh)。

## Windows 字体优化后成品

`cb224f7` 的 Windows 试制包为 217,899,405 字节，SHA-256 为 `14c2ca85e05b211eafde38331febd2826cb34d54b92c8854953c1fa38dde6850`。使用同一经过验收的 `9ea6ca2` 运行时与应用暂存，复制两个提交间更改的前端内容后由 Inno Setup 6.7.3 重新编译。相同运行时的 TTF 对照包为 218,671,001 字节。压缩下载少 771,596 字节，展开应用少 9,073,688 字节。干净检出的标准成品检查比对 493 份应用文件，通过。

使用解包运行时和 Chromium 复验字体直接选择、组合回退和刷新恢复。常规工作流覆盖启动、事件流、导入更名溯源、去重、筛选、主动学习排序、PDF、效应存储、DOCX、PPTX、轨迹 PNG、六种异常剂量数据、旧任务包和字段身份恢复。离线修复成功生成独立依赖目录。干净 Windows 图形安装与卸载仍待主机。安装包位于 `D:/r25fontp/final.exe`，结果见 `out/product-audit/resumed-20261125/font-footprint/windows-cb224f7/`。

## Linux 字体优化后成品

`cb224f7` 的 Linux x64 AppImage 为 157,223,416 字节，SHA-256 为 `fa796c1adee690833cec588df0915a5f7e5f3f12f2bca9202617218a9248e877`。从已验证的 `8cbc75a` AppDir 重包，继续使用相同的冻结启动器。对比另外 3,562 个文件及符号链接，内容摘要或链接目标一致。字体、清单、加载脚本和页面均与目标 Git 对象一致。相比 159,754,744 字节的来源 AppImage，下载少 2,531,328 字节，约 1.58%。本次复用既有冻结成果。

实际 AppImage 在只有环回接口的隔离环境启动，HTTP 返回新 WOFF2 和对应前端文件。旧 TTF 路径返回 404。复验启动、导入及去重、筛选、排序、PDF、效应量、DOCX、PPTX、轨迹 PNG、字段身份和旧包恢复。屏蔽宿主标准 Cairo 库后栅格化仍通过，测试环境保留其他宿主库。成品及日志在 `D:/rf-audit-validation-5fb2cf8/linux-cb224f7/`，摘要归档在 `out/product-audit/resumed-20261125/linux-cb224f7/`。

## `dbee137` 全新源码成品

| 平台 | 下载字节 | SHA-256 | 验收范围 |
|---|---:|---|---|
| Windows x64 | 217,910,884 | `8d79d9b632fbfac407936b578b52d30101eac78619383069751bbc02377d9653` | 标准批处理从干净源码构建，复用摘要已核对的离线下载缓存。解包后 493 个发布应用文件逐项一致，展开 15,734 个文件共 585,598,017 字节。实际本地服务返回新剂量图脚本版本及对应源码字节。 |
| Linux x64 | 157,223,416 | `fedff77cef8652d8b07839f9b923d4daf78f120b94c1cf8d196b9a579a7c405b` | 从源码执行安装载荷暂存、PyInstaller 6.22.3 冻结及 AppImage 打包。独立离线驱动复用依赖与校验过的工具，跳过下载和安装，显式传入本地运行时。发布验证核对 313 个应用文件并登记 173 个冻结条目。 |

两平台的真实成品均通过应用健康检查、事件流、导入更名、去重、筛选、主动学习排序、PDF、效应量存储、DOCX、PPTX、轨迹 PNG 及任务包恢复。Linux 在禁用外网的容器复验，缺少系统 Cairo 的环境仍能栅格化。旧包恢复的账号差异仍按此前记录。Windows 本次为解包运行，干净图形主机上的安装、注册与卸载待验。原生 Apple Silicon 安装与运行待验。

Windows 安装包位于 `D:/r25freshwin/build/Output/ReviewFlow-Setup-x64.exe`。Linux AppImage 位于 WSL 的 `/home/ubuntu/rf-dbee137.SDMjeT/build/dist/ReviewFlow-x86_64.AppImage`。原始证据分别归档在 `out/product-audit/resumed-20261125/windows-dbee137/` 与 `out/product-audit/resumed-20261125/linux-dbee137/`。该批成品以 `dbee137` 为产品源码快照。

## `395ab3c` Windows 和 Linux 成品

| 平台 | 下载字节 | SHA-256 | 构建及内容核对 |
|---|---|---|---|
| Windows x64 | 217,929,684 | `f8d1edda5c13f1d95c4d29b5443fba17f6866f48f7b0c962154a2012afda87c0` | 标准源码构建使用已核对的下载缓存。展开 15,734 个文件共 585,620,082 字节，493 个发布应用文件逐项一致。 |
| Linux x64 | 157,239,800 | `400e3f0d43936a0ee763a6e3a0cab54b7a4f51d78440345c246b7371db56c86f` | 标准脚本从 Git 源码归档全新冻结。使用缓存依赖和打包器，打包器仍从网络获取连续构建的 AppImage 运行时。校验 313 个应用文件并登记 173 个冻结条目。 |

两个成品实际通过首屏、事件流、题录导入与去重、筛选、主动学习、PDF、效应量、DOCX、PPTX、轨迹 PNG 和旧版任务包恢复。Windows 另通过当前版任务包恢复、跨端口 CORS 预检和关联报告脚本的实际 HTTP 字节比对。Linux 在断网容器验证，缺少系统 Cairo 时仍可栅格化。两平台均有跨账号旧包时默认筛选列表为空的观察，仍按前文记录。Windows 使用解包程序验收。干净主机图形安装、注册和卸载以及 Apple Silicon 原生运行待验。

Windows 成品在 `E:/r25w395/build/Output/ReviewFlow-Setup-x64.exe`。Linux 成品在 `E:/mubi-reviewflow/out/product-audit/resumed-20261125/linux-395ab3c/ReviewFlow-x86_64.AppImage`。原始结果分别归档在 `out/product-audit/resumed-20261125/windows-395ab3c/` 和 `linux-395ab3c/`。

## `f41b284` 固定运行时后的 Linux 成品

标准脚本在已核验的审查暂存目录重新冻结 `f41b284` 源码并生成 Linux x64 AppImage，大小 157,243,896 字节，SHA-256 为 `3e0d5dd4fa8bfd7e37c0094a1ea2814bd390e0440ccfa909883b622dd0a5dfc1`。源码归档没有 Git 元数据，构建日志保持正常验证告警并无 Git 帮助文字。脚本校验固定 AppImage 运行时的 SHA-256，打包器未从连续渠道二次下载。冻结验证核对 313 个发布应用文件并登记 173 项冻结条目。

断网容器重新通过缺少系统 Cairo 时的栅格化、启动、事件流、导入、去重、筛选、主动学习、PDF、效应量、DOCX、PPTX、轨迹 PNG 和旧任务包恢复。运行验证用容器内存临时目录保持 D 盘余量。成品、校验和和原始日志在 `E:/mubi-reviewflow/out/product-audit/resumed-20261125/linux-f41b284/`。aarch64 下载参数与摘要通过模拟检查，实际 Linux 成品为 x86_64。旧版内核上的 AppImage 运行仍待验证。本成品早于普通任务删除修复 `c76193e`。

## `f56b066` 检索任务包成品

| 平台 | 下载字节 | SHA-256 | 验收范围 |
|---|---|---|---|
| Windows x64 | 217,941,026 | `de9ad1ce3ae401e03e796d6cfca01049608a5f51eea9fa097debe1ec99be6a64` | 干净检出离线构建。解包 15,736 个文件共 585,666,228 字节，494 个应用文件与源码逐项一致。 |
| Linux x64 | 157,268,472 | `521d845bbcaf109ef15cb3c993d14b65ee2d7a78bc1702cab1a10ae6a5778a75` | 标准脚本重新冻结。断网成品和缺少系统 Cairo 的栅格化检查通过。 |

两份成品都通过旧搜索状态迁移、草稿新增编辑、快照、带检索的第 2 版包、显式省略检索的第 1 版包和实际恢复。两种恢复都关闭自动检查。Windows 的直接解包验收和 Linux 的断网验证使用相同的搜索工作流。两个成品基于 `f56b066`，之后的 `e36048f` 只调整界面文案和说明。干净 Windows 图形安装、卸载和 Apple Silicon 原生验收待测。日志见 `out/product-audit/resumed-20261125/windows-f56/` 和 `linux-f56b066/`。

## `c8cfb8d` Linux 数值模块裁剪成品

标准脚本从 `c8cfb8d` 源码归档构建 Linux x64 AppImage。成品 147,261,944 字节，SHA-256 为 `67bfbe0de60dc03f4339da97fb9b47b261d0b7ef0165dd851dd04d362e93f224`。比 `f56b066` 基线小 10,006,528 字节（6.36%）。从两份成品抽取的冻结档案核对通过，裁剪了 SciPy、scikit-learn 和 statsmodels 的 1,136 个测试模块，保留两个明确要求保留的模块。共同条目的类型、长度和摘要一致。

离线容器重新通过无系统 Cairo 时的栅格化、启动、事件流、导入与去重、筛选、学习排序、PDF、效应量、DOCX、PPTX、轨迹 PNG 以及旧版和现版任务包恢复。PM 与 HKSJ、Egger 和 SVM 的 JSON 结果与独立基线相同。成品在 `D:/rf-audit-validation-20261126/linux-c8cfb8d/ReviewFlow-x86_64.AppImage`。日志、脚本与归档摘要在 `out/product-audit/resumed-20261126/linux-c8cfb8d/`。

## `8ea639f` 的 Windows 和 Linux 成品

| 平台 | 下载字节 | SHA-256 | 验收 |
|---|---:|---|---|
| Windows x64 | 217,915,986 | `6aedda3b130c627a6fee7a3c5ba9199d6113bcb435d2d69c960c6f4919c267a9` | 从干净检出构建后解包，496 个应用文件与同一 Git 版本一致，修复批处理保留 CRLF。 |
| Linux x64 | 147,307,000 | `c14f7c13ba7f98bf084d17c3c4df56187505b88b510ba3aef48deac2c3593940` | 从 Git 归档冻结，314 个应用文件通过核对，记录 175 个冻结条目。在无系统 Cairo 的离线容器验收。 |

两平台通过启动、前端与事件流、旧相对路径 PDF、导入与去重、筛选、主动学习、Office 和轨迹 PNG 导出。恢复现有任务包后编码字段身份保持一致，也实测读回早期任务包。Linux 另通过同目录第二个后端拒绝检查。Windows 第一轮构建预检引用了错误的批处理名，独立成品核对首次也因指向正在修改的源树而中止。更正后以两个干净检出完成构建和解包验收。

与 `f56b066` 的同平台基线相比，Linux 成品减少 9,961,472 字节（6.33%），Windows 成品减少 25,040 字节（0.01%）。证据在 `D:/rf-audit-validation-20261126/audit-windows-8ea639f/` 和 `D:/rf-audit-validation-20261126/audit-linux-8ea639f/`。本次 Windows 验收运行解包后的成品，干净主机的图形安装与卸载及 Apple Silicon 原生验收待测。

### `cf6e2cb` Windows 的跨账号恢复

新成品 217,928,027 字节，SHA-256 为 `cec80224fb2cf40a8982a38a7c0c5ae98a9a4eb0c653ec162f9a19fdafc70778`。按同提交独立检出核对 496 个发布文件通过。用解包后的桌面后端导出带历史协议和 PDF 的任务，由另一测试账号恢复。原筛选决定逐字段一致，新属主资料库存在且通过 SQLite 检查。常规启动、导出及早期任务包流程也通过。第一轮验收脚本误在桌面模式调用了服务器专属的邀请接口，删去该调用后复跑通过。实际团队包由源代码定向验收覆盖。

构建和解包临时目录已回收。证据在 `D:/rf-audit-validation-20261126/audit-windows-cf6e2cb/`。

## `e2ee699` Windows 暂存区裁剪成品

从干净检出构建 Windows x64 安装包，保留两份批处理的 CRLF 行尾，复用同一编译器及锁定依赖。成品为 209,627,470 字节，SHA-256 为 `4698f5004b94294cd17ee6949d1076e553fe8337cb1a7b1d408824d47b49cd5b`。与 `cf6e2cb` 成品配对解包，减少 2,885 个预期文件和 48,016,111 字节，下载小 3.81%。构建阶段移除 116 处测试目录，保留仍有包内引用的 `scipy/special/tests` 与 `statsmodels/tsa/tests`。54 个离线 wheel 均与对照字节一致。

从解包运行时实测启动、事件流、历史相对路径 PDF、导入去重、决定保存、主动学习、效应量、DOCX、PPTX、轨迹 PNG、当前版跨账号恢复及早期任务包恢复。PM/HKSJ 和 Egger 与独立预期相符，SVM 核对通过。离线修复探针由夹具处理确认窗口并截取修复后启动，实际依赖修复成功创建用户覆盖层。Windows 定向测试 2 项，Ubuntu 打包回归 20 项通过。

文件比对最初把独立构建生成的路径和时间戳当成差异。按生成文件格式复核后，31 份差异分别对应构建路径、启动器时间戳或引用这些文件的 RECORD 条目。其余 4,284 份共同文件的字节差异为 Python 字节码，未逐项比较编译后指令。成品在 `D:/rf-audit-validation-20261126/audit-windows-e2ee699/`，逐文件比对和运行记录在 `D:/rf-audit-validation-20261126/audit-windows-dependency-tests/`。干净 Windows 图形安装、注册和卸载仍待验。

## `602a503` 的 Windows 和 Linux 成品

同一产品源码提交包含按任务目录限制元数据读保护，以及创建和删除任务发出成功响应后再清理回收站。

| 成品 | 下载字节 | SHA-256 |
| --- | ---: | --- |
| Windows x64 安装包 | 209,625,357 | `92783d6b66452f35893fbd402b3520708c5330d18d493eeb3740dba6614a0d9f` |
| Linux x64 AppImage | 147,311,096 | `0d48cd76f227e7b478e86086d9abe8d7245f6b9c740006a750b2f0d8c4d37452` |

Windows 从干净检出构建，保留两份批处理的 CRLF。使用同提交另一检出核对解包后的 496 个应用文件，全部一致。用包内运行时通过依赖、聚类、SVG 栅格化、轨迹导出、启动及离线修复。修复探针以夹具完成确认并截取最终启动。Linux 在禁用网络和缺少系统 Cairo 的容器通过栅格化与应用工作流。两份成品均实测通过历史相对路径 PDF 读取和归档、RIS 导入与去重、筛选、学习排序、效应量、Office 和轨迹 PNG、旧任务包及当前包跨账号恢复。原始日志分别在 `D:/rf-audit-validation-20261126/audit-windows-602a503/` 和 `D:/rf-audit-validation-20261126/audit-linux-602a503/`。构建及验收的临时源码和数据已回收。

构建编号对应 `602a503`。七项辅助步骤以仅增加审查文档的 `178cb52` 运行并全部通过。Windows 干净主机的图形安装与卸载、Apple Silicon 原生验收仍待验证。

## b97aede 的回收站恢复成品验收

| 成品 | 下载字节 | SHA-256 |
| --- | ---: | --- |
| Windows x64 安装包 | 209,622,382 | 2dab4a72dcd3951225955319fc52a9a593053c520c72085c54513a5e31d79cc1 |
| Linux x64 AppImage | 147,315,192 | 55767b415bb63b349fdffbba5030f85cfcb4d4424a812ac7e51c4f5f1fe61806 |

两个实际成品均从 b97aede 构建。分别通过 Windows 解包运行时和 Linux 断网容器创建合成任务，移入回收站，核对合成文件字节及请求锁状态，手动移回目录，并在同一运行中的后端保存修改。历史相对路径 PDF、导入去重、筛选、主动学习、Office 和轨迹导出、不同账号及早期任务包恢复同次复验通过。

Windows 解包与另外一份精确提交检出核对 496 个载荷文件，均一致。Windows 包内运行时通过离线修复，Linux 在无系统 Cairo 的独立容器通过栅格化。构建和验收均退出 0，临时源码及运行数据已回收。详细证据在 D:/rf-audit-validation-20261126/audit-windows-b97aede/ 与 audit-linux-b97aede/。

成品对应 b97aede，后续 ea0e483 的 PDF 键盘交互已完成源码浏览器与定向验证。干净 Windows 图形安装及卸载、原生 macOS arm64 仍待验。

## 38189df Linux 成品

- 精确源码提交 38189df120705caa6cd849bb76708f8291236647 在 WSL2 Ubuntu 构建。验收使用独立离线容器，AppImage 字节为 147,315,192，与 b97aede 相同。SHA-256 为 5d366dc22282d8b826f59b25c1e962920cea5159d81207eaca46211a35ab19d4。
- 构建内 314 个应用文件通过完整比对，175 个冻结条目另有入口与源文件摘要记录。离线运行核对 PDF 批注键盘入口的已提交 JS 摘要、三种剂量反应模型、CSV、Word、PowerPoint 和 LaTeX 的提醒内容。启动、事件流、RIS 重复去重、排序、历史 PDF 读取与归档、任务回收恢复、跨账号和旧任务包恢复均通过。
- 包内键盘修复的执行证据来自此前用同一份源码完成的实际浏览器键盘回归。此次包内通过 HTTP 读取资源校验内容。安装包构建目录和验收容器已回收。记录在 D:/rf-audit-validation-20261126/audit-linux-38189df/。

## 38189df Windows 成品

- 精确源码提交 38189df120705caa6cd849bb76708f8291236647 用离线依赖缓存和 Inno Setup 构建。安装包为 209,625,327 字节，比同环境 b97aede 增加 2,945 字节。SHA-256 为 5d6449d0db02e12962162960e3275eeaa78d8a5523e0d70d4552b7b126563ec5。
- 独立解包比对 496 个应用文件无差异。构建内和解包后运行时检查均通过。另从解包成品确认 PDF 键盘资源摘要，核对三个剂量模型及四种提醒导出，回归 RIS 导入、去重、排序、历史 PDF、任务回收和跨账号与旧包恢复。构建和解包临时目录已回收。图形安装、卸载仍待干净主机验证。
- 构建清单、摘要与通过日志在 D:/rf-audit-validation-20261126/audit-windows-38189df/。


## 04fb94b Windows 和 Linux 成品

两平台从精确提交 `04fb94b5ae610646a2420d1e82163ec91d0f8dc1` 构建。验收直接运行新成品中的程序。

| 平台 | 下载字节 | SHA-256 |
| --- | ---: | --- |
| Windows x64 Inno 安装包 | 209,625,326 | `e7113e8876ad47e2eddf51787be26a2f27c3b6a6eefa8299f78fa3ede373ccda` |
| Linux x64 AppImage | 147,315,192 | `6a56c6b8f2f4aa68146112effcd802f20bee8d7f47927676bca69f4d81c43381` |

两个成品都用 12 项合成研究实测首次生成证据概要表、返回发表偏倚信号、下载 CSV 和 Word。既有回归包括首页 HTTP 和事件流、导入去重、筛选、主动学习、历史 PDF、三个剂量模型及四种提醒导出、任务回收、跨账号恢复和旧任务包恢复。

Windows 从干净检出构建并独立解包，496 个应用文件逐项核对通过，离线依赖修复通过。Linux 核对 314 个应用文件，记录 175 个冻结条目，在断网容器通过缺少系统 Cairo 时的栅格化和业务流程。构建和验收临时目录已回收。干净 Windows 主机的图形安装及卸载、原生 macOS arm64 仍待验证。

构建、摘要和验收日志在 `D:/rf-audit-validation-20261126/audit-windows-04fb94b/` 和 `D:/rf-audit-validation-20261126/audit-linux-04fb94b/`。


## 233cf48 筛选提示与任务导航

两平台均从精确产品提交 `233cf48453e5a28e3c0ac023f8c64b6807de596d` 构建，构建及独立成品验收退出码均为 0。

| 平台 | 下载字节 | SHA-256 |
| --- | ---: | --- |
| Windows x64 Inno 安装包 | 209,624,090 | `bf3c87bc819c6eb9a1075f45b545b46ec9c59e779d2229921eefb1da1bfaccab` |
| Linux x64 AppImage | 147,311,096 | `19e953f78e186066b111d26af8bec5138ffb422723ffc7d08a973df722bf6beb` |

两份成品的实际 HTTP 首页均返回初筛、复筛提示节点与统一的进度读取代码。旧进度响应晚于任务切换的交互证据来自同一产品源码的浏览器对照。安装包运行验收另通过启动和事件流、导入去重、主动学习、历史 PDF、证据概要与导出、剂量模型、回收和旧任务包恢复。

Windows 独立解包核对 496 个应用文件通过，运行和离线修复均通过。Linux 核对 314 个应用文件并记录 175 个冻结条目，在断网容器验证业务和缺少系统 Cairo 时的栅格化。两平台构建和验收临时目录均已回收。相比先前同平台使用的 `f56b066` 体积基线，Windows 下载包小 3.82%，Linux 小 6.33%。干净 Windows 主机的图形安装与卸载、原生 macOS arm64 仍待验证。

实际成品、下载摘要与验收日志在 `D:/rf-audit-validation-20261126/audit-windows-233cf48/` 和 `D:/rf-audit-validation-20261126/audit-linux-233cf48/`。

Windows 成品补测了数据目录独占。使用同一安装包解出的自带解释器和桌面后端入口，在独立端口运行四个先后或并行的进程。第一个在合成任务保存描述。第二个使用同一目录，启动时因目录占用退出，原进程仍可读取任务。使用另一目录的进程可同时运行，并且任务列表彼此独立。结束原进程后，以相同目录重新启动可登录、读回旧描述并成功修改。测试脚本首次误用了未提供的单任务 GET，换用产品的任务列表接口后完整重跑通过。解包和两套合成数据均已回收。证据在 `D:/rf-audit-validation-20261126/audit-screening-progress-scope/windows-artifact-data-directory-lease.log`。

## f3ab8a6 桌面启动器就绪判定

Linux x64 AppImage 由精确提交 `f3ab8a6390623779a25e0ed70b93d847a553e1ea` 构建，大小 147,311,096 字节，SHA-256 `2b033bae7f3db4ff2c95e96e2eb6de27952a473541915f03ed63b37976cf1c2f`。离线容器的栅格化、事件流、导入、筛选、分析导出和旧任务恢复均通过。额外从 AppImage 的常规桌面入口启动，记录器只收到一次地址，该地址的健康检查和运行实例接口均响应。此项覆盖成品正常启动，超时分支由两组源码回归覆盖。构建源树及合成数据已回收。证据在 `D:/rf-audit-validation-20261126/audit-linux-f3ab8a6/`。

同一提交的 Windows x64 Inno 安装包为 209,615,198 字节，SHA-256 `347ce53ae3d33fd9da43c6e85f20665d3334ab0eca5ed515d8e4c006e58c5d5f`。独立解包核对 496 个应用文件，差异为零。包内运行时通过启动、历史 PDF、导入筛选、分析导出和旧任务包恢复。离线依赖修复通过探针代替确认对话进行。首次构建包装命令与 Python 构建器占用同一日志文件，外层改用 `launch.log` 后重跑通过。最终验收退出码为 0，构建及解包目录已回收。Windows 图形安装和卸载留作独立验收。证据在 `D:/rf-audit-validation-20261126/audit-windows-f3ab8a6/`。

## 5c1df27 桌面研究数据迁移

Linux x64 AppImage 从精确提交 `5c1df273e64692debd872a7d4b9bd27f4b409773` 构建，大小 147,315,192 字节，SHA-256 `32a63b029afb18fc519bea7319987c150e322eae50763685a2298f3753ad356a`。构建内核对了 314 个应用文件并记录 175 个冻结条目。独立离线容器通过栅格化、启动与事件流、RIS 导入去重、筛选、主动学习、历史 PDF、分析导出和旧任务包恢复。

从 AppImage 的常规桌面入口启动，使用合成账号和任务，在设置 API 选定新目录并正常退出。再启动后，原账号登录成功，任务内容和 SQLite 写前日志中的已提交数据均可读，原库的 WAL 字节保持一致。构建、成品验收和迁移验证均退出 0，临时源码、容器和合成数据已回收。证据在 `D:/rf-audit-validation-20261126/audit-linux-5c1df27/`。


同一提交的 Windows x64 Inno 安装包大小为 209,622,437 字节，SHA-256 `cf4374491e7ebb7ae2b9b94cd5ed7b4fab9e4cf473ddc993209a7409e1176ac0`。独立解包对比 496 个文件无差异，常规工作流及离线运行时修复通过。

使用解包自带的解释器和桌面启动入口，模拟副本完成后配置写入中断。随后在原库写入新任务描述，退出再启动，确认程序保留原库和待迁移状态，中断后写入的任务描述仍可读，待切换副本内容不受影响。取消旧迁移并改选空目录后，原账号、最新任务和 SQLite 已提交数据均可读。构建、成品验收和迁移验证均退出 0，解包及合成数据已回收。迁移探针首次未捕获子进程标准输出，补齐日志后同包重跑通过。证据在 `D:/rf-audit-validation-20261126/audit-windows-5c1df27/`。真实研究库迁移、干净 Windows 图形安装及卸载、原生 macOS arm64 仍待验证。
