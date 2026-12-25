# 追踪、失败重试、阻塞决策（第 6、6.2、7 节）

这一份是编排者流程主干（`~/.drover/pkg/flow/dispatch.md`）第 6、6.2、7 节拆出来的，走到这一步时读：worker 开工以后；启动 agent 或发任务书时碰到弹窗、要按第 7 节处理时；接手（`resume`）要继续追踪时。第 6.1 节验收在 `~/.drover/pkg/flow/accept.md`。节号和主干连着编，这里没有的节在哪一份，看主干开头的目录。要读屏、按键之前先加载 `herdr` 技能（主干第 0 节）。

## 6. 追踪（直到每个 agent 都有结果）

按宿主把下面的命令挂起来（Claude Code：Monitor，见附录 A；Codex：加 `--until-event` 阻塞等待，见附录 B），到期无结果就重新挂，不设总时长上限：

```bash
~/.drover/bin/drover watch <agent名1> <agent名2>
```

每次启动先输出每个 agent 的当前状态，之后状态变化时输出一行 `EVENT <agent名> <状态> @<时:分:秒>`；herdr 连不上时输出 `EVENT herdr unreachable @<时间>`。agent 退出后状态是 `gone`。同一个状态也可能重报（见下表 `blocked`）。worker 报 `done` / `idle` 时，时间后面会写先读哪一份：报告写好了的是 accept.md，只有摸底文件的是 spawn.md 第 5.1 节，两样都没有的不写。有 orch.json 的 agent（你起的子编排者）另外单独输出 `EVENT <名> rollup:<状态> @<时间>`，见下表。事件时间用于事后分开计算 agent 实际耗时和你自己的耗时。

事件处理：

