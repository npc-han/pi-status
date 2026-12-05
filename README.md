# pi-status

怎么查看云电脑上 Pi 任务的状态和进度。不含密钥，也不含真实任务日志。

Pi 在云电脑上跑长任务时，每个任务占一个目录：`/workspace/pi-jobs/<id>/`。看进度时先读这里的记录和进程，再（如果有）看对应 git 工作区的提交和交接文件，不要把空日志当成卡住。

## 目录里有什么

```
/workspace/pi-jobs/<id>/
  meta.json       任务记录（开干写 running，收工补 ended_at 与最终 status）
  pi.log          会话输出；常因缓冲看起来是空的，不能单凭这个判断是否在跑
  prompt.md       发给 Pi 的提示词（不要把真实提示词提交到本仓库）
  run-pi.sh       启动包装：加载环境、超时、退出时回写 meta.json，并给日志脱敏
  run.pid         包装脚本的 PID
  run.outer.log   包装脚本自己的输出
```

任务 id 就是目录名，例如 `20261205-next4-g3-b`。

目录位置可用环境变量 `PI_JOBS_DIR` 或脚本的 `--dir` 改掉。把 `meta.json` 同步到别的机器后，也可以只读记录；进程是否还活着，只在跑任务的那台机器上有意义。

## meta.json 字段

```json
{
  "started_at": "2026-12-05T11:43:18+08:00",
  "ended_at": null,
  "status": "running",
  "model": "opencode-go/deepseek-v4.1-flash:max",
  "summary": "一句话说明当前任务",
  "log_path": "/workspace/pi-jobs/<id>/pi.log",
  "repo": "/workspace/wt-example",
  "branch": "feat/example",
  "baseline": "abc1234",
  "prompt_path": "/workspace/pi-jobs/<id>/prompt.md",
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
| `model` | 实际用的模型，例如 `opencode-go/deepseek-v4.1-flash:max` |
| `summary` | 一句话任务说明 |
| `log_path` 或 `log` | 云电脑上的日志路径。旧记录可能用 `log` |
| `repo` / `branch` / `baseline` | 工作区路径、分支、启动时的提交。用来看这轮有没有新提交 |
| `prompt_path` | 提示词文件 |
| `timeout_s` | `timeout` 秒数，常用 `172800`（48 小时） |
| `pid` | `run-pi.sh` 包装进程的 PID |
| `relay_of` | 若这是接力任务，指向上一轮的任务 id |
| `exit_code` | 结束后的进程退出码 |
| `note` | 可选备注，例如手动停止原因 |
| `id` | 可写可不写；一律以目录名为准 |

其他字段可以保留，脚本会原样列出来。

### status 取值

| 值 | 含义 |
|---|---|
| `running` | 已启动，包装脚本还没收工 |
| `done` | 进程退出码 0 |
| `timeout` | 达到 `timeout_s`（退出码 124） |
| `failed_rcN` | 非 0 退出，例如 `failed_rc143` 是被 SIGTERM |
| `ok` / `fail` / `cancelled` / `error` | 旧记录里出现过的写法，读的时候原样显示 |

`status` 仍是 `running` 时，必须再查进程是不是还在。包装脚本若被强杀，文件里可能一直停在 `running`。

## 怎么判断还在跑

1. 读 `meta.json` 的 `status`、`ended_at`、`pid`。
2. 若 `status` 为 `running`：看 `pid` 是否还在；并查找是否仍有 `timeout … pi … @<prompt.md>` 或 `run-pi.sh`。
3. **不要**只看 `pi.log`。这个文件经常因为标准输出缓冲而一直是空的，任务其实在跑。
4. 进程还在，但工作区长时间没有新提交、也没有文件更新，才需要怀疑是否停在干净节点或挂起。这和「进程已经没了」不是一回事。

## 怎么看进度（不必读业务源码）

在 `meta.json` 里的 `repo` 上：

```bash
git -C "$repo" status -sb
git -C "$repo" log --oneline "$baseline"..HEAD
```

新提交说明单元已经落地。若还没有新提交，可看工作区是否有未提交改动，以及最近文件修改时间（排除 `node_modules/`、`.git/` 等）。

交接文件（仓库根目录或站点目录里的 `HANDOFF.md`、`HANDOFF-*.md`）里，「下一步 / 未做 / ⏭」几行通常足够判断当前单元，不必通读源码。

## 使用脚本

在能访问任务目录的机器上：

```bash
./pi-status.sh                 # 列出最近任务
./pi-status.sh 20261205-demo   # 单条：记录、进程、提交、交接摘要
./pi-status.sh --dir /path/to/pi-jobs
./pi-status.sh --json          # 给程序读
PI_JOBS_DIR=/path/to/pi-jobs ./pi-status.sh -n 20
```

默认目录是 `/workspace/pi-jobs`。`--json` 时，进程检查只在本机进行；若目录是从别处同步来的，`alive` 可能是 `null`（没有 pid 或不是本机进程）。

脚本不会打印密钥，也不会把日志全文打出来（最多给一个非空日志的行数和修改时间）。

## 和 Mac 面板的关系

Mac 上另有一份只读 `meta.json` 的 `pi-status.sh`（在本地工具 `local-cc-mcp` 里），约定是把云电脑的记录同步到 `~/cc-jobs/pi-jobs/`。那份实现主要列任务记录，不查云电脑进程，也不看 git 工作区。本仓库补上云电脑这边实际使用的查看方法。

## 不会放进仓库的东西

- API 密钥、`.env`、webhook 地址
- 真实任务的 `pi.log`、`prompt.md`、`meta.json`
- 业务仓库源码和截图
