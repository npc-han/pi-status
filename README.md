# pi-status

怎么启动和查看云电脑上 Pi 长任务的状态和进度。不含密钥，也不含真实任务日志。

Pi 在云电脑上跑长任务时，每个任务占一个目录：`<pi-jobs>/<id>/`（默认按环境自动选 `/workspace/pi-jobs` 或 `~/workspace/pi-jobs`，也可用 `PI_JOBS_DIR` 或 `--dir` 显式指定）。看进度时先读这里的记录和进程，再（如果有）看对应 git 工作区的提交和交接文件，不要把空日志当成卡住。

## 任务目录位置

`pi-status.sh` 与 `pi-run.sh` 按以下优先级解析任务根目录：

1. 命令行 `--dir <path>`
2. 环境变量 `PI_JOBS_DIR`
3. 自动探测：依次检查 `/workspace/pi-jobs`、`~/workspace/pi-jobs` 是否已存在；若均不存在，再看 `/workspace` 或 `~/workspace` 哪个存在，选择对应位置（都未命中时回退 `/workspace/pi-jobs`）。

> 例如在没有 `/workspace`（或根分区 `/` 为临时 overlay、持久化盘挂在 `~/workspace`）的云电脑上，会自动落到 `~/workspace/pi-jobs`。

## 目录里有什么

```
<pi-jobs>/<id>/
  meta.json       任务记录（开干写 running，收工原子回写 ended_at、exit_code 与最终 status）
  pi.log          会话输出；非流式文本模式与缓冲下常为空，不能单凭这个判断是否在跑
  prompt.md       发给 Pi 的提示词（不要把真实提示词提交到本仓库）
  run-pi.sh       启动包装：固定带 </dev/null、加载 PATH、超时、信号转发、退出回写 meta.json 并脱敏日志
  run.pid         包装脚本的 PID（meta.json 缺 pid 时作为兜底）
  run.outer.log   包装脚本自己的输出
```

任务 id 就是目录名，例如 `20261205-next4-g3-b`。

把 `meta.json` 同步到别的机器后，也可以只读记录；进程是否还活着，只在跑任务的那台机器上有意义。

## meta.json 字段

```json
{
  "started_at": "2026-12-05T11:43:18+08:00",
  "ended_at": null,
  "status": "running",
  "model": "opencode-go/deepseek-v4.1-flash:max",
  "summary": "一句话说明当前任务",
  "log_path": "/home/hatch/workspace/pi-jobs/<id>/pi.log",
  "repo": "/home/hatch/workspace/wt-example",
  "branch": "feat/example",
  "baseline": "abc1234",
  "prompt_path": "/home/hatch/workspace/pi-jobs/<id>/prompt.md",
  "timeout_s": 172800,
  "pid": 1136432,
  "relay_of": "20261205-example",
  "exit_code": null,
  "note": null
}
```

| 字段 | 说明 |
|---|---|
| `started_at` / `ended_at` | ISO 8601，带时区。还在跑时 `ended_at` 为 `null` |
| `status` | 见下表 |
| `model` | 实际用的模型，例如 `opencode-go/deepseek-v4.1-flash:max`（未传 `--model` 时自动从 `~/.pi/agent/settings.json` 读取，不触碰 `auth.json`） |
| `summary` | 一句话任务说明 |
| `log_path` 或 `log` | 云电脑上的日志路径。旧记录可能用 `log` |
| `repo` / `branch` / `baseline` | 工作区路径、分支、启动时的提交。用来看这轮有没有新提交 |
| `prompt_path` | 提示词文件 |
| `timeout_s` | `timeout` 秒数，常用 `172800`（48 小时）；`0` 表示不设超时 |
| `pid` | `run-pi.sh` 包装进程的 PID |
| `relay_of` | 若这是接力任务，指向上一轮的任务 id |
| `exit_code` | 结束后的进程退出码 |
| `note` | 可选备注，例如手动停止原因 |
| `id` | 可写可不写；一律以目录名为准 |