| 事件 | 处理 |
|---|---|
| `blocked` | `herdr agent read <name> --source visible --lines 60` 看清弹窗，按第 7 节决策表回答；回答后再 read 一次：弹窗消失才算处理完，还有弹框就接着批（后台子 agent 常常批完一个紧接着弹下一个），直到底部是输入框。同一个 agent 连着报两次 `blocked` 是两个确认，每次都要处理（实测出现过空等 10～24 分钟，都是批完第一个确认、第二个没人管）；两个弹框一字不差（同一条命令连着两次）时 watch 认不出是新的，只能靠回答后那次 read。herdr 报 done 或 working、屏幕底部却是确认框时（Claude Code 的 WebFetch 域名授权 "Do you want to allow Claude to fetch this content?"；主 agent 停在 "✻ Waiting for N background agent(s) to finish"、后台子 agent 的确认框被它盖住），watch 也报 `blocked`：批的可能是子 agent 的命令，照样按第 7 节处理。watch 什么时候重报、怎么读屏，见 docs/reference.md 的 watch |
| `waiting-background(N)` | herdr 报 done / idle，但 agent 状态栏里还有 N 个后台命令或 Monitor 在跑（Claude Code 状态栏的 `· N shell` / `· N monitor`；全量测试放后台、`drover heavy` 排队、编排者挂着 Monitor 等 worker）：它会在命令结束或来事件后自己接着干，**不要去读报告**，继续等。watch 每 30 秒复查一次，后台命令结束后会变成 `working`（agent 被唤醒）或 `done`。这种情况容易被当成做完 |
| `api-error` | herdr 报 done / idle，但屏幕上最后一个输出块是接口错误：Claude Code 行首的 `⏺ API Error: 503 …`（或工具调用下的 `⎿  API Error: …`）、codex 行首 `■` 的 stream error / unexpected status。正文里提到 "API Error"、更早的块报错但之后又有正常输出，都不算。这一轮被接口错误打断了，agent 自己不会再动。等一两分钟后 `drover prompt --name <名> --text "上一轮被接口错误打断了，从中断的地方接着做"`；连续 3 次仍然报错就停下，标受阻（接口 / 网关问题）。没人续的话会一直停着：实测出现过编排者和三个 worker 同时停住、6 个多小时没人发现 |
| `rollup:<状态>` | 只有子编排者（有 orch.json 的 agent）才有，单独一行，和它的状态行互不影响（子编排者可能同时是 `waiting-background(1)`：它写完 rollup 还挂着 watch 盯自己的 worker）。它的 rollup.md 状态变了，或者状态是 等你决定 / 完成 / 受阻 / 需要换编排者 时内容变了，就会报：按内容判断（每行去掉首尾空白、删掉空行后比较），原样重写、只改空白空行不报，不看"更新："行。读它的 `rollup.md`，按 sub-orch.md"你是上层时"第 3 步处理；`rollup:进行中` 不用处理。启动时输出的是当前值，内容和你上次读的一样就是已经处理过的，不用再处理 |
| `done` / `idle` | 走摸底、还没发"开始"的 agent：读 `<slug>/<name>.survey.md`，按 5.1 处理。其他情况读 `~/.drover/<slug>/<name>.md`（完成协议要求 worker 把报告写进这个文件，对话里只回复路径和 status，不再写第二遍）；没有这个文件就 `herdr agent read <name> --source recent-unwrapped --lines 60` 看屏幕，判断是"做完没写文件"还是"没开始"：前者用 `prompt --text "按完成协议把报告写到 <文件>，在对话里只回复路径和 status"` 让它补写文件，后者按 stalled 处理 |
| `unknown` 持续 > 2 分钟 | read 屏幕：还在跑就继续等；像是崩了或退到 shell 按 `gone` 处理 |
| `gone`（agent 退出） | `herdr pane read <pane_id> --source recent --lines 80` 看退出原因；用原参数加 `--resume` 重新执行 `agent-start`（按它记下的会话 ID 续；没记下的 claude 续 `--continue`，codex 续 `resume --last`），并 prompt 它接着做；重启失败 2 次报告用户 |
| `released` | 被释放的 worker（第 9 节"pane 清理"），只在 watch 启动时和 `--once` 显示：不用处理。它在 herdr 里没有名字了，`herdr agent read / send-keys / focus <名>` 会报 agent_not_found：要看它的屏幕用 `herdr pane read <pane_id> --source recent --lines 80`，要它接着做直接 `drover prompt` / `brief --send`（自动在原 pane 续上，返回里 `resumed: true`） |
| `working-no-output(Nm)` | agent 在 working，但屏幕输出已经 N 分钟没变（计时行、轮换的 Tip 不算），也没在跑命令（默认阈值 5 分钟，之后每 5 分钟报一次，`--quiet-minutes` 可改、0 关闭）。多半是卡在一次模型调用上：实测 Codex worker 改完代码、测试也过了，却停在 working 不写报告，过了十几分钟（working-no-diff 要 20 分钟才报）。处理：`herdr agent read <name> --source recent-unwrapped --lines 60` 看最后一次动作。活已经干完只差报告，或者明显停住了，就 `herdr agent send-keys <name> esc`，再 prompt "先汇报当前进度，然后接着做；做完了就写报告"。Claude 的 spinner 上 token 数还在涨，说明在做大段推理，再等一轮 |
| `working-no-diff(Nm)` | agent 在 working，但它的 worktree 已经 N 分钟没有任何改动（HEAD、diff、未跟踪文件都没变；默认阈值 20 分钟，之后每 20 分钟报一次，`--stall-minutes` 可改、0 关闭）。只是提示，跑长测试、读大量代码时也会这样：`agent read` 抽查进展（不打断）；仍在推进就继续；卡死则 `herdr agent send-keys <name> esc` 后发 prompt "继续之前的任务，先汇报当前进度" |
| watch 到期（Monitor 到期 / `EVENT timeout`） | 重新挂，继续 |

拿到报告后按 status：

- `DONE` → 按第 6.1 节验收，全部通过才算 DONE。不通过 → 把具体缺口（哪条完成证据没做到、哪个 verify 失败、哪个文件哪个函数缺什么证据）发给 agent 补，最多 2 次。
- `PARTIAL` / `FAILED` → 按第 6.2 节先判断原因再重试。
- `NEED_INPUT` → open_questions 先由你回答：能从任务、代码、用户历史指令推断的直接答复 agent 并记录假设；只有触碰第 7 节"必须升级"的问题才问用户（提问方式见附录；编排者模式写 rollup），拿到答案后转给 agent。

所有 agent 都拿到 DONE（或确认无法继续）才算追踪结束。多 agent 并行追踪，一个完成不等于全部完成。

### 6.2 失败按原因重试

PARTIAL / FAILED 时先读报告和屏幕（`herdr agent read <name> --source recent-unwrapped --lines 200`）判断原因，不要一律"让同一个 agent 再试"：

