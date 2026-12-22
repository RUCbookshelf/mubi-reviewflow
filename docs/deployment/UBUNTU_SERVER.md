# ReviewFlow Server Deployment Guide (Ubuntu)

> **2.1.5 + Python 3.12：**若测试外部 AI 时出现通用服务错误，请参阅 [HTTPS 兼容补丁与应用步骤](2.1.5-HTTPS-HOTFIX.md)。
> **2.1.5 + Python 3.12:** For generic errors when testing external AI, see the [HTTPS compatibility hotfix and application guide](2.1.5-HTTPS-HOTFIX.md).

[中文](#zh-cn) · [English](#en) · [Français](#fr) · [Русский](#ru) · [Español](#es) · [日本語](#ja) · [Português](#pt) · [Deutsch](#de) · [Српски](#sr) · [한국어](#ko)

<a id="zh-cn"></a>
## 中文

本指南依据 Ubuntu 24.04 上完成的团队协作模式部署整理。Ubuntu 20.04、22.04、24.04 均可作为部署环境；建议使用 Python 3.12。网络需能访问 GitHub。建议至少 2 GB 内存、10 GB 磁盘，并安装 Nginx。其他 Ubuntu 版本或 Python 版本请先核对依赖兼容性。

命令中的 `/home/ubuntu` 是示例目录，请替换为实际服务器账户和源码位置。

### 1. 安装系统依赖并获取源码

```bash
sudo apt-get update
sudo apt-get install -y python3-venv libcairo2 git
git clone https://github.com/RUCbookshelf/mubi-reviewflow.git
cd mubi-reviewflow
```

`libcairo2` 用于 Linux 下的 SVG 渲染；缺少它可能导致部分图形导出异常。

要让中文流程图出现在 PNG、PDF 和 Word 导出里，还需要一套中文字体（例如 `sudo apt-get install -y fonts-noto-cjk`）；没有时这些导出里的流程图回退成英文，对账区的流程图预览不受影响。

### 2. 创建虚拟环境并安装依赖

```bash
python3 -m venv .venv
.venv/bin/pip install --upgrade pip
.venv/bin/pip install -r build/requirements-app.txt
```

依赖文件是 `build/requirements-app.txt`；仓库根目录没有 `requirements.txt`。

### 3. 准备持久数据目录

```bash
mkdir -p /home/ubuntu/reviewflow-data
```

服务器模式要求 `COBOOKSHELF_DATA_DIR` 使用绝对路径。账户、任务数据库、导入原件、PDF 和筛选决定均保存到该目录。请定期备份整个目录。

**数据目录权限要求（必须执行）**：该目录保存账户库 `users.db`（bcrypt 口令哈希）、JWT 签名密钥 `.jwt_secret` 以及各任务的筛选决定数据库。应用在 POSIX 上会以 0600 创建 `.jwt_secret`，并在建库后把 `users.db` 收紧为 0600，但**目录本身**的访问权限必须由部署者保证：数据目录必须归属运行服务的专用账户，且权限为 0700（per-user，其他用户与组不可读、写、列目录）——否则同机其他本地账户可以绕过应用直接读取密钥与数据库文件（Windows 部署 `.jwt_secret` 没有应用层 ACL 保护，更必须依赖 NTFS 目录 ACL 只授予运行账户）：

```bash
sudo chown -R ubuntu:ubuntu /home/ubuntu/reviewflow-data
sudo chmod 700 /home/ubuntu/reviewflow-data
```

备份、迁移与归档该目录时同理：不得放宽权限，不得复制到其他账户可读的共享位置。

### 4. 以服务器模式启动（团队协作必需）

**不要用 `build/launcher.py` 启动团队服务器。** 该启动入口不会以团队模式运行（设置 `REVIEWFLOW_MODE=server` 时会直接报错退出、返回码 2，且不读取也不改动你的数据目录），也不提供团队邀请和共享进度 API。服务器应直接通过 `build_app()` 启动完整的 API 和前端服务：

```bash
cd /home/ubuntu/mubi-reviewflow
REVIEWFLOW_MODE=server \
COBOOKSHELF_DATA_DIR=/home/ubuntu/reviewflow-data \
nohup .venv/bin/python -c "import sys; sys.path.insert(0, 'build'); from launcher import build_app; import uvicorn; uvicorn.run(build_app(), host='127.0.0.1', port=8613, log_level='warning', proxy_headers=False, workers=1)" \
> /home/ubuntu/reviewflow-data/server.out 2>&1 &
```

**每个数据目录只运行一个 ReviewFlow 后端进程。** 使用一个 Uvicorn worker 和一个服务副本。升级或手动重启前，先停止使用该目录的旧进程。

`REVIEWFLOW_MODE=server` 开启服务器团队协作；`build_app()` 同时提供 API 和前端。进程只监听 `127.0.0.1:8613`，由 Nginx 对外提供 HTTPS。生产环境建议使用 systemd 管理服务，以便开机自启和崩溃后恢复；上面的 `nohup` 命令适合验证部署，不会自动开机启动。

**任务包权限。** 服务器默认只允许任务属主导出交接包，其中包括成员已提交的判断及证据。完整备份还包含所有成员的私人笔记、个人标记、草稿和操作历史。如确需恢复用途，请在服务进程的环境中设置 `REVIEWFLOW_ALLOW_FULL_BACKUP=on` 并重启服务。此设置对该服务的所有任务生效，下载前仍须由属主确认。恢复默认限制时，移除该变量并重启服务。

验证本机服务：

```bash
curl http://127.0.0.1:8613/api/health
```

### 5. 配置 Nginx HTTPS 反向代理

#### 场景 A：独立端口部署（推荐）

将域名或 IP、证书路径替换为实际值：

```nginx
server {
    listen 8443 ssl;
    server_name your-domain.example;

    ssl_certificate     /path/to/fullchain.pem;
    ssl_certificate_key /path/to/privkey.pem;
    ssl_protocols TLSv1.2 TLSv1.3;

    # 上传上限：nginx 默认 client_max_body_size 仅 1m，>1MB 的正常上传
    # （PDF 全文等，应用层单文件上限 100MB）会被代理层直接 413。
    # 任务包（整包导出/导入）在应用层按 2GB 封顶，所以这里是 2048m。
    client_max_body_size 2048m;

    # 登录/注册限流（反代场景必须由 nginx 完成，见下方安全说明）：
    # 应用层按直连对端 IP 分桶，反代后所有请求的对端都是 nginx 本机。
    # zone 声明必须放在 http{} 上下文（例如新建
    # /etc/nginx/conf.d/rf_auth_limit.conf，内容一行：
    #   limit_req_zone $binary_remote_addr zone=rf_auth:10m rate=5r/m;
    # ），server 块内只放 limit_req 引用。
    # R6-S1 修正：限流只覆盖登录/注册（写操作、有口令猜解面）；会话恢复
    # GET /api/auth/me（前端每次启动调用）不得限流——此前 ^~ /api/auth/
    # 前缀把 /me 也计入，多标签/频繁刷新的第 6 个请求被 nginx 429，
    # 合法会话无法恢复。
    location = /api/auth/login {
        limit_req zone=rf_auth burst=5 nodelay;
        limit_req_status 429;
        proxy_pass http://127.0.0.1:8613;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto https;
        proxy_read_timeout 600s;
    }
    location = /api/auth/register {
        limit_req zone=rf_auth burst=5 nodelay;
        limit_req_status 429;
        proxy_pass http://127.0.0.1:8613;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto https;
        proxy_read_timeout 600s;
    }

    location / {
        proxy_pass http://127.0.0.1:8613;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto https;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection "upgrade";
        proxy_read_timeout 600s;
    }
}
```

#### 场景 B：共用 443 端口并挂载到子路径

前端静态资源可以使用相对路径，但页面 API 请求使用根路径 `/api/`，因此除了 `/reviewflow/` 页面代理外，还必须代理 `/api/`。在现有 443 `server` 块内加入以下 location，并按实际情况补充证书和公共代理设置：

```nginx
location = /reviewflow {
    return 301 /reviewflow/;
}

location ^~ /reviewflow/ {
    proxy_pass http://127.0.0.1:8613/;
    proxy_http_version 1.1;
    proxy_set_header Host $host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto https;
    proxy_set_header Upgrade $http_upgrade;
    proxy_set_header Connection "upgrade";
    proxy_read_timeout 600s;
}

location ^~ /api/ {
    proxy_pass http://127.0.0.1:8613;
    proxy_http_version 1.1;
    proxy_set_header Host $host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto https;
    proxy_set_header Upgrade $http_upgrade;
    proxy_set_header Connection "upgrade";
    proxy_read_timeout 600s;
    # 上传走 /api/：默认 1m 会把 >1MB 的正常上传拦成 413（应用层单文件上限 100MB）；
    # 任务包按整包 2GB 封顶，所以这里是 2048m
    client_max_body_size 2048m;
}

# 登录/注册限流（反代场景必须由 nginx 完成）：应用层按直连对端 IP 分桶，
# 反代后所有请求的对端都是 nginx 本机，应用层计数退化为单一共享桶。
# zone 声明放在 http{} 上下文（如 /etc/nginx/conf.d/rf_auth_limit.conf：
#   limit_req_zone $binary_remote_addr zone=rf_auth:10m rate=5r/m;
# ）。限流 location 用精确匹配只覆盖 login/register 两个写端点。
# R6-S1 修正：限流只覆盖登录/注册两个写端点（精确匹配）；会话恢复
# GET /api/auth/me 不限流（前端每次启动调用，限流会误伤多标签/刷新）。
location = /api/auth/login {
    limit_req zone=rf_auth burst=5 nodelay;
    limit_req_status 429;
    proxy_pass http://127.0.0.1:8613;
    proxy_http_version 1.1;
    proxy_set_header Host $host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto https;
    proxy_read_timeout 600s;
}
location = /api/auth/register {
    limit_req zone=rf_auth burst=5 nodelay;
    limit_req_status 429;
    proxy_pass http://127.0.0.1:8613;
    proxy_http_version 1.1;
    proxy_set_header Host $host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto https;
    proxy_read_timeout 600s;
}
```

注意两个 `proxy_pass` 的尾部不同：页面代理带 `/`，会移除 `/reviewflow/` 前缀；API 代理不带尾部 `/`，会保留完整 `/api/...` 路径。若其他应用也使用 `/api/`，确认具体 API 前缀不冲突；Nginx 会优先采用更长的匹配前缀。

检查并重新加载 Nginx：

```bash
sudo nginx -t && sudo systemctl reload nginx
```

还需在云防火墙/安全组放行所用 HTTPS 端口（场景 A 示例为 8443）。不要对公网开放应用的 8613 端口。

**上传与限流的安全说明（反向代理场景）**：

- **上传大小**：示例配置里是 `client_max_body_size 2048m`，与应用层的任务包上限
  （整包导出/导入 2 GB）对齐：导入一个任务包时，整个包是一个请求。应用层的其余
  上限不变（单文件 100MB；批量导入一次最多 20 个文件）。上限越大，代理层缓冲
  请求体可能占用的临时磁盘越多；多文件批量导入更稳妥的做法仍是分多次提交。
  应用层在解析请求体**之前**会按 Content-Length 预检，超限直接 413，
  不落入服务器临时盘；预检上限与各端点真实限制一致（均含余量）：单文件
  文本/PDF 导入 100MB、批量导入 20×100MB、合并/一致性/仲裁多文件端点
  9×100MB、trace 导入包 128MB、编码证据 10MB。缺 Content-Length 的
  multipart（chunked）、未认证的 multipart、以及重复 Content-Type/
  Content-Length 头的请求在解析前即被 411/401/400 拒绝；multipart 的
  boundary 缺失或不可解析同样直接 400（解析对齐 Starlette：重复参数取
  最后一个、引号去引号）。文件 part 数超过端点声明上限（如批量导入
  20 个）、字段 part 超过 16 个、或单个表单字段超过 1MB 的请求，同样
  在多余内容落盘/进内存前被截断（413）；无法分类的超长 part 头按
  「可能是文件 part」保守计数，宁可误拒畸形请求、不放过漏计。
  注意：贴着 2GB 上限的任务包，请求体比包本身多几百字节的表单开销；这样的包
  被代理层 413 时，把 `client_max_body_size` 再调大一点（如 `2100m`）。
- **登录/注册限流（应用层按 peer 分桶，反代后应由反代限流）**：应用层的
  限流按**直连对端 IP**分桶计数，且**完全忽略 `X-Forwarded-For`**（该头
  可被客户端伪造轮换，不可作为分桶依据）。因此经反向代理访问时，所有
  请求的对端都是反代机，应用层计数会退化成**单一共享桶**——限流必须
  由反代层按真实客户端 IP（`$binary_remote_addr`）完成，即上方两个示例
  配置中的 `limit_req` 块：`limit_req_zone` 声明放 `http{}` 上下文 +
  `location = /api/auth/login` 与 `location = /api/auth/register` 内
  `limit_req zone=rf_auth burst=5 nodelay` +
  `limit_req_status 429`（与应用层 429 语义对齐；nginx 的 429 不带应用层
  的 Retry-After 头，客户端按默认间隔重试即可）。直连部署（start.sh /
  桌面启动器）不受影响：官方启动器已显式 `proxy_headers=False`，uvicorn
  不会用可伪造的 XFF 改写对端地址，按对端 IP 分桶即按真实客户端 IP 分桶。
- **PDF 上传校验的边界**：应用层对 PDF 的 `%PDF-` 文件头与 pypdf 可解析性
  校验是**格式门槛，不是内容安全边界**——恶意构造的 PDF 内容本身仍可能
  利用阅读器漏洞。部署时应保持同源回放（本应用即是）、`X-Content-Type-
  Options: nosniff` 与 CSP（应用默认已加），不要把回放域名与站点主域混用。
- **找回密码（管理员协助重置码，不经邮件）**：`POST /api/auth/reset` 凭用户名
  +一次性重置码+新密码改密（码 15 分钟有效、一次性）。码由管理员在服务器上
  运行 `python build/scripts/reset_code.py <用户名>` 生成并打印到 stdout——请
  线下转交本人，勿经聊天/工单等留痕渠道；本通道与「系统不发邮件」承诺一致
  （任何找回流程都不会发出邮件）。改密后该用户全部「记住我」长时令牌即时失效。
- **日历订阅令牌视同密码（ICS query 令牌与反代日志脱敏）**：打卡提醒的
  ICS 订阅地址（`/api/tasks/{task_id}/screening/daily-status.ics?token=…`）
  把令牌明文放在 URL query 里，任何拿到该 URL 的人都能以对应成员身份
  读取其每日数字摘要——请把令牌当密码对待：不要粘贴到公开渠道/工单/聊天
  记录；令牌默认 365 天自动过期，泄露后可随时在任务页撤销并重新生成。
  同时注意 Nginx 访问日志默认记录完整 query（`$request` 含 `?token=…`），
  日志文件可能比令牌本身存活更久：反代层应做日志脱敏——例如用
  `map $request $request_scrubbed`（或对 `$args`）把 `token=…` 参数替换为
  `REDACTED` 后再写入 `log_format`，或对该路径使用不含 `$args`/
  `$query_string` 的日志格式；应用日志与错误日志同理。

**必查：反向代理的请求体上限和等待时间（上传导入能不能用，看这两项）**：

- **请求体上限 `client_max_body_size`**：不配的话 Nginx 默认只有 1 MB，超过 1 MB 的文献
  文件在代理层就被拒（413），根本到不了应用——页面提示「导入失败：请求失败（413）」，
  任务里什么也没有。按上面的示例配置设成 `2048m`（应用层自己有上限：单个文献文件
  100 MB、一次最多 20 个文件、任务包 2 GB），改完 `sudo nginx -t && sudo systemctl reload nginx`。
- **等待时间 `proxy_read_timeout`（和 `proxy_send_timeout`）**：不配的话 Nginx 默认 60 秒，
  应用超过 60 秒才回话的请求会被掐断。从这一版起，导入文献在文件传完的那一刻就回话
  （`202` 和一个任务号），解析、查重、写库在服务器后台做，页面隔不到半秒问一次进度
  （每次都是立刻回话的短请求）——大文件导入不再靠拉长这个上限。但仍然**必须**按示例
  配到 `600s`：浏览器里还缓存着旧页面的人、以及任务包导入导出这类本来就要等一会儿的
  请求，还是要等应用做完才回话，60 秒不够就会被掐断（表现为「导入失败」，而服务器上
  其实做完了）。升级后请让各位用户刷新一次页面（Ctrl+F5）。
- **导入没成的时候，页面上的那句话说明是哪一种失败**：
  - 太大：选文件时超过 100 MB 的那一个会标红、不上传（「超过单文件上限 100 MB」）；
    绕过这道检查的，服务器回「导入失败：文件超过大小上限（100 MB）。」。如果是代理层的
    上限太小，页面看到的是「导入失败：请求失败（413）」或「无法连接服务」——回头查
    `client_max_body_size`。
  - 格式不对：不是 RIS/CSV 文本，或者里面一条记录都认不出来——「导入失败：解析失败
    （文件名）：……」；里面是二进制内容会在收文件时被拒（415）。
  - 编码不对：不是 UTF-8 的文件（GBK、UTF-16 导出的）在收文件时就被拒（415），提示让
    用户另存为 UTF-8 再传。
  - 排队（不是失败）：服务器一次只做一个导入，后来的先显示「文件已收到，排队等待处理…」。
  - 目录变了：比对期间这个任务里又导入了别的文献——后台导入会按最新的目录重新比对一遍
    再写进去；再变才报「Catalogue changed during matching; retry the import.」，重新导入即可。
  - 服务器重启：导入没做完时服务器重启了——页面提示「服务器重启了，这次导入没有完成，
    请重新导入。」；写库是最后一步一个事务，不会留下半截文献。
  - 存储读不了：数据目录或磁盘出了问题——「导入失败：……」（503，可重试），看服务器日志。

### 6. 开启团队协作

1. 每位成员在服务器页面自行注册账户：用户名 3–64 个字符，密码至少 8 位。系统不会发送邮件邀请或代建账户。
2. 任务所有者登录并创建任务。
3. 所有者在任务协作设置中使用成员用户名发出邀请并分配角色：`coder` 提交获授权的编码；`reconciler` 读取全部编码、处理共识并冻结共识。
4. 成员的个人决定和操作轨迹按账户隔离；参与者可查看团队进度。

### 7. （可选）用显卡加速查重

导入文献时，查重会把每两篇没有 DOI 的文献的标题比一遍。没有 DOI 的文献到 5 万条时，这一步在处理器上要几分钟到二十多分钟；服务器有 NVIDIA 显卡时可以交给显卡算，结果完全相同（哪些是重复、先后顺序都一样），快几十倍。

- **什么时候值得装**：一次导入里没有 DOI 的文献在 5 万条以上才用得上，不到 5 万条自动用处理器。没有显卡的机器、苹果电脑自动用处理器，不用做任何事。
- **安装**（显卡计算库约 2–3 GB，不随安装包带，需要时才装进上面那个虚拟环境；显卡驱动要够新）：

```bash
.venv/bin/pip install torch --index-url https://download.pytorch.org/whl/cu128
```

- **确认它在用**（只读，不动数据）：

```bash
.venv/bin/python -c "from coscreen.dedup_gpu import status; print(status())"
```

  `card` 是 `True`、`reason` 是 `self check passed` 就能用；不能用时 `reason` 写着原因（库没装、没有可用的显卡、自检没通过）。本该用显卡却退回了处理器时（显存不够、中途出错、标题用词高度雷同），服务器日志里会有一行说明。
- **暂时不用**：启动命令里加 `REVIEWFLOW_FUZZY_SCAN_ON_GPU=off`。**卸载**：`.venv/bin/pip uninstall torch`。
- 每次服务器启动后第一次用显卡，会先花约 3 秒加载库并做一次自检（拿一份固定的小样本让显卡和处理器各算一遍，不一样就这次运行里不再用显卡）。
- 桌面版的安装包不带这个库，大小不变。打包好的桌面版用的是自带的运行环境，不会自己用上用户另装的库，所以这一项目前只在按本文部署的服务器上可用。

### 常见问题

- 找不到 `requirements.txt`：请使用 `build/requirements-app.txt`。
- 页面可以打开但功能异常：检查子路径部署是否同时代理 `/api/`。
- 无法邀请成员或看不到团队功能：确认进程由 `REVIEWFLOW_MODE=server` 启动，而不是桌面启动入口。桌面启动器现在会直接报错退出（返回码 2），不会切到桌面模式，也不会读取或改动你的数据目录。
- 服务器重启后服务没有运行：`nohup` 不会自启；生产环境请配置 systemd。
- 备份：保存整个数据目录（包括数据库、PDF、协作状态）；只备份表格不能完整恢复任务。

<a id="en"></a>
## English

This guide documents a team-collaboration deployment completed on Ubuntu 24.04. Ubuntu 20.04, 22.04, and 24.04 are listed as deployment targets; Python 3.12 is recommended. The host needs GitHub access, Nginx, at least 2 GB RAM, and 10 GB disk space. Check dependency compatibility for other OS or Python versions.

The commands use `/home/ubuntu` as an example; replace it with the actual account home and source location.

### 1. Install system packages and get the source

```bash
sudo apt-get update
sudo apt-get install -y python3-venv libcairo2 git
git clone https://github.com/RUCbookshelf/mubi-reviewflow.git
cd mubi-reviewflow
```

`libcairo2` is used for SVG rendering on Linux; without it, some graphic exports may fail.

To get the Chinese flow figure in PNG, PDF and Word exports, also install a Chinese font (for example `sudo apt-get install -y fonts-noto-cjk`); without one, the figure in those exports falls back to English, while the figure preview in the reconciliation block is not affected.

### 2. Create a virtual environment and install dependencies

```bash
python3 -m venv .venv
.venv/bin/pip install --upgrade pip
.venv/bin/pip install -r build/requirements-app.txt
```

The dependency file is `build/requirements-app.txt`; there is no root-level `requirements.txt`.

### 3. Prepare a persistent data directory

```bash
mkdir -p /home/ubuntu/reviewflow-data
```

Server mode requires an absolute `COBOOKSHELF_DATA_DIR`. Accounts, task databases, imported originals, PDFs, and screening decisions are stored there. Back up the entire directory regularly.

**Data-directory permission requirements (mandatory)**: the directory holds the account database `users.db` (bcrypt password hashes), the JWT signing key `.jwt_secret`, and per-task screening databases. On POSIX the app creates `.jwt_secret` with 0600 and tightens `users.db` to 0600 after creating it, but the **directory itself** must be protected by the deployer: the data directory must belong to the dedicated service account with mode 0700 (per-user; no read/write/list access for other users or groups) — otherwise other local accounts on the same host can bypass the app and read the key and database files directly (on Windows `.jwt_secret` has no app-level ACL protection, so NTFS directory ACLs granting only the service account are even more important):

```bash
sudo chown -R ubuntu:ubuntu /home/ubuntu/reviewflow-data
sudo chmod 700 /home/ubuntu/reviewflow-data
```

The same applies to backups, migrations, and archives of this directory: never widen the permissions and never copy it to shared locations readable by other accounts.

### 4. Start in server mode (required for team collaboration)

**Do not start the team server with `build/launcher.py`.** With `REVIEWFLOW_MODE=server` that entry point refuses to start (exit code 2) and tells you to use the server entry point; it does not read or modify your data directory, and it does not provide team invitations or shared-progress APIs. Start the complete API and frontend service directly through `build_app()`:

```bash
cd /home/ubuntu/mubi-reviewflow
REVIEWFLOW_MODE=server \
COBOOKSHELF_DATA_DIR=/home/ubuntu/reviewflow-data \
nohup .venv/bin/python -c "import sys; sys.path.insert(0, 'build'); from launcher import build_app; import uvicorn; uvicorn.run(build_app(), host='127.0.0.1', port=8613, log_level='warning', proxy_headers=False, workers=1)" \
> /home/ubuntu/reviewflow-data/server.out 2>&1 &
```

**Run one ReviewFlow backend process per data directory.** Use one Uvicorn worker and one service replica. Stop the existing process before an upgrade or manual restart.

`REVIEWFLOW_MODE=server` enables team collaboration. `build_app()` serves both API and frontend. The process listens only on `127.0.0.1:8613`; Nginx provides external HTTPS access. For production, manage the service with systemd for startup and crash recovery. The `nohup` command is for deployment verification and does not start automatically after reboot.

**Task package access.** By default, task owners can export handoff packages containing submitted decisions and evidence. Full backups also include every member’s private notes, marks, drafts and activity history. If required for recovery, set `REVIEWFLOW_ALLOW_FULL_BACKUP=on` in the service environment and restart the service. This applies to all tasks on the server. Each owner must still confirm the privacy notice before downloading a full backup. Remove the variable and restart the service to restore the default policy.

Verify the local service:

```bash
curl http://127.0.0.1:8613/api/health
```

### 5. Configure an Nginx HTTPS reverse proxy

#### Option A: a dedicated port (recommended)

Replace the hostname and certificate paths with your values:

```nginx
server {
    listen 8443 ssl;
    server_name your-domain.example;
    ssl_certificate     /path/to/fullchain.pem;
    ssl_certificate_key /path/to/privkey.pem;
    ssl_protocols TLSv1.2 TLSv1.3;
    # Uploads: nginx defaults to a 1m body limit, which breaks normal >1MB
    # uploads (PDF full text etc.; the app allows 100MB per file).
    # Task packages (whole-package export/import) are capped at 2GB by the app, hence 2048m.
    client_max_body_size 2048m;

    # Login/register rate limiting MUST be done at nginx when proxied (see the
    # notes below): the app rate-limits by direct peer IP, and behind a proxy
    # every request peers with nginx itself. The zone declaration belongs in
    # the http{} context (e.g. a new /etc/nginx/conf.d/rf_auth_limit.conf
    # containing exactly one line:
    #   limit_req_zone $binary_remote_addr zone=rf_auth:10m rate=5r/m;
    # ); only the limit_req reference lives in the server block.
    # R6-S1 修正：限流只覆盖登录/注册（写操作、有口令猜解面）；会话恢复
    # GET /api/auth/me（前端每次启动调用）不得限流——此前 ^~ /api/auth/
    # 前缀把 /me 也计入，多标签/频繁刷新的第 6 个请求被 nginx 429，
    # 合法会话无法恢复。
    location = /api/auth/login {
        limit_req zone=rf_auth burst=5 nodelay;
        limit_req_status 429;
        proxy_pass http://127.0.0.1:8613;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto https;
        proxy_read_timeout 600s;
    }
    location = /api/auth/register {
        limit_req zone=rf_auth burst=5 nodelay;
        limit_req_status 429;
        proxy_pass http://127.0.0.1:8613;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto https;
        proxy_read_timeout 600s;
    }

    location / {
        proxy_pass http://127.0.0.1:8613;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto https;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection "upgrade";
        proxy_read_timeout 600s;
    }
}
```

#### Option B: share port 443 under a path

The frontend uses relative static-resource paths, but API calls use the root path `/api/`. Therefore, proxy both `/reviewflow/` and `/api/` inside the existing HTTPS `server` block:

```nginx
location = /reviewflow { return 301 /reviewflow/; }

location ^~ /reviewflow/ {
    proxy_pass http://127.0.0.1:8613/;
    proxy_http_version 1.1;
    proxy_set_header Host $host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto https;
    proxy_set_header Upgrade $http_upgrade;
    proxy_set_header Connection "upgrade";
    proxy_read_timeout 600s;
}

location ^~ /api/ {
    proxy_pass http://127.0.0.1:8613;
    proxy_http_version 1.1;
    proxy_set_header Host $host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto https;
    proxy_set_header Upgrade $http_upgrade;
    proxy_set_header Connection "upgrade";
    proxy_read_timeout 600s;
    # Uploads go through /api/: the default 1m limit would 413 any >1MB
    # upload (the app allows 100MB per file). Task packages are capped at
    # 2GB as a whole, hence 2048m.
    client_max_body_size 2048m;
}

# Login/register rate limiting must be done at nginx when proxied: the app
# rate-limits by direct peer IP, which degenerates to one shared bucket behind
# a proxy. Put the zone declaration in the http{} context (e.g.
# /etc/nginx/conf.d/rf_auth_limit.conf:
#   limit_req_zone $binary_remote_addr zone=rf_auth:10m rate=5r/m;
# ). This longer prefix wins over /api/ for auth paths only.
# R6-S1 修正：限流只覆盖登录/注册两个写端点（精确匹配）；会话恢复
# GET /api/auth/me 不限流（前端每次启动调用，限流会误伤多标签/刷新）。
location = /api/auth/login {
    limit_req zone=rf_auth burst=5 nodelay;
    limit_req_status 429;
    proxy_pass http://127.0.0.1:8613;
    proxy_http_version 1.1;
    proxy_set_header Host $host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto https;
    proxy_read_timeout 600s;
}
location = /api/auth/register {
    limit_req zone=rf_auth burst=5 nodelay;
    limit_req_status 429;
    proxy_pass http://127.0.0.1:8613;
    proxy_http_version 1.1;
    proxy_set_header Host $host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto https;
    proxy_read_timeout 600s;
}
```

The page `proxy_pass` ends with `/`, removing the `/reviewflow/` prefix; the API target has no trailing slash, preserving `/api/...`. If another app also uses `/api/`, check for route conflicts. Nginx selects the more specific longer prefix.

Validate and reload Nginx with `sudo nginx -t && sudo systemctl reload nginx`. Open the chosen HTTPS port in the cloud firewall/security group (8443 in Option A). Do not expose port 8613 publicly.

**Upload and rate-limit notes (reverse-proxy deployments):**

- **Upload size**: the example configs set `client_max_body_size 2048m`, which matches the app-level cap on task packages (whole-package export/import: 2 GB — importing a task package sends the whole package as one request). The other app-level caps are unchanged (100MB per file; at most 20 files per batch-import request). The higher the limit, the more temp disk nginx may use to buffer request bodies; splitting large multi-file batches is still the safer practice. The app itself pre-checks Content-Length *before* parsing the body and rejects oversized requests with 413 immediately; the pre-check caps mirror each endpoint's real limit (with slack): 100MB single-file text/PDF imports, 20×100MB batch import, 9×100MB for the multi-file merge/agreement/arbitration endpoints, 128MB trace packages, 10MB coding evidence. Multipart requests without Content-Length (chunked), unauthenticated multipart requests, and requests with duplicate Content-Type/Content-Length headers are rejected with 411/401/400 before parsing; a multipart request whose boundary is missing or unparseable is likewise rejected with 400 immediately (boundary parsing matches Starlette: the last duplicate parameter wins, quoted values are unquoted). Requests whose file-part count exceeds the endpoint's declared maximum (e.g. 20 for batch import), whose field parts exceed 16, or whose single form field exceeds 1MB are cut off before the excess parts touch the disk or memory (413); an unclassifiable oversized part header is conservatively counted as a file part — malformed requests are rejected rather than under-counted. Note: a task package close to the 2 GB cap makes a request body slightly larger than the package (a few hundred bytes of form overhead); if the proxy answers 413 for such a package, raise `client_max_body_size` a little (e.g. `2100m`).
- **Login/register rate limiting (the app buckets by direct peer IP; behind a proxy the proxy must do the limiting)**: the app rate-limits by *direct peer IP* and **completely ignores `X-Forwarded-For`** (it is client-forgeable and cannot be trusted as a bucketing key). Behind a reverse proxy every request peers with the proxy, so app-level limiting degenerates to one shared bucket — throttling must be done at the proxy by real client IP (`$binary_remote_addr`), exactly the `limit_req` blocks in the two example configs above: the `limit_req_zone` declaration in the `http{}` context plus `limit_req zone=rf_auth burst=5 nodelay;` and `limit_req_status 429;` inside the exact-match `location = /api/auth/login` / `location = /api/auth/register` blocks (429 aligns with the app's own semantics; nginx's 429 carries no Retry-After, clients retry at their default interval). Direct deployments (start.sh / the desktop launcher) are unaffected: they pass `proxy_headers=False` explicitly, so uvicorn never rewrites the peer address from a forgeable XFF, and peer-IP bucketing equals real-client-IP bucketing.
- **PDF upload checks are a format gate, not a content-security boundary**: the `%PDF-` header and pypdf parseability checks reject malformed files, but a maliciously crafted PDF could still exploit reader bugs. Keep same-origin playback (the default), `X-Content-Type-Options: nosniff` and CSP (enabled by default); do not mix the playback origin with your main site domain.
- **Password recovery (admin-assisted reset code, no email)**: `POST /api/auth/reset` takes username + one-time reset code + new password (code valid for 15 minutes, single use). An administrator generates the code on the server with `python build/scripts/reset_code.py <username>` (printed to stdout) and hands it to the account owner out-of-band — never through chat or ticket channels; this channel is consistent with the "no email is ever sent" promise. After a successful reset, all of that user's remember-me long-lived tokens are revoked immediately.
- **Treat calendar-subscription tokens as passwords (ICS query tokens; sanitize proxy logs)**: the daily-nudge ICS subscription URL (`/api/tasks/{task_id}/screening/daily-status.ics?token=…`) carries the token in plaintext in the URL query, and anyone holding that URL can read the member's daily numeric digest as that member. Treat tokens like passwords: never paste them into public channels, tickets, or chat logs; tokens expire automatically after 365 days by default, and after a leak they can be revoked and regenerated from the task page at any time. Also note that Nginx access logs record the full query by default (`$request` includes `?token=…`), and log files may outlive the token itself: sanitize logs at the proxy — e.g. use a `map $request $request_scrubbed` (or on `$args`) that replaces the `token=…` parameter with `REDACTED` before it reaches your `log_format`, or use a log format for this path that omits `$args`/`$query_string`; the same applies to app and error logs.

**Must check: the request-body limit and the waiting time of the reverse proxy (whether uploads and imports work at all depends on these two)**:

- **Request-body limit `client_max_body_size`**: without it Nginx allows only 1 MB by default, so any reference file above 1 MB is refused by the proxy (413) and never reaches the app — the page says "Import failed: request failed (413)" and the task stays empty. Set it to `2048m` as in the example configs above (the app keeps its own caps: 100 MB per reference file, at most 20 files per request, 2 GB for a task package), then run `sudo nginx -t && sudo systemctl reload nginx`.
- **Waiting time `proxy_read_timeout` (and `proxy_send_timeout`)**: without it Nginx waits only 60 seconds by default, and any request the app answers later is cut off. From this version on, importing references answers the moment the file has arrived (`202` and a job number); parsing, matching and writing run behind on the server and the page asks for the progress several times a second (each a short request answered at once) — large imports no longer depend on stretching this limit. It is still **mandatory** to set it to `600s` as in the examples: people whose browser still caches the old page, and requests that wait by nature (importing or exporting a task package), only get an answer when the app has finished, and 60 seconds is not enough (it looks like "import failed" while the server did finish the work). After upgrading, ask your users to reload the page once (Ctrl+F5).
- **When an import does not work, the sentence on the page says which kind of failure it is**:
  - Too large: a file above 100 MB is marked and not uploaded when it is chosen ("Over the 100 MB single-file limit"); one that slips past that check is answered by the server with "Import failed: 文件超过大小上限（100 MB）。". If the proxy's limit is too small, the page shows "Import failed: request failed (413)" or the "cannot reach the service" notice — check `client_max_body_size`.
  - Wrong format: not RIS/CSV text, or not one record could be recognised — "Import failed: 解析失败（<file name>）: …"; binary content is refused while the file is taken in (415).
  - Wrong encoding: a file that is not UTF-8 (exported as GBK or UTF-16) is refused while it is taken in (415), and the notice asks for it to be saved as UTF-8 and uploaded again.
  - Queued (not a failure): the server runs one import at a time; a later one shows "Files received; waiting in line…" first.
  - The library changed: other references were imported into the task while matching — a background import matches once more against the latest library and then writes; only if it changes again does it report "Catalogue changed during matching; retry the import."; import again.
  - Server restarted: the server was restarted before the import had finished — the page says "The server was restarted, so this import did not finish. Please import the file again."; writing is one transaction at the very end, so no half-imported records are left behind.
  - Storage unreadable: the data directory or the disk is in trouble — "Import failed: …" (503, retryable); see the server log.

### 6. Enable team collaboration

1. Each member registers on the server (username: 3–64 characters; password: at least 8 characters). The system does not send email invitations or create accounts for members.
2. The task owner signs in and creates a task.
3. In task collaboration settings, the owner invites members by server username and assigns roles: `coder` submits authorized coding; `reconciler` reads all coding, handles consensus, and freezes it.
4. Personal decisions and activity traces are isolated by account; participants can view team progress.

### 7. (Optional) Speed up the duplicate check with a graphics card

When references are imported, the duplicate check compares the titles of every pair of references without a DOI. From 50,000 such references upwards this step takes minutes to more than twenty minutes on the processor; on a server with an NVIDIA graphics card it can be done on the card instead. The result is exactly the same (the same duplicates, in the same order), usually tens of times faster.

- **When it is worth installing**: only when an import has 50,000 or more references without a DOI; below that the processor is used automatically. Machines without a graphics card and Apple computers always use the processor; there is nothing to do there.
- **Install** (the graphics library is about 2–3 GB; it does not ship with the installer and goes into the virtual environment above only when wanted; the graphics driver must be recent enough):

```bash
.venv/bin/pip install torch --index-url https://download.pytorch.org/whl/cu128
```

- **Confirm that it is in use** (read-only, touches no data):

```bash
.venv/bin/python -c "from coscreen.dedup_gpu import status; print(status())"
```

  It can be used when `card` is `True` and `reason` is `self check passed`; otherwise `reason` says why (library not installed, no usable card, self check failed). When a pass that could have used the card fell back to the processor (not enough memory on the card, an error, titles built from the same few words), the server log has one line saying so.
- **Turn it off for a while**: add `REVIEWFLOW_FUZZY_SCAN_ON_GPU=off` to the start command. **Uninstall**: `.venv/bin/pip uninstall torch`.
- The first time the card is used after each server start, about 3 seconds go to loading the library and to a self check (a fixed small sample is computed on the card and on the processor; if the answers differ, the card is not used for the rest of that run).
- The desktop installer does not include the library and keeps its size. The packaged desktop app runs on its own bundled environment and does not pick up a library installed beside it, so for now this is available only on a server deployed as described here.

### Troubleshooting

- Missing `requirements.txt`: use `build/requirements-app.txt`.
- Page loads but features fail: for path deployment, verify the `/api/` proxy.
- Cannot invite members or see team features: confirm the process was started with `REVIEWFLOW_MODE=server` rather than the desktop launcher. The desktop launcher now refuses to start (exit code 2) instead of forcing desktop mode, and it neither reads nor modifies your data directory.
- Service is down after reboot: `nohup` does not enable startup; configure systemd for production.
- Backups: copy the entire data directory, including database, PDFs, and collaboration state. A spreadsheet-only backup cannot restore a complete task.

<a id="fr"></a>
## Français

Ce guide décrit un déploiement du mode équipe réalisé sur Ubuntu 24.04. Ubuntu 20.04/22.04/24.04 sont indiqués comme cibles ; Python 3.12 est recommandé. Prévoyez l’accès à GitHub, Nginx, au moins 2 Go de RAM et 10 Go de disque. Vérifiez la compatibilité des dépendances sur les autres versions.

Les commandes utilisent `/home/ubuntu` comme exemple ; remplacez ce chemin par le compte et l’emplacement réels.

### Installation et données

```bash
sudo apt-get update
sudo apt-get install -y python3-venv libcairo2 git
git clone https://github.com/RUCbookshelf/mubi-reviewflow.git
cd mubi-reviewflow
python3 -m venv .venv
.venv/bin/pip install --upgrade pip
.venv/bin/pip install -r build/requirements-app.txt
mkdir -p /home/ubuntu/reviewflow-data
```

`libcairo2` sert au rendu SVG sous Linux. Le fichier de dépendances est `build/requirements-app.txt` (pas de `requirements.txt` à la racine). `COBOOKSHELF_DATA_DIR` doit être un chemin absolu ; sauvegardez tout ce répertoire, qui contient comptes, tâches, imports, PDF et décisions.

Pour obtenir le diagramme de flux en chinois dans les exports PNG, PDF et Word, installez aussi une police chinoise (par exemple `sudo apt-get install -y fonts-noto-cjk`) ; à défaut, le diagramme de ces exports repasse en anglais, l'aperçu du diagramme dans la zone de réciliation n'est pas concerné.

### Accélérer la déduplication avec la carte graphique (facultatif)

À l'import, la déduplication compare les titres de chaque paire de références sans DOI. À partir de 50 000 références sans DOI, cette étape prend de quelques minutes à plus de vingt minutes sur le processeur ; sur un serveur équipé d'une carte graphique NVIDIA, elle peut être faite par la carte, avec exactement le même résultat (mêmes doublons, même ordre), des dizaines de fois plus vite.

- **Quand l'installer** : seulement si un import contient 50 000 références ou plus sans DOI ; en dessous, le processeur est utilisé automatiquement. Les machines sans carte graphique et les ordinateurs Apple utilisent toujours le processeur.
- **Installer** (la bibliothèque pèse environ 2–3 Go ; elle n'est pas livrée avec l'installeur et va dans l'environnement virtuel ci-dessus, seulement si besoin ; le pilote graphique doit être assez récent) :

```bash
.venv/bin/pip install torch --index-url https://download.pytorch.org/whl/cu128
```

- **Vérifier qu'elle est utilisée** (lecture seule, ne touche à aucune donnée) :

```bash
.venv/bin/python -c "from coscreen.dedup_gpu import status; print(status())"
```

  Utilisable si `card` vaut `True` et `reason` vaut `self check passed` ; sinon `reason` indique pourquoi. Si un passage qui pouvait utiliser la carte est revenu au processeur (mémoire insuffisante, erreur, titres faits des mêmes mots), le journal du serveur contient une ligne qui le dit.
- **Désactiver temporairement** : ajouter `REVIEWFLOW_FUZZY_SCAN_ON_GPU=off` à la commande de démarrage. **Désinstaller** : `.venv/bin/pip uninstall torch`.
- À la première utilisation après chaque démarrage du serveur, environ 3 secondes servent à charger la bibliothèque et à un autocontrôle (un petit échantillon fixe est calculé sur la carte et sur le processeur ; en cas de différence, la carte n'est plus utilisée pendant cette exécution).
- L'installeur de bureau n'inclut pas la bibliothèque et garde sa taille. L'application de bureau empaquetée fonctionne avec son propre environnement et ne reprend pas une bibliothèque installée à côté, donc c'est pour l'instant disponible uniquement sur un serveur déployé comme décrit ici.

### Démarrer le mode serveur

N’utilisez pas `build/launcher.py` pour un serveur d’équipe : il force le mode bureau et désactive les invitations et la progression partagée. Lancez directement `build_app()` :

```bash
cd /home/ubuntu/mubi-reviewflow
REVIEWFLOW_MODE=server \
COBOOKSHELF_DATA_DIR=/home/ubuntu/reviewflow-data \
nohup .venv/bin/python -c "import sys; sys.path.insert(0, 'build'); from launcher import build_app; import uvicorn; uvicorn.run(build_app(), host='127.0.0.1', port=8613, log_level='warning', proxy_headers=False, workers=1)" \
> /home/ubuntu/reviewflow-data/server.out 2>&1 &
curl http://127.0.0.1:8613/api/health
```

**Exécutez un seul processus serveur ReviewFlow par répertoire de données.** Utilisez un seul worker Uvicorn et une seule réplique. Arrêtez le processus existant avant une mise à niveau ou un redémarrage manuel.

Le service écoute uniquement sur `127.0.0.1:8613`; Nginx assure l’accès HTTPS. `nohup` ne redémarre pas au démarrage de la machine : utilisez systemd en production.

### Proxy HTTPS et équipe

Option recommandée : port indépendant 8443, proxy vers `http://127.0.0.1:8613`, avec certificats TLS, HTTP/1.1, en-têtes `Host`, `X-Real-IP`, `X-Forwarded-*`, `Upgrade` et délai 600 s. Testez et rechargez avec `sudo nginx -t && sudo systemctl reload nginx`, puis ouvrez le port HTTPS dans le pare-feu cloud. Pour un sous-chemin `/reviewflow/` sur 443, ajoutez une redirection `/reviewflow` vers `/reviewflow/`, un proxy de `/reviewflow/` vers `http://127.0.0.1:8613/` (barre finale) **et** un proxy `/api/` vers `http://127.0.0.1:8613` (sans barre finale). Les API utilisent le préfixe absolu `/api/` ; vérifiez les conflits avec d’autres applications.

Chaque membre s’inscrit sur le serveur (nom d’utilisateur 3–64 caractères, mot de passe ≥8), puis le propriétaire crée la tâche et invite les membres par nom d’utilisateur. `coder` soumet les codages autorisés ; `reconciler` lit tous les codages, traite et fige le consensus. Les décisions personnelles restent isolées. Pour les sauvegardes, conserver le répertoire entier ; pour les problèmes, vérifier le mode serveur, le proxy `/api/` et l’absence de systemd.

**À vérifier (importation de références) : la limite du corps de requête et le délai d'attente du proxy inverse.** Sans `client_max_body_size`, Nginx n'accepte que 1 Mo par défaut et tout fichier plus volumineux est refusé (413) avant d'atteindre l'application ; mettez `2048m` comme dans les exemples. Sans `proxy_read_timeout` (et `proxy_send_timeout`), Nginx coupe au bout de 60 secondes toute réponse qui tarde. Depuis cette version, l'importation répond dès que le fichier est reçu (`202` et un numéro de tâche) ; l'analyse, la comparaison et l'écriture se font en arrière-plan sur le serveur et la page demande la progression. Le délai de `600s` reste **obligatoire**, pour les anciennes pages encore en cache dans les navigateurs et pour l'import/export de paquets de tâches. Après la mise à niveau, demandez à chacun de recharger la page (Ctrl+F5). Quand un import échoue, la phrase affichée dit de quel genre d'échec il s'agit : fichier trop volumineux, format non reconnu, encodage non UTF-8 (enregistrer en UTF-8 et réessayer), bibliothèque modifiée pendant la comparaison (réessayer l'import), serveur redémarré avant la fin (réimporter ; rien n'est écrit à moitié) ou stockage illisible (voir le journal du serveur). « Fichiers reçus ; en attente… » n'est pas une erreur : le serveur traite un import à la fois.

<a id="ru"></a>
## Русский

Руководство основано на развёртывании командного режима в Ubuntu 24.04. Целевые версии Ubuntu: 20.04/22.04/24.04; рекомендуется Python 3.12. Нужны доступ к GitHub, Nginx, не менее 2 ГБ ОЗУ и 10 ГБ диска. Для других версий проверьте совместимость зависимостей.

В командах используется пример `/home/ubuntu`; замените его фактическим домашним каталогом и путём к исходному коду.

### Установка и данные

```bash
sudo apt-get update
sudo apt-get install -y python3-venv libcairo2 git
git clone https://github.com/RUCbookshelf/mubi-reviewflow.git
cd mubi-reviewflow
python3 -m venv .venv
.venv/bin/pip install --upgrade pip
.venv/bin/pip install -r build/requirements-app.txt
mkdir -p /home/ubuntu/reviewflow-data
```

`libcairo2` нужен для SVG в Linux. Файл зависимостей — `build/requirements-app.txt`, а не корневой `requirements.txt`. `COBOOKSHELF_DATA_DIR` должен быть абсолютным путём. Регулярно копируйте весь каталог данных с аккаунтами, БД, оригиналами, PDF и решениями.

Чтобы блок-схема на китайском появлялась в экспорте PNG, PDF и Word, установите ещё китайский шрифт (например, `sudo apt-get install -y fonts-noto-cjk`); без него схема в этих экспортах будет на английском, а схема в области выверки не затрагивается.

### Ускорение проверки дубликатов на видеокарте (необязательно)

При импорте литературы проверка дубликатов попарно сравнивает названия всех записей без DOI. Начиная с 50 000 таких записей этот шаг на процессоре занимает от нескольких минут до более чем двадцати; на сервере с видеокартой NVIDIA его можно выполнить на видеокарте с точно тем же результатом (те же дубликаты, в том же порядке), обычно в десятки раз быстрее.

- **Когда стоит устанавливать**: только если в импорте 50 000 записей без DOI или больше; при меньшем числе автоматически используется процессор. Машины без видеокарты и компьютеры Apple всегда работают на процессоре.
- **Установка** (библиотека весит около 2–3 ГБ; она не входит в установщик и ставится в приведённое выше виртуальное окружение только при необходимости; драйвер видеокарты должен быть достаточно свежим):

```bash
.venv/bin/pip install torch --index-url https://download.pytorch.org/whl/cu128
```

- **Проверить, что она используется** (только чтение, данные не затрагиваются):

```bash
.venv/bin/python -c "from coscreen.dedup_gpu import status; print(status())"
```

  Используется, если `card` равно `True`, а `reason` — `self check passed`; иначе `reason` объясняет причину. Если проход, который мог идти на видеокарте, вернулся на процессор (не хватает видеопамяти, ошибка, названия из одних и тех же слов), в журнале сервера будет одна строка об этом.
- **Временно отключить**: добавьте `REVIEWFLOW_FUZZY_SCAN_ON_GPU=off` в команду запуска. **Удалить**: `.venv/bin/pip uninstall torch`.
- При первом использовании после каждого запуска сервера около 3 секунд уходит на загрузку библиотеки и самопроверку (фиксированный небольшой пример считается на видеокарте и на процессоре; при расхождении видеокарта в этом запуске больше не используется).
- Установщик настольной версии не содержит эту библиотеку и не увеличивается. Упакованное настольное приложение работает в собственном окружении и не подхватывает библиотеку, установленную рядом, поэтому пока это доступно только на сервере, развёрнутом как описано здесь.

### Запуск сервера команды

Не используйте `build/launcher.py`: он принудительно включает настольный режим без командных приглашений и общего прогресса. Запустите `build_app()` напрямую:

```bash
cd /home/ubuntu/mubi-reviewflow
REVIEWFLOW_MODE=server \
COBOOKSHELF_DATA_DIR=/home/ubuntu/reviewflow-data \
nohup .venv/bin/python -c "import sys; sys.path.insert(0, 'build'); from launcher import build_app; import uvicorn; uvicorn.run(build_app(), host='127.0.0.1', port=8613, log_level='warning', proxy_headers=False, workers=1)" \
> /home/ubuntu/reviewflow-data/server.out 2>&1 &
curl http://127.0.0.1:8613/api/health
```

**Запускайте один серверный процесс ReviewFlow на каталог данных.** Используйте один worker Uvicorn и одну реплику. Перед обновлением или ручным перезапуском остановите текущий процесс.

Сервис слушает только `127.0.0.1:8613`; внешний HTTPS обеспечивает Nginx. `nohup` не запускает службу после перезагрузки — для production используйте systemd.

### HTTPS-прокси и команда

Рекомендуется отдельный порт 8443: настройте TLS-сертификаты и проксирование на `http://127.0.0.1:8613` с HTTP/1.1, заголовками Host, IP, Forwarded, Upgrade и тайм-аутом 600 с. Для общего порта 443 и пути `/reviewflow/` настройте редирект без слеша, прокси страницы на адрес с завершающим `/` и отдельный `/api/` прокси на адрес без завершающего `/`. Это важно: фронтенд вызывает абсолютный `/api/`. Не допускайте конфликтов префиксов других приложений. Проверьте и перезагрузите Nginx командой `sudo nginx -t && sudo systemctl reload nginx`; откройте HTTPS-порт в облачном брандмауэре, но не публикуйте 8613.

Каждый участник регистрируется на сервере (имя 3–64 символа, пароль от 8), владелец создаёт задачу и приглашает по имени пользователя. `coder` отправляет разрешённое кодирование; `reconciler` читает кодирование, ведёт и фиксирует консенсус. Личные решения изолированы. При сбоях проверьте абсолютный каталог данных, `REVIEWFLOW_MODE=server`, прокси `/api/` и systemd; резервируйте весь каталог.

**Обязательно проверьте (импорт литературы): лимит тела запроса и время ожидания обратного прокси.** Без `client_max_body_size` Nginx по умолчанию принимает только 1 МБ, и любой файл больше отклоняется (413), не дойдя до приложения; поставьте `2048m`, как в примерах. Без `proxy_read_timeout` (и `proxy_send_timeout`) Nginx обрывает через 60 секунд любой запаздывающий ответ. Начиная с этой версии импорт отвечает сразу после получения файла (`202` и номер задания); разбор, сравнение и запись идут в фоне на сервере, а страница запрашивает ход выполнения. `600s` всё равно **обязательны** — для старых страниц, оставшихся в кэше браузеров, и для импорта/экспорта пакетов задач. После обновления попросите всех перезагрузить страницу (Ctrl+F5). Если импорт не удался, фраза на странице показывает, какая это неудача: файл слишком велик, формат не распознан, кодировка не UTF-8 (сохраните в UTF-8 и повторите), каталог изменился во время сравнения (повторите импорт), сервер был перезапущен до конца (импортируйте заново; половинчатой записи не остаётся) или хранилище не читается (см. журнал сервера). «Файлы получены; ожидание в очереди…» — не ошибка: сервер выполняет один импорт за раз.

<a id="es"></a>
## Español

Esta guía se basa en un despliegue de colaboración en Ubuntu 24.04. Ubuntu 20.04/22.04/24.04 son los destinos indicados; se recomienda Python 3.12. Se necesita acceso a GitHub, Nginx, al menos 2 GB de RAM y 10 GB de disco. Compruebe compatibilidad en otras versiones.

Las rutas usan `/home/ubuntu` como ejemplo; sustitúyalo por la cuenta y ubicación reales.

### Instalación y datos

```bash
sudo apt-get update
sudo apt-get install -y python3-venv libcairo2 git
git clone https://github.com/RUCbookshelf/mubi-reviewflow.git
cd mubi-reviewflow
python3 -m venv .venv
.venv/bin/pip install --upgrade pip
.venv/bin/pip install -r build/requirements-app.txt
mkdir -p /home/ubuntu/reviewflow-data
```

`libcairo2` permite renderizar SVG en Linux. El archivo de dependencias es `build/requirements-app.txt`. `COBOOKSHELF_DATA_DIR` debe ser una ruta absoluta. Haga copias periódicas del directorio completo, que contiene cuentas, base de datos, originales, PDF y decisiones.

Para obtener el diagrama de flujo en chino en las exportaciones PNG, PDF y Word, instale también una fuente china (por ejemplo, `sudo apt-get install -y fonts-noto-cjk`); sin ella, el diagrama de esas exportaciones vuelve al inglés, y el diagrama que se muestra en el bloque de conciliación no se ve afectado.

### Acelerar la deduplicación con la tarjeta gráfica (opcional)

Al importar referencias, la deduplicación compara los títulos de cada par de referencias sin DOI. A partir de 50 000 referencias sin DOI, este paso tarda de unos minutos a más de veinte minutos en el procesador; en un servidor con una tarjeta gráfica NVIDIA puede hacerse en la tarjeta con exactamente el mismo resultado (los mismos duplicados, en el mismo orden), decenas de veces más rápido.

- **Cuándo conviene instalarla**: solo si una importación tiene 50 000 referencias sin DOI o más; por debajo se usa el procesador automáticamente. Los equipos sin tarjeta gráfica y los ordenadores Apple siempre usan el procesador.
- **Instalar** (la biblioteca ocupa unos 2–3 GB; no viene con el instalador y se instala en el entorno virtual anterior solo si hace falta; el controlador gráfico debe ser suficientemente reciente):

```bash
.venv/bin/pip install torch --index-url https://download.pytorch.org/whl/cu128
```

- **Confirmar que se usa** (solo lectura, no toca ningún dato):

```bash
.venv/bin/python -c "from coscreen.dedup_gpu import status; print(status())"
```

  Se puede usar si `card` es `True` y `reason` es `self check passed`; si no, `reason` indica el motivo. Si un paso que podía usar la tarjeta volvió al procesador (memoria insuficiente, error, títulos hechos con las mismas palabras), el registro del servidor tiene una línea que lo dice.
- **Desactivarla temporalmente**: añada `REVIEWFLOW_FUZZY_SCAN_ON_GPU=off` al comando de inicio. **Desinstalar**: `.venv/bin/pip uninstall torch`.
- La primera vez que se usa la tarjeta tras cada arranque del servidor, unos 3 segundos van en cargar la biblioteca y en una autocomprobación (una muestra pequeña fija se calcula en la tarjeta y en el procesador; si difieren, la tarjeta no se usa durante esa ejecución).
- El instalador de escritorio no incluye la biblioteca y no aumenta de tamaño. La aplicación de escritorio empaquetada funciona con su propio entorno y no recoge una biblioteca instalada aparte, así que por ahora solo está disponible en un servidor desplegado como se describe aquí.

### Iniciar el modo servidor

No use `build/launcher.py` para el servidor de equipo: fuerza el modo escritorio y desactiva invitaciones y progreso compartido. Inicie directamente `build_app()`:

```bash
cd /home/ubuntu/mubi-reviewflow
REVIEWFLOW_MODE=server \
COBOOKSHELF_DATA_DIR=/home/ubuntu/reviewflow-data \
nohup .venv/bin/python -c "import sys; sys.path.insert(0, 'build'); from launcher import build_app; import uvicorn; uvicorn.run(build_app(), host='127.0.0.1', port=8613, log_level='warning', proxy_headers=False, workers=1)" \
> /home/ubuntu/reviewflow-data/server.out 2>&1 &
curl http://127.0.0.1:8613/api/health
```

**Ejecute un solo proceso de servidor de ReviewFlow por directorio de datos.** Use un único worker de Uvicorn y una sola réplica. Detenga el proceso existente antes de actualizar o reiniciar manualmente.

Escucha solo en `127.0.0.1:8613`; Nginx ofrece HTTPS. `nohup` no inicia el servicio al reiniciar: use systemd en producción.

### Nginx y colaboración

Se recomienda un puerto HTTPS independiente, por ejemplo 8443, con certificados y proxy a `http://127.0.0.1:8613`, HTTP/1.1, encabezados Host/IP/Forwarded/Upgrade y timeout de 600 s. Para compartir 443 bajo `/reviewflow/`, configure la redirección `/reviewflow` y dos proxies: página hacia `http://127.0.0.1:8613/` (con barra final) y `/api/` hacia `http://127.0.0.1:8613` (sin barra final). La interfaz llama a `/api/` desde la raíz; compruebe conflictos con otras aplicaciones. Valide y recargue Nginx con `sudo nginx -t && sudo systemctl reload nginx`, abra el puerto HTTPS en el cortafuegos y no exponga 8613.

Cada miembro se registra en el servidor (usuario de 3–64 caracteres y contraseña de al menos 8); el propietario crea la tarea e invita por nombre de usuario. `coder` envía codificación autorizada y `reconciler` revisa toda la codificación, gestiona y congela el consenso. Las decisiones personales están aisladas. En caso de problemas, revise modo servidor, proxy `/api/`, rutas absolutas y systemd; respalde el directorio completo.

**Comprobación obligatoria (importación de referencias): el límite del cuerpo de la petición y el tiempo de espera del proxy inverso.** Sin `client_max_body_size`, Nginx solo admite 1 MB por defecto y cualquier archivo mayor se rechaza (413) antes de llegar a la aplicación; ajústelo a `2048m` como en los ejemplos. Sin `proxy_read_timeout` (y `proxy_send_timeout`), Nginx corta a los 60 segundos cualquier respuesta que tarde. Desde esta versión la importación responde en cuanto recibe el archivo (`202` y un número de tarea); el análisis, la comparación y la escritura se hacen en segundo plano en el servidor y la página consulta el progreso. `600s` sigue siendo **obligatorio**, para las páginas antiguas que queden en la caché de los navegadores y para importar/exportar paquetes de tareas. Tras actualizar, pida a todos que recarguen la página (Ctrl+F5). Si una importación falla, la frase de la página indica de qué fallo se trata: archivo demasiado grande, formato no reconocido, codificación no UTF-8 (guárdelo como UTF-8 y repita), catálogo modificado durante la comparación (repita la importación), servidor reiniciado antes de terminar (vuelva a importar; no quedan registros a medias) o almacenamiento ilegible (vea el registro del servidor). «Archivos recibidos; en espera…» no es un error: el servidor ejecuta una importación cada vez.

<a id="ja"></a>
## 日本語

このガイドは Ubuntu 24.04 で実施したチーム協業サーバーの構築に基づきます。Ubuntu 20.04/22.04/24.04 を対象とし、Python 3.12 を推奨します。GitHub 接続、Nginx、メモリ 2 GB 以上、ディスク 10 GB 以上を用意してください。他の環境では依存関係の互換性を確認してください。

コマンド中の `/home/ubuntu` は例です。実際のユーザー名とソース配置先に置き換えてください。

### インストールとデータ

```bash
sudo apt-get update
sudo apt-get install -y python3-venv libcairo2 git
git clone https://github.com/RUCbookshelf/mubi-reviewflow.git
cd mubi-reviewflow
python3 -m venv .venv
.venv/bin/pip install --upgrade pip
.venv/bin/pip install -r build/requirements-app.txt
mkdir -p /home/ubuntu/reviewflow-data
```

`libcairo2` は Linux の SVG 描画に必要です。依存ファイルは `build/requirements-app.txt` です。`COBOOKSHELF_DATA_DIR` は絶対パスにしてください。アカウント、DB、原本、PDF、判定を含むデータディレクトリ全体を定期的にバックアップします。

PNG・PDF・Word の出力に中国語のフローチャートを入れるには、中国語フォントも追加します（例: `sudo apt-get install -y fonts-noto-cjk`）。なければ、それらの出力のフローチャートは英語に戻り、照合領域に表示されるフローチャートには影響しません。

### グラフィックボードで重複チェックを速くする（任意）

文献を取り込むとき、重複チェックは DOI のない文献のタイトルをすべての組み合わせで比べます。DOI のない文献が 5 万件を超えると、この処理はプロセッサでは数分から二十数分かかります。NVIDIA 製グラフィックボードがあるサーバーでは、代わりにボードで計算できます。結果は完全に同じで（同じ重複、同じ順序）、通常は数十倍速くなります。

- **導入する価値がある場合**：1 回の取り込みに DOI のない文献が 5 万件以上あるときだけです。それ未満では自動的にプロセッサが使われます。グラフィックボードのないマシンと Mac は常にプロセッサを使います。
- **インストール**（グラフィック計算ライブラリは約 2–3 GB です。インストーラーには同梱されず、上で作った仮想環境に必要なときだけ入れます。グラフィックドライバーは十分新しいものである必要があります）：

```bash
.venv/bin/pip install torch --index-url https://download.pytorch.org/whl/cu128
```

- **使われているか確認する**（読み取りのみで、データには触れません）：

```bash
.venv/bin/python -c "from coscreen.dedup_gpu import status; print(status())"
```

  `card` が `True`、`reason` が `self check passed` なら使えます。使えないときは `reason` に理由が書かれます（ライブラリがない、使えるボードがない、セルフチェックに失敗）。ボードで処理できるはずがプロセッサに戻ったとき（ビデオメモリ不足、エラー、同じ単語だけでできたタイトル）、サーバーのログにその旨が 1 行出ます。
- **一時的にオフにする**：起動コマンドに `REVIEWFLOW_FUZZY_SCAN_ON_GPU=off` を加えます。**アンインストール**：`.venv/bin/pip uninstall torch`。
- サーバーを起動して初めてボードを使うとき、ライブラリの読み込みとセルフチェック（固定した小さなサンプルをボードとプロセッサでそれぞれ計算し、違えばその実行中はボードを使わない）に約 3 秒かかります。
- デスクトップ版のインストーラーにこのライブラリは含まれず、サイズは変わりません。パッケージ済みのデスクトップ版は同梱の実行環境で動くため、別途インストールしたライブラリは使わず、現時点ではこの手順で展開したサーバーでのみ利用できます。

### サーバーモードで起動

チームサーバーで `build/launcher.py` を使わないでください。デスクトップモードを強制し、チーム招待と共有進捗を利用できません。`build_app()` を直接起動します。

```bash
cd /home/ubuntu/mubi-reviewflow
REVIEWFLOW_MODE=server \
COBOOKSHELF_DATA_DIR=/home/ubuntu/reviewflow-data \
nohup .venv/bin/python -c "import sys; sys.path.insert(0, 'build'); from launcher import build_app; import uvicorn; uvicorn.run(build_app(), host='127.0.0.1', port=8613, log_level='warning', proxy_headers=False, workers=1)" \
> /home/ubuntu/reviewflow-data/server.out 2>&1 &
curl http://127.0.0.1:8613/api/health
```

**データディレクトリごとに ReviewFlow のバックエンドを 1 プロセスで実行してください。** Uvicorn ワーカーとサービスのレプリカはそれぞれ 1 つにします。更新や手動再起動の前に既存のプロセスを停止してください。

サービスは `127.0.0.1:8613` のみで待ち受け、外部 HTTPS は Nginx が担当します。`nohup` は再起動後に自動起動しません。本番では systemd を設定してください。

### Nginx とチーム設定

独立 HTTPS ポート（例 8443）を推奨し、証明書を設定して `http://127.0.0.1:8613` にプロキシします。共有 443 の `/reviewflow/` 配下に置く場合、ページ用 location（`proxy_pass` の末尾に `/`）と、絶対パス API 用 `/api/` location（末尾の `/` なし）の両方が必要です。ページ側は `/reviewflow/` 接頭辞が除かれ、API 側は `/api/...` が保持されます。他アプリとの API 接頭辞の重複を確認してください。`sudo nginx -t && sudo systemctl reload nginx` で検証・再読込し、クラウド側で HTTPS ポートを許可します。8613 は公開しないでください。

メンバーは同じサーバーに登録します（ユーザー名 3〜64 文字、パスワード 8 文字以上）。所有者がタスクを作成し、ユーザー名で招待します。`coder` は許可されたコーディングを提出し、`reconciler` は全コーディングを読み合意を処理・確定します。個人判定はアカウントごとに分離されます。問題時は `REVIEWFLOW_MODE=server`、`/api/` プロキシ、systemd を確認し、データディレクトリ全体をバックアップしてください。

**必ず確認（文献のインポート）: リバースプロキシのリクエスト本文上限と待ち時間。** `client_max_body_size` がないと Nginx は既定で 1 MB までしか受け付けず、大きいファイルはアプリに届く前に拒否されます (413)。例のとおり `2048m` に設定してください。`proxy_read_timeout` (と `proxy_send_timeout`) がないと Nginx は 60 秒で応答を待つのをやめます。この版からインポートはファイルを受け取った時点で応答し (`202` とタスク番号)、解析・照合・書き込みはサーバーのバックグラウンドで行い、ページが進行状況を問い合わせます。それでも `600s` は**必須**です。ブラウザーに残った古いページとタスクパッケージの読み込み・書き出しのためです。更新後は各ユーザーにページの再読み込み (Ctrl+F5) を依頼してください。インポートが失敗したときは、ページの文章がどの種類の失敗かを示します: ファイルが大きすぎる、形式を認識できない、エンコーディングが UTF-8 でない (UTF-8 で保存してやり直す)、照合の間に文献ライブラリが変わった (もう一度インポートする)、完了前にサーバーが再起動された (やり直す。途中まで書き込まれた記録は残りません)、記憶領域が読めない (サーバーのログを見る)。「ファイルを受け取りました。順番を待っています…」はエラーではなく、サーバーが一度に 1 件ずつ処理しているという意味です。

<a id="pt"></a>
## Português

Este guia documenta uma implantação colaborativa realizada no Ubuntu 24.04. Ubuntu 20.04/22.04/24.04 são os destinos indicados; recomenda-se Python 3.12. São necessários acesso ao GitHub, Nginx, pelo menos 2 GB de RAM e 10 GB de disco. Verifique a compatibilidade em outras versões.

As rotas usam `/home/ubuntu` como exemplo; substitua pelo usuário e local reais.

### Instalação e dados

```bash
sudo apt-get update
sudo apt-get install -y python3-venv libcairo2 git
git clone https://github.com/RUCbookshelf/mubi-reviewflow.git
cd mubi-reviewflow
python3 -m venv .venv
.venv/bin/pip install --upgrade pip
.venv/bin/pip install -r build/requirements-app.txt
mkdir -p /home/ubuntu/reviewflow-data
```

`libcairo2` é usado para renderizar SVG no Linux. O arquivo de dependências é `build/requirements-app.txt`. `COBOOKSHELF_DATA_DIR` deve ser absoluto. Faça backup periódico do diretório completo com contas, banco, originais, PDFs e decisões.

Para ter o diagrama de fluxo em chinês nas exportações PNG, PDF e Word, instale também uma fonte chinesa (por exemplo, `sudo apt-get install -y fonts-noto-cjk`); sem ela, o diagrama nessas exportações volta ao inglês, e o diagrama exibido no bloco de conciliação não é afetado.

### Acelerar a deduplicação com a placa gráfica (opcional)

Ao importar referências, a deduplicação compara os títulos de cada par de referências sem DOI. A partir de 50 000 referências sem DOI, essa etapa leva de alguns minutos a mais de vinte minutos no processador; em um servidor com uma placa gráfica NVIDIA pode ser feita na placa, com exatamente o mesmo resultado (os mesmos duplicados, na mesma ordem), dezenas de vezes mais rápido.

- **Quando vale a pena instalar**: somente quando uma importação tem 50 000 ou mais referências sem DOI; abaixo disso o processador é usado automaticamente. Máquinas sem placa gráfica e computadores Apple sempre usam o processador.
- **Instalar** (a biblioteca tem cerca de 2–3 GB; não acompanha o instalador e vai para o ambiente virtual acima somente quando necessário; o driver da placa deve ser recente o bastante):

```bash
.venv/bin/pip install torch --index-url https://download.pytorch.org/whl/cu128
```

- **Confirmar que está em uso** (somente leitura, não toca em nenhum dado):

```bash
.venv/bin/python -c "from coscreen.dedup_gpu import status; print(status())"
```

  Pode ser usada quando `card` é `True` e `reason` é `self check passed`; caso contrário, `reason` diz o motivo. Quando um passo que poderia usar a placa voltou ao processador (memória insuficiente, erro, títulos feitos das mesmas palavras), o log do servidor tem uma linha informando.
- **Desligar por um tempo**: acrescente `REVIEWFLOW_FUZZY_SCAN_ON_GPU=off` ao comando de inicialização. **Desinstalar**: `.venv/bin/pip uninstall torch`.
- No primeiro uso da placa após cada início do servidor, cerca de 3 segundos são gastos para carregar a biblioteca e para uma autoverificação (uma amostra pequena e fixa é calculada na placa e no processador; se as respostas diferirem, a placa não é usada no restante dessa execução).
- O instalador da versão de mesa não inclui a biblioteca e mantém o tamanho. O aplicativo de mesa empacotado roda no próprio ambiente e não aproveita uma biblioteca instalada à parte, por enquanto isto só está disponível em um servidor implantado conforme descrito aqui.

### Iniciar em modo servidor

Não use `build/launcher.py` para o servidor de equipe: ele força o modo desktop, sem convites ou progresso compartilhado. Inicie diretamente `build_app()`:

```bash
cd /home/ubuntu/mubi-reviewflow
REVIEWFLOW_MODE=server \
COBOOKSHELF_DATA_DIR=/home/ubuntu/reviewflow-data \
nohup .venv/bin/python -c "import sys; sys.path.insert(0, 'build'); from launcher import build_app; import uvicorn; uvicorn.run(build_app(), host='127.0.0.1', port=8613, log_level='warning', proxy_headers=False, workers=1)" \
> /home/ubuntu/reviewflow-data/server.out 2>&1 &
curl http://127.0.0.1:8613/api/health
```

**Execute um único processo do servidor ReviewFlow por diretório de dados.** Use um worker do Uvicorn e uma réplica. Pare o processo em execução antes de atualizar ou reiniciar manualmente.

O serviço escuta somente em `127.0.0.1:8613`; o Nginx fornece HTTPS externo. `nohup` não inicia após reinicialização; use systemd em produção.

### Nginx e equipe

Prefira uma porta HTTPS dedicada, como 8443, com certificados e proxy para `http://127.0.0.1:8613`. Para compartilhar 443 sob `/reviewflow/`, configure o redirecionamento sem barra e dois locais: página com `proxy_pass http://127.0.0.1:8613/` (barra final) e API `/api/` com `proxy_pass http://127.0.0.1:8613` (sem barra final). A interface usa o caminho absoluto `/api/`; verifique conflitos com outros serviços. Teste/recarregue com `sudo nginx -t && sudo systemctl reload nginx`, libere o HTTPS no firewall e não exponha a porta 8613.

Cada membro registra-se no servidor (usuário 3–64 caracteres, senha com pelo menos 8); o proprietário cria a tarefa e convida pelo nome de usuário. `coder` envia codificação autorizada; `reconciler` lê toda a codificação, trata e congela o consenso. Decisões pessoais ficam isoladas. Em caso de erro, confira o modo servidor, o proxy `/api/`, o caminho absoluto e o systemd; faça backup de todo o diretório de dados.

**Verificação obrigatória (importação de referências): o limite do corpo da solicitação e o tempo de espera do proxy reverso.** Sem `client_max_body_size`, o Nginx aceita apenas 1 MB por padrão e qualquer arquivo maior é recusado (413) antes de chegar ao aplicativo; ajuste para `2048m` como nos exemplos. Sem `proxy_read_timeout` (e `proxy_send_timeout`), o Nginx encerra após 60 segundos qualquer resposta que demore. A partir desta versão a importação responde assim que o arquivo é recebido (`202` e um número de tarefa); a análise, a comparação e a gravação são feitas em segundo plano no servidor e a página consulta o progresso. `600s` continua **obrigatório**, para as páginas antigas que fiquem no cache dos navegadores e para importar/exportar pacotes de tarefas. Depois de atualizar, peça a todos que recarreguem a página (Ctrl+F5). Quando uma importação falha, a frase na página diz de que tipo de falha se trata: arquivo grande demais, formato não reconhecido, codificação diferente de UTF-8 (salve como UTF-8 e repita), biblioteca alterada durante a comparação (repita a importação), servidor reiniciado antes de terminar (importe novamente; não ficam registros pela metade) ou armazenamento ilegível (veja o registro do servidor). «Arquivos recebidos; aguardando na fila…» não é um erro: o servidor executa uma importação por vez.

<a id="de"></a>
## Deutsch

Diese Anleitung basiert auf einer Teaminstallation unter Ubuntu 24.04. Ubuntu 20.04/22.04/24.04 sind als Zielsysteme angegeben; Python 3.12 wird empfohlen. Erforderlich sind GitHub-Zugriff, Nginx, mindestens 2 GB RAM und 10 GB Speicher. Für andere Versionen Abhängigkeiten prüfen.

Die Befehle verwenden `/home/ubuntu` als Beispiel; durch das tatsächliche Benutzerverzeichnis und den Quellcodepfad ersetzen.

### Installation und Daten

```bash
sudo apt-get update
sudo apt-get install -y python3-venv libcairo2 git
git clone https://github.com/RUCbookshelf/mubi-reviewflow.git
cd mubi-reviewflow
python3 -m venv .venv
.venv/bin/pip install --upgrade pip
.venv/bin/pip install -r build/requirements-app.txt
mkdir -p /home/ubuntu/reviewflow-data
```

`libcairo2` unterstützt SVG-Rendering unter Linux. Die Abhängigkeitsdatei ist `build/requirements-app.txt`. `COBOOKSHELF_DATA_DIR` muss ein absoluter Pfad sein. Das gesamte Verzeichnis mit Konten, Datenbank, Importoriginalen, PDFs und Entscheidungen regelmäßig sichern.

Damit das Flussdiagramm auf Chinesisch in PNG-, PDF- und Word-Exporten erscheint, installieren Sie zusätzlich eine chinesische Schrift (zum Beispiel `sudo apt-get install -y fonts-noto-cjk`); ohne eine wird das Diagramm in diesen Exporten auf Englisch zurückfallen, die Diagrammvorschau im Abgleichsbereich bleibt unberührt.

### Dublettenprüfung mit der Grafikkarte beschleunigen (optional)

Beim Import vergleicht die Dublettenprüfung die Titel jedes Paares von Referenzen ohne DOI. Ab 50.000 solchen Referenzen dauert dieser Schritt auf dem Prozessor mehrere Minuten bis über zwanzig; auf einem Server mit NVIDIA-Grafikkarte kann ihn die Karte rechnen, mit genau demselben Ergebnis (dieselben Dubletten, dieselbe Reihenfolge), meist um ein Vielfaches schneller.

- **Wann sich die Installation lohnt**: nur, wenn ein Import 50.000 oder mehr Referenzen ohne DOI enthält; darunter wird automatisch der Prozessor verwendet. Rechner ohne Grafikkarte und Apple-Computer verwenden immer den Prozessor.
- **Installieren** (die Grafikbibliothek ist etwa 2–3 GB groß; sie wird nicht mit dem Installer ausgeliefert und kommt nur bei Bedarf in das oben genannte virtuelle Umfeld; der Grafiktreiber muss ausreichend aktuell sein):

```bash
.venv/bin/pip install torch --index-url https://download.pytorch.org/whl/cu128
```

- **Prüfen, dass sie verwendet wird** (nur lesend, fasst keine Daten an):

```bash
.venv/bin/python -c "from coscreen.dedup_gpu import status; print(status())"
```

  Sie kann verwendet werden, wenn `card` `True` und `reason` `self check passed` ist; sonst sagt `reason` warum. Wenn ein Durchlauf, der die Karte hätte nutzen können, auf den Prozessor zurückfiel (zu wenig Speicher auf der Karte, ein Fehler, Titel aus denselben wenigen Wörtern), steht eine Zeile dazu im Serverlog.
- **Eine Zeit lang abschalten**: `REVIEWFLOW_FUZZY_SCAN_ON_GPU=off` am Startbefehl ergänzen. **Deinstallieren**: `.venv/bin/pip uninstall torch`.
- Bei der ersten Verwendung nach jedem Serverstart gehen etwa 3 Sekunden für das Laden der Bibliothek und eine Selbstprüfung drauf (eine feste kleine Stichprobe wird auf der Karte und auf dem Prozessor gerechnet; weichen die Antworten ab, wird die Karte in diesem Lauf nicht mehr verwendet).
- Der Desktop-Installer enthält die Bibliothek nicht und behält seine Größe. Die verpackte Desktop-Version läuft in ihrer eigenen mitgelieferten Umgebung und greift eine daneben installierte Bibliothek nicht auf, daher ist das bisher nur auf einem wie hier beschrieben bereitgestellten Server verfügbar.

### Servermodus starten

`build/launcher.py` nicht für den Teamserver verwenden: Dieser Einstieg erzwingt den Desktopmodus ohne Team-Einladungen und gemeinsamen Fortschritt. Starten Sie `build_app()` direkt:

```bash
cd /home/ubuntu/mubi-reviewflow
REVIEWFLOW_MODE=server \
COBOOKSHELF_DATA_DIR=/home/ubuntu/reviewflow-data \
nohup .venv/bin/python -c "import sys; sys.path.insert(0, 'build'); from launcher import build_app; import uvicorn; uvicorn.run(build_app(), host='127.0.0.1', port=8613, log_level='warning', proxy_headers=False, workers=1)" \
> /home/ubuntu/reviewflow-data/server.out 2>&1 &
curl http://127.0.0.1:8613/api/health
```

**Starten Sie je Datenverzeichnis einen ReviewFlow-Backend-Prozess.** Verwenden Sie einen Uvicorn-Worker und eine Instanz des Dienstes. Beenden Sie den laufenden Prozess vor einem Update oder einem manuellen Neustart.

Der Dienst lauscht nur auf `127.0.0.1:8613`; Nginx stellt HTTPS bereit. `nohup` startet nach einem Neustart nicht automatisch. Für Produktion systemd einrichten.

### Nginx und Zusammenarbeit

Empfohlen wird ein eigener HTTPS-Port, etwa 8443, mit Zertifikat und Proxy auf `http://127.0.0.1:8613`. Für einen Unterpfad `/reviewflow/` auf Port 443 benötigen Sie einen Seiten-Proxy mit abschließendem `/` in `proxy_pass` sowie einen separaten `/api/`-Proxy ohne abschließenden Schrägstrich. Die API-Aufrufe verwenden `/api/` ab der Domainwurzel; prüfen Sie daher Konflikte mit anderen Diensten. Mit `sudo nginx -t && sudo systemctl reload nginx` testen und laden; HTTPS-Port in der Cloud-Firewall freigeben, Port 8613 nicht öffentlich öffnen.

Mitglieder registrieren sich auf demselben Server (Benutzername 3–64 Zeichen, Passwort mindestens 8). Der Eigentümer erstellt die Aufgabe und lädt per Benutzername ein. `coder` übermittelt autorisierte Codierung; `reconciler` liest alle Codierungen, bearbeitet und fixiert den Konsens. Persönliche Entscheidungen bleiben getrennt. Bei Fehlern Servermodus, `/api/`-Proxy, absoluten Datenpfad und systemd prüfen. Vollständiges Datenverzeichnis sichern.

**Pflichtprüfung (Literatur-Import): das Limit für den Anfragekörper und die Wartezeit des Reverse-Proxys.** Ohne `client_max_body_size` nimmt Nginx standardmäßig nur 1 MB an, und jede größere Datei wird abgelehnt (413), bevor sie die Anwendung erreicht; setzen Sie es wie in den Beispielen auf `2048m`. Ohne `proxy_read_timeout` (und `proxy_send_timeout`) bricht Nginx nach 60 Sekunden jede Antwort ab, die länger braucht. Ab dieser Version antwortet der Import, sobald die Datei angekommen ist (`202` und eine Auftragsnummer); Auswerten, Abgleichen und Schreiben laufen im Hintergrund auf dem Server, und die Seite fragt den Fortschritt ab. `600s` bleiben trotzdem **Pflicht**, für alte Seiten aus dem Zwischenspeicher der Browser und für den Import/Export von Aufgabenpaketen. Bitten Sie nach dem Update alle, die Seite einmal neu zu laden (Strg+F5). Scheitert ein Import, sagt der Satz auf der Seite, um welche Art von Fehlschlag es sich handelt: Datei zu groß, Format nicht erkannt, Kodierung nicht UTF-8 (als UTF-8 speichern und wiederholen), Bibliothek während des Abgleichs geändert (Import wiederholen), Server vor Abschluss neu gestartet (erneut importieren; es bleibt nichts halb Geschriebenes) oder Speicher nicht lesbar (siehe Server-Log). «Dateien empfangen; Warten in der Warteschlange…» ist kein Fehler: der Server führt jeweils nur einen Import aus.

<a id="sr"></a>
## Српски

Ovo uputstvo je zasnovano na timskom postavljanju na Ubuntu 24.04. Navedeni ciljevi su Ubuntu 20.04/22.04/24.04; preporučuje se Python 3.12. Potrebni su pristup GitHub-u, Nginx, najmanje 2 GB RAM-a i 10 GB prostora. Na drugim verzijama proverite zavisnosti.

Putanja `/home/ubuntu` u komandama je primer; zamenite je stvarnim korisničkim direktorijumom i lokacijom izvornog koda.

### Instalacija i podaci

```bash
sudo apt-get update
sudo apt-get install -y python3-venv libcairo2 git
git clone https://github.com/RUCbookshelf/mubi-reviewflow.git
cd mubi-reviewflow
python3 -m venv .venv
.venv/bin/pip install --upgrade pip
.venv/bin/pip install -r build/requirements-app.txt
mkdir -p /home/ubuntu/reviewflow-data
```

`libcairo2` služi za SVG prikaz u Linux-u. Datoteka zavisnosti je `build/requirements-app.txt`. `COBOOKSHELF_DATA_DIR` mora biti apsolutna putanja. Redovno čuvajte ceo direktorijum sa nalozima, bazom, originalima, PDF-ovima i odlukama.

Da se diagram poteka v kitajščini pojavi v izvozih PNG, PDF in Word, namestite še kitajsko pisavo (na primer `sudo apt-get install -y fonts-noto-cjk`); brez nje se diagram v teh izvozih povrne v angleščino, diagram v območju uskladitve na strani pa ni prizadet.

### Ubrzanje provere duplikata grafičkom karticom (opciono)

Pri uvozu literature provera duplikata upoređuje naslove svakog para zapisa bez DOI-a. Od 50 000 takvih zapisa ovaj korak na procesoru traje od nekoliko minuta do više od dvadeset; na serveru sa NVIDIA grafičkom karticom može ga izračunati kartica, s potpuno istim rezultatom (isti duplikati, isti redosled), obično više desetina puta brže.

- **Kada se isplati instalirati**: samo ako uvoz sadrži 50 000 ili više zapisa bez DOI-a; ispod toga se automatski koristi procesor. Mašine bez grafičke kartice i Apple računari uvek koriste procesor.
- **Instalacija** (biblioteka je velika oko 2–3 GB; ne dolazi sa instalaterom i ide u gorenavedeno virtuelno okruženje samo po potrebi; drajver grafičke kartice mora biti dovoljno nov):

```bash
.venv/bin/pip install torch --index-url https://download.pytorch.org/whl/cu128
```

- **Provera da li se koristi** (samo čitanje, ne dira podatke):

```bash
.venv/bin/python -c "from coscreen.dedup_gpu import status; print(status())"
```

  Može se koristiti ako je `card` `True`, a `reason` `self check passed`; inače `reason` navodi razlog. Ako je prolaz koji je mogao da koristi karticu prešao na procesor (nema dovoljno memorije na kartici, greška, naslovi od istih nekoliko reči), u dnevniku servera stoji jedan red o tome.
- **Privremeno isključiti**: dodajte `REVIEWFLOW_FUZZY_SCAN_ON_GPU=off` u komandu za pokretanje. **Ukloniti**: `.venv/bin/pip uninstall torch`.
- Pri prvom korišćenju posle svakog pokretanja servera oko 3 sekunde ide na učitavanje biblioteke i samoproveru (mali fiksni uzorak se računa na kartici i na procesoru; ako se rezultati razlikuju, kartica se u tom pokretanju više ne koristi).
- Instalater verzije za radnu površinu ne sadrži biblioteku i ne povećava se. Pakovana verzija za radnu površinu radi u sopstvenom okruženju i ne preuzima biblioteku instaliranu pored nje, pa je to za sada dostupno samo na serveru postavljenom kao što je ovde opisano.

### Pokretanje serverskog režima

Nemojte koristiti `build/launcher.py` za timski server: on forsira desktop režim bez timskih pozivnica i zajedničkog napretka. Pokrenite `build_app()` direktno:

```bash
cd /home/ubuntu/mubi-reviewflow
REVIEWFLOW_MODE=server \
COBOOKSHELF_DATA_DIR=/home/ubuntu/reviewflow-data \
nohup .venv/bin/python -c "import sys; sys.path.insert(0, 'build'); from launcher import build_app; import uvicorn; uvicorn.run(build_app(), host='127.0.0.1', port=8613, log_level='warning', proxy_headers=False, workers=1)" \
> /home/ubuntu/reviewflow-data/server.out 2>&1 &
curl http://127.0.0.1:8613/api/health
```

**Pokrenite jedan ReviewFlow serverski proces po direktorijumu podataka.** Koristite jedan Uvicorn worker i jednu repliku servisa. Zaustavite postojeći proces pre nadogradnje ili ručnog ponovnog pokretanja.

Servis sluša samo na `127.0.0.1:8613`; Nginx pruža HTTPS. `nohup` ne pokreće servis posle ponovnog pokretanja računara; za produkciju podesite systemd.

### Nginx i tim

Preporučuje se zaseban HTTPS port, npr. 8443, sa sertifikatima i proxy-jem ka `http://127.0.0.1:8613`. Za podputanju `/reviewflow/` na portu 443 potrebni su proxy stranice sa završnim `/` u `proxy_pass` i zaseban `/api/` proxy bez završnog `/`, jer interfejs poziva apsolutni `/api/`. Proverite sukobe putanja sa drugim aplikacijama. Testirajte i ponovo učitajte Nginx komandom `sudo nginx -t && sudo systemctl reload nginx`; dozvolite HTTPS port u cloud firewall-u, ali ne izlažite 8613.

Članovi se registruju na istom serveru (korisničko ime 3–64 znaka, lozinka najmanje 8). Vlasnik pravi zadatak i poziva ih po korisničkom imenu. `coder` šalje ovlašćeno kodiranje; `reconciler` čita kodiranja i obrađuje i zaključava konsenzus. Lične odluke su odvojene. Kod problema proverite serverski režim, `/api/` proxy, apsolutnu putanju podataka i systemd; pravite kopiju celog direktorijuma.

**Obavezno proverite (uvoz literature): granica tela zahteva i vreme čekanja obrnutog proksija.** Bez `client_max_body_size` Nginx podrazumevano prima samo 1 MB i svaka datoteka veća od toga se odbija (413) pre nego što stigne do aplikacije; postavite `2048m` kao u primerima. Bez `proxy_read_timeout` (i `proxy_send_timeout`) Nginx prekida nakon 60 sekundi svaki odgovor koji kasni. Od ove verzije uvoz odgovara čim datoteka stigne (`202` i broj posla); raščlanjivanje, poređenje i upis idu u pozadini na serveru, a stranica pita za napredak. `600s` i dalje **obavezno**, za stare stranice iz keša pregledača i za uvoz/izvoz paketa zadataka. Posle nadogradnje zamolite sve da ponovo učitaju stranicu (Ctrl+F5). Kada uvoz ne uspe, rečenica na stranici govori o kojoj vrsti neuspeha je reč: datoteka prevelika, format nije prepoznat, kodiranje nije UTF-8 (sačuvajte kao UTF-8 i ponovite), biblioteka promenjena tokom poređenja (ponovite uvoz), server ponovo pokrenut pre kraja (uvezite ponovo; ništa ne ostaje upisano napola) ili skladište nije čitljivo (vidite dnevnik servera). «Datoteke su primljene; čeka se u redu…» nije greška: server izvršava jedan uvoz odjednom.

<a id="ko"></a>
## 한국어

이 가이드는 Ubuntu 24.04 팀 협업 서버의 실제 배포를 바탕으로 합니다. Ubuntu 20.04/22.04/24.04를 대상 환경으로 안내하며 Python 3.12를 권장합니다. GitHub 접속, Nginx, 메모리 2GB 이상, 디스크 10GB 이상이 필요합니다. 다른 버전에서는 의존성 호환성을 확인하세요.

명령의 `/home/ubuntu`는 예시 경로입니다. 실제 사용자 홈과 소스 경로로 바꾸세요.

### 설치 및 데이터

```bash
sudo apt-get update
sudo apt-get install -y python3-venv libcairo2 git
git clone https://github.com/RUCbookshelf/mubi-reviewflow.git
cd mubi-reviewflow
python3 -m venv .venv
.venv/bin/pip install --upgrade pip
.venv/bin/pip install -r build/requirements-app.txt
mkdir -p /home/ubuntu/reviewflow-data
```

`libcairo2`는 Linux SVG 렌더링에 사용됩니다. 의존성 파일은 루트의 `requirements.txt`가 아니라 `build/requirements-app.txt`입니다. `COBOOKSHELF_DATA_DIR`는 절대 경로여야 합니다. 계정, 작업 DB, 원본, PDF, 판정이 든 데이터 디렉터리 전체를 정기 백업하세요.

PNG, PDF, Word 내보내기에 중국어 흐름도를 넣으려면 중국어 글꼴도 추가로 설치하세요(예: `sudo apt-get install -y fonts-noto-cjk`). 없으면 이 내보내기의 흐름도는 영어로 대체되며, 조정 영역에 표시되는 흐름도는 영향을 받지 않습니다.

### 그래픽 카드로 중복 검사 빠르게 하기(선택)

문헌을 가져올 때 중복 검사는 DOI가 없는 문헌의 제목을 모든 쌍마다 비교합니다. DOI가 없는 문헌이 5만 건부터 이 단계는 프로세서에서 몇 분에서 20분 넘게 걸립니다. NVIDIA 그래픽 카드가 있는 서버에서는 대신 카드에서 계산할 수 있으며, 결과는 완전히 같고(같은 중복, 같은 순서) 보통 수십 배 빠릅니다.

- **설치할 가치가 있는 때**: 한 번의 가져오기에 DOI가 없는 문헌이 5만 건 이상일 때만입니다. 그 미만에서는 자동으로 프로세서를 씁니다. 그래픽 카드가 없는 컴퓨터와 Mac은 항상 프로세서를 씁니다.
- **설치**(그래픽 계산 라이브러리는 약 2–3 GB입니다. 설치 파일에 들어 있지 않고, 필요할 때만 위의 가상 환경에 설치합니다. 그래픽 드라이버는 충분히 최신이어야 합니다):

```bash
.venv/bin/pip install torch --index-url https://download.pytorch.org/whl/cu128
```

- **사용 중인지 확인**(읽기 전용, 데이터를 건드리지 않음):

```bash
.venv/bin/python -c "from coscreen.dedup_gpu import status; print(status())"
```

  `card`가 `True`이고 `reason`이 `self check passed`이면 사용할 수 있습니다. 그렇지 않으면 `reason`에 이유가 적혀 있습니다(라이브러리 없음, 사용 가능한 카드 없음, 자체 검사 실패). 카드를 쓸 수 있었던 단계가 프로세서로 돌아갔을 때(비디오 메모리 부족, 오류, 같은 몇 단어로만 이루어진 제목) 서버 로그에 한 줄로 적힙니다.
- **잠시 끄기**: 시작 명령에 `REVIEWFLOW_FUZZY_SCAN_ON_GPU=off`를 더합니다. **제거**: `.venv/bin/pip uninstall torch`.
- 서버를 시작한 뒤 처음으로 카드를 쓸 때 라이브러리를 불러오고 자체 검사(고정된 작은 표본을 카드와 프로세서에서 각각 계산하고, 다르면 그 실행 중에는 카드를 쓰지 않음)를 하는 데 약 3초가 듭니다.
- 데스크톱 설치 파일에는 이 라이브러리가 들어 있지 않아 크기가 변하지 않습니다. 패키지된 데스크톱 버전은 함께 제공되는 실행 환경에서 돌아가 사용자가 따로 설치한 라이브러리를 쓰지 않으므로, 지금은 이 문서대로 설치한 서버에서만 쓸 수 있습니다.

### 서버 모드 시작

팀 서버에서 `build/launcher.py`를 실행하지 마세요. 데스크톱 모드를 강제해 팀 초대와 공유 진행 기능을 제공하지 않습니다. `build_app()`을 직접 실행합니다.

```bash
cd /home/ubuntu/mubi-reviewflow
REVIEWFLOW_MODE=server \
COBOOKSHELF_DATA_DIR=/home/ubuntu/reviewflow-data \
nohup .venv/bin/python -c "import sys; sys.path.insert(0, 'build'); from launcher import build_app; import uvicorn; uvicorn.run(build_app(), host='127.0.0.1', port=8613, log_level='warning', proxy_headers=False, workers=1)" \
> /home/ubuntu/reviewflow-data/server.out 2>&1 &
curl http://127.0.0.1:8613/api/health
```

**데이터 디렉터리마다 ReviewFlow 백엔드 프로세스 하나를 실행하세요.** Uvicorn 워커와 서비스 복제본을 각각 하나만 사용하세요. 업그레이드하거나 수동으로 다시 시작하기 전에 기존 프로세스를 중지하세요.

서비스는 `127.0.0.1:8613`에서만 대기하고 외부 HTTPS는 Nginx가 처리합니다. `nohup`은 재부팅 후 자동 실행되지 않으므로 운영 환경에서는 systemd를 사용하세요.

### Nginx 및 팀 협업

인증서를 설정한 별도 HTTPS 포트(예: 8443)를 권장하며 `http://127.0.0.1:8613`으로 프록시합니다. 443 포트에서 `/reviewflow/` 하위 경로를 공유할 경우 페이지 경로를 위한 프록시(`proxy_pass` 끝에 `/`)와 절대 API 경로 `/api/`를 위한 별도 프록시(끝에 `/` 없음)가 모두 필요합니다. 다른 앱의 API 경로와 충돌하지 않는지 확인하세요. `sudo nginx -t && sudo systemctl reload nginx`로 검사·재로드하고 클라우드 방화벽에서 HTTPS를 허용하되 8613은 외부에 열지 마세요.

모든 구성원은 같은 서버에서 가입해야 합니다(사용자명 3~64자, 비밀번호 8자 이상). 소유자가 작업을 만들고 사용자명으로 초대합니다. `coder`는 승인된 코딩을 제출하고 `reconciler`는 전체 코딩을 읽어 합의를 처리·확정합니다. 개인 판정은 계정별로 분리됩니다. 문제가 있으면 서버 모드, `/api/` 프록시, 절대 데이터 경로, systemd를 확인하고 전체 데이터 디렉터리를 백업하세요.

**필수 확인(문헌 가져오기): 역방향 프록시의 요청 본문 한도와 대기 시간.** `client_max_body_size`가 없으면 Nginx는 기본으로 1 MB만 받으며 더 큰 파일은 앱에 닿기 전에 거부됩니다(413). 예시처럼 `2048m`으로 설정하세요. `proxy_read_timeout`(과 `proxy_send_timeout`)이 없으면 Nginx는 60초가 넘는 응답을 기다리지 않고 끊습니다. 이 버전부터 가져오기는 파일을 받는 즉시 응답하고(`202`과 작업 번호) 분석·대조·기록은 서버의 배경에서 진행되며 페이지가 진행 상황을 묻습니다. 그래도 `600s`는**필수**입니다. 브라우저 캐시에 남은 이전 페이지와 작업 패키지 가져오기/내보내기를 위해서입니다. 업그레이드한 뒤 모든 사용자에게 페이지를 한 번 다시 불러오도록(Ctrl+F5) 안내하세요. 가져오기가 실패하면 페이지의 문장이 어떤 종류의 실패인지 말해 줍니다: 파일이 너무 큼, 형식을 인식하지 못함, 인코딩이 UTF-8이 아님(UTF-8로 저장한 뒤 다시 시도), 대조하는 동안 문헌 목록이 바뀜(다시 가져오기), 끝나기 전에 서버가 다시 시작됨(다시 가져오세요. 일부만 기록된 상태로 남지 않습니다), 저장소를 읽을 수 없음(서버 로그 확인). «파일을 받았습니다. 차례를 기다리는 중…»은 오류가 아니라 서버가 한 번에 하나씩 처리하고 있다는 뜻입니다.