其他字段可以保留，脚本在详情模式与 `--json` 下都会原样列出来。

### status 取值

| 值 | 含义 |
|---|---|
| `pending` | 仅用 `--init-only` 初始化了目录，尚未启动 |
| `running` | 已启动，包装脚本还没收工 |
| `done` | 进程退出码 0 |
| `timeout` | 达到 `timeout_s`（退出码 124） |
| `failed_rcN` | 非 0 退出，例如 `failed_rc143` 是被 SIGTERM，`failed_rc137` 是被 SIGKILL（含 `timeout --kill-after` 强杀） |
| `invalid_meta` | `meta.json` 损坏或 JSON 非法（查看脚本自动标记，不再静默跳过） |
| `ok` / `fail` / `cancelled` / `error` | 旧记录里出现过的写法，读的时候原样显示 |

`status` 仍是 `running` 时，必须再查进程是不是还在。包装脚本若被 `SIGKILL` 强杀，文件里可能一直停在 `running`。

## 启动长任务（`pi-run.sh`）

**非 TTY 关键坑**：在后台 / 子进程 / `nohup` 等非 TTY 环境调用 `pi -p`（1.10.0+）时，**必须显式关闭标准输入（`</dev/null`）**。否则 `pi` 在 `runPrintMode` 之前调用 `readPipedStdin()` 会死等 stdin EOF，进程一直活着、但完全不做任何事且 `pi.log` 永远 0 字节（容易误判成普通缓冲）。

仓库提供 `pi-run.sh` 统一按约定建目录、生成带 `</dev/null` 的 `run-pi.sh` 并后台启动：

```bash
# 后台启动长任务（自动探测默认 pi-jobs 目录、git 分支/baseline 与 settings.json 默认模型）
./pi-run.sh \
  --id 20261217-refactor-parser \
  --repo ~/workspace/projects/demo \
  --summary "重构 parser 并补单元测试" \
  --prompt-file /tmp/task-prompt.md

# 直接传短提示词，并向 pi 透传额外参数（放在 -- 之后）
./pi-run.sh \
  --summary "只读审查并发问题" \
  --repo ~/workspace/projects/demo \
  --prompt "审查 src/ 下的并发风险并输出结论" \
  -- --no-session --tools read,grep,find,ls

# 如需实时看到流式事件输出，可透传 --mode json
./pi-run.sh --summary "长任务" --repo ~/workspace/projects/demo --prompt-file prompt.md -- --mode json

# 仅初始化任务目录与 run-pi.sh，不立即启动
./pi-run.sh --init-only --id 20261217-dry --prompt "测试任务"
```

生成的 `run-pi.sh` 会：
- 把 `$$` 写入 `run.pid` 并原子更新 `meta.json`；
- 显式带 `</dev/null` 调用 `timeout --signal=TERM --kill-after=30 <timeout_s> pi -p ... @<prompt.md>`；
- 捕获 `TERM` / `INT` 转发给子进程，并在 `EXIT` trap 中原子回写 `ended_at`、`exit_code`、`status`；
- 退出时自动对 `pi.log` 和 `run.outer.log` 中的常见密钥/Token/代理凭证做脱敏替换。

## 怎么判断还在跑

1. 读 `meta.json` 的 `status`、`ended_at`、`pid`（缺 `pid` 时兜底读 `run.pid`）。
2. 若 `status` 为 `running`：检查 `pid` 是否存活且确实属于本任务（过滤僵尸进程 `Z`、PID 复用以及跨机器记录），并检索进程表里是否仍有对应 `run-pi.sh`、`timeout ... @<prompt.md>` 或 `node .../pi ... @<prompt.md>`。
3. **不要**单凭 `pi.log` 为空就判定任务已停：`pi -p` 文本模式与 stdout 缓冲下，任务进行中日志经常长时间为 0 字节。
4. 但若进程存活、**已运行很久且工作区既无新提交也无文件改动**，要分清两种情况：
   - 启动命令漏了 `</dev/null` 导致死等 stdin EOF 假卡死；
   - 出口代理/API 卡住或停在干净节点。
   这与「进程已经没了」不是一回事。