| 原因 | 判断依据 | 处理 |
|---|---|---|
| 压缩后出错、请求太大 | 被自动压缩之后出错：忘了任务书或你发的文件里定的事、反复做同一步；或者请求太大被接口断开（报请求过长、经网关迟迟不出被断开）。屏幕显示快满、被自动压缩过，本身都不算：worker 按任务书边做边记进度文件、压缩后先重读，照常等它做完（编排者模式"你自己的上下文"，同一条） | 先把剩下的拆小，在同一个 worktree 开新 agent（`agent-start --split-from <旧 pane> --wt <WT_PATH>`，名字加 `-2` 这类后缀）；`brief` 的任务段写清已完成的部分（文件、函数、测试，可以引用旧 agent 的进度文件 `<旧名>.progress.md` 和报告路径）和剩下要做的 |
| 进程退出、连接断开 | watch 出 `gone`，或 pane 里回到了 shell（`watch --once` 显示 `released` 的不算：那是释放的，照常 prompt 就会续上） | 走事件表的 `gone` 流程（`agent-start --resume`），续上之后 prompt 它接着做 |
| 工具报错或原地打转 | 同一个错误连续两轮出现，或连续两轮没有新进展 | 换 kind：claude 换 codex、codex 换 claude，在同一个 worktree 开新 agent（`--split-from`），brief 里写清前一个 agent 卡在哪 |
| 需求理解偏了 | 改动方向和目标（第 1.1 节）或任务书不符 | 先分清是谁偏了：agent 偏离了任务书 → 发纠正，写明哪里偏了、正确的是什么；任务书本身偏离了用户意图 → 按第 1.1 节把证据和新的理解给用户看，用户定了再发纠正 |
| 其他（缺信息、环境问题） | — | 给出具体指引，prompt 同一个 agent 继续 |

- 每次重试都在状态文件记一行：第几次、判断的原因、怎么处理的。
- **同一个任务两次重试仍失败**（换过 agent 也算在内）：停下来重新规划（拆小、换方案或换拓扑），然后向用户汇报原因和新方案，不再继续重试。
- 换 agent 后，确认旧 agent 的报告已记进状态文件，按第 9 节"pane 清理"关掉它的 pane。

## 7. 阻塞决策表（你替用户做决定）

用户的明确授权：**大部分审批直接批准，不要来回找用户**。

**直接批准 / 自行回答**

- 文件新建、编辑、移动；删除临时文件、构建产物、缓存、worktree 内自己生成的文件
- 任何未授权的 bash 命令，只要是常规开发操作：安装依赖、构建、测试、lint、格式化、启动本地服务、curl 本地或公共只读地址、git 只读命令（status/diff/log/show/blame）、worktree 内的 git checkout 文件。`git stash` 不在其中：同一个仓库的所有 worktree 共用一个 stash 栈，并行的 worker 会 pop 到别人的改动（真实任务里踩过），要暂存让它 `git diff` 导成 patch 文件
- 读取 worktree 外的文件
- agent 提出的实现选型问题：按任务意图和仓库现有约定选，理由记到状态文件
- claude 弹窗优先选 "Yes, and don't ask again for … this session" 这类免重复选项（限常规开发命令）；一次性删除类只选 "Yes"；前缀是会改状态的程序（`drover`、`herdr` 的写子命令、git 写操作、podman / docker / kubectl、安装脚本）也只选 "Yes" 批单次：不再询问放行的是整个前缀，而且 Bash 命令的这一条会存进仓库主检出根目录的 `.claude/settings.local.json`（worktree 里批的也存到主检出，[官方文档](https://code.claude.com/docs/en/permissions)），之后这个仓库所有 worker 同前缀的推送、删除都不再弹框
- codex 审批同理：选 "Yes" 或 "Yes, and don't ask again for this session"
- herdr 重启后 drover 起的 claude 停在 "Adding a new directory" 信任框上（问 `~/.drover/<slug>` 或 `~/.drover`）：后台维护（`drover upkeep`）一分钟内会自动批，先等一轮 watch 再看；还在就照下面的方法批（光标移到 "Yes, add it" 再回车。不能直接回车：光标默认在否定项上，新版 Claude Code 是不带这个目录起来、它之后写不了报告，旧版是退出；也不能按 Esc：claude 会退出）。这个框 herdr 不一定报 blocked（Claude Code 2.1.337 的框 herdr 0.9.5 报 idle，watch 跟着报 idle / done）：刚被拉回的 claude 发话没反应（`agent_prompt_stalled`）时先读它的屏幕
- 探测 / 调研用的 worktree（不交付改动）：报告记进状态文件后用 `drover cleanup --probe` 删（第 9 节"pane 清理"）

**必须升级给用户（等答复；提问方式见附录，编排者模式写 rollup）**

- git push / force push / 删远程分支 / 改 git 历史
- 删 worktree 或本地分支：用户说"清理"或"收尾"就是同意删 `drover cleanup` 核实通过的（内容都交付到这个任务推过的远端分支里、里面的 agent 没在干活；集成时解冲突改写过的条目提交按集成记录认，删之前存 patch）；核实不过的照旧问，不手工删（不自动删，推送后也不删）
- 数据库写操作：迁移、DDL、生产或共享环境的数据修改、Supabase apply_migration
  - 例外：仓库规范（仓库里的 `AGENTS.md` / `CLAUDE.md`，第 2 节第 1 步）或仓库 playbook（第 2 节 `drover playbook --repo <仓库>`）写了迁移授权例外的，按它做：哪些环境、由谁在什么时候执行、执行前后核对什么，都以它为准（没写步骤的按 integrate.md 第 4 步的默认步骤），给 worker 的约束写进"不做"。它没覆盖到的写操作仍要升级；例外只对写了它的仓库有效。
  - 生产只走发布流程（随代码发布由仓库的 CI / 部署执行），不在本地对生产执行迁移。
  - 改数据（清理数据、改记录）不在任何迁移授权里，一律升级给用户：迁移授权只管执行提交进仓库的迁移文件。
  - worker 不执行迁移、不写共享 / 生产数据库，`brief` 的固定约束里已经写了；迁移由你按 integrate.md 第 4 步执行。
- 表结构变更：设计里有就问，不等到执行（核心原则"表结构变更先问用户"）；worker 在摸底或 NEED_INPUT 里问要不要加表、加列、加索引的，也不替用户答。上面的迁移授权例外只管执行，不管这一条。
- 部署、发布、发消息/邮件/审批、调用有副作用的外部服务、付费操作
- 删除 worktree 之外的非临时文件、`rm -rf` 目标不在 worktree 内、`sudo`、改全局配置（~/.zshrc、系统设置、其他仓库）、全局安装或升级工具（如 codex 的升级提示）
- 需求本身的歧义会导致交付物完全不同，且无法从上下文判断

回答弹窗的方法：先 `herdr agent read <name> --source visible` 看清选项和**光标当前在哪一项**（Claude Code 用 ❯、codex 用 › 标记）；用 `herdr agent send-keys <name> <key>` 发 `down` / `up` 移到目标项再发 `enter`，或发数字 / `esc`；自由文本回答用脚本的 `prompt` 子命令。永远先读再按键，不盲发回车：默认选项不一定是你想要的。

watch 报 `blocked`，读屏却没有确认框、最后一行内容的末尾只有一句 "Waiting for your answer…"：确认框还在，只是滚出了屏幕（Claude Code 2.1.337，确认框弹着的时候画面被往上翻了；herdr 这时报 idle，watch 是按这句提示报的 blocked）。先把它翻回来再读屏，看清问的是什么再按上面的方法批，不要没看清就按键。翻法是给那个 pane 发 PageDown 的原始序列（ESC 字符后面跟 `[6~`），一次翻半屏，多发几次，到读得到 "Do you want to …?" 和选项为止。herdr 的 `send-keys` 不认 pagedown 这类键名（报 `invalid_key`），`pane send-text` 发的是字面文本、不认 `\x1b` 这类转义写法，ESC 字符得由调用方给，实测能用的两种：把 `import subprocess, sys; subprocess.run(["herdr", "pane", "send-text", sys.argv[1], "\x1b[6~"])` 写成脚本文件，再 `python3 <脚本> <pane_id>`（优先用这种）；或者直接 `herdr pane send-text <pane_id> $'\x1b[6~'`（zsh、bash 都发得出去，但 `$'…'` 这种写法在 Claude Code 的 Bash 里可能触发不能加白名单的审批、要人工批一次，会不会触发没测过）。翻不回来就读那个 agent 会话记录里最后一条没有结果的 tool_use（就是在等确认的那次调用）。另见 docs/troubleshooting.md "其他"里讲这种屏幕的那一条。