5. 若运行时长超过 `timeout_s`，查看脚本会标出 `[OVERDUE]` / `已超时`。

## 怎么看进度（不必读业务源码）

在 `meta.json` 里的 `repo` 上：

```bash
git -C "$repo" status -sb
git -C "$repo" log --oneline "$baseline"..HEAD
```

新提交说明单元已经落地。若还没有新提交，可看工作区是否有未提交改动，以及最近文件修改时间（排除 `node_modules/`、`.git/` 等）。

交接文件（仓库根目录或站点目录里的 `HANDOFF.md`、`HANDOFF-*.md`）里，「下一步 / 未做 / ⏭」几行通常足够判断当前单元，不必通读源码。

## 查看脚本（`pi-status.sh`）

在能访问任务目录的机器上：

```bash
./pi-status.sh                 # 列出最近任务
./pi-status.sh 20261205-demo   # 单条：记录、进程、耗时/超时、日志摘要、提交、交接摘要
./pi-status.sh --dir /path/to/pi-jobs
./pi-status.sh --json          # 给程序读
PI_JOBS_DIR=/path/to/pi-jobs ./pi-status.sh -n 20
```

如需全局直接调用，可将脚本软链接到 `PATH`（脚本已正确解析符号链接）：

```bash
ln -sf ~/workspace/projects/pi-status/pi-status.sh ~/.local/bin/pi-status
ln -sf ~/workspace/projects/pi-status/pi-run.sh ~/.local/bin/pi-run
```

`--json` 时，进程检查只在本机进行；若记录是从别处同步来的，会通过命令行校验避免把本机无关 PID 误判为「仍有进程」。

脚本不会读取或打印密钥，也不会把日志全文打出来（最多给非空日志的行数、大小和修改时间）。

## 和 Mac 面板的关系

Mac 上另有一份只读 `meta.json` 的 `pi-status.sh`（在本地工具 `local-cc-mcp` 里），约定是把云电脑的记录同步到 `~/cc-jobs/pi-jobs/`。那份实现主要列任务记录，不查云电脑进程，也不看 git 工作区。本仓库补上云电脑这边实际使用的启动与查看方法。

## 不会放进仓库的东西

- API 密钥、`.env`、webhook 地址
- 真实任务的 `pi.log`、`prompt.md`、`meta.json`
- 业务仓库源码和截图

## agy 版（`agy-run.sh` / `agy-status.sh`）

同一套约定也适用于 agy（Antigravity CLI）长任务：`agy-run.sh` 启动、
`agy-status.sh` 查看，任务目录默认 `~/workspace/agy-jobs/<id>/`
（可用 `AGY_JOBS_DIR` 或 `--dir` 覆盖），目录结构与 meta.json 字段与 pi 版
相同，日志文件名为 `agy.log`，启动包装为 `run-agy.sh`。

```bash
./agy-run.sh --summary "审查某项目" --repo ~/workspace/projects/demo \
             --prompt-file /tmp/task-prompt.md
./agy-run.sh --prompt "只回复四个字：连接成功" --foreground
./agy-status.sh
./agy-status.sh <id> --tail 50

ln -sf ~/workspace/projects/pi-status/agy-run.sh ~/.local/bin/agy-run
ln -sf ~/workspace/projects/pi-status/agy-status.sh ~/.local/bin/agy-status
```

与 pi 版的差别：

- 非交互调用固定带 `--dangerously-skip-permissions`：不带时 `agy -p`
  只输出开头就退出。派活前想清楚任务边界，该模式下 agy 会直接执行工具。
- 提示词经参数传给 `agy -p`（agy 没有 pi 的 `@file` 形式），
  启动脚本从 `prompt.md` 读入；同时固定带 `</dev/null`。
- 默认模型 `gemini-4-neon-xhigh` + `--effort xhigh`，
  可用 `--model` / `--effort` 覆盖。
