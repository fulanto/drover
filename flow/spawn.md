# 派 worker：建 worktree、装依赖、启动 agent、下发任务、摸底（第 3、4、5、5.1 节）

这一份是编排者流程主干（`~/.drover/pkg/flow/dispatch.md`）第 3、4、5、5.1 节拆出来的，走到这一步时读：计划写好以后、建 worktree 之前（要不要摸底按 5.1 的标准判断）；worker 摸底停下，要处理摸底结果时。节号和主干连着编，这里没有的节在哪一份，看主干开头的目录。

## 3. 建 worktree 和装依赖（每个条目一个，分支 `task/<slug>-<条目>`）

### 3.1 建 worktree

```bash
~/.drover/bin/drover wt --repo <仓库路径> --branch task/<slug>-<条目> --label "<仓库名>:<slug>-<条目>" --slug <slug>
```

条目名用简短的英文 kebab-case（如 `voice`、`admin-list`）。一个仓库只有一个条目时也带条目名，和编排者的集成分支 `task/<slug>`（第 9.1 节）区分开。

`wt` 已有同名分支的 worktree 就复用；新建前先同步源仓库主检出（fetch 上游，主检出干净且落后时只快进，不硬覆盖），worktree 从远端最新起：主检出有改动、分叉时不动它，worktree 改从上游起并在 `warnings` 里报出。worktree 跟着主检出所在的分支走，不切主检出的分支；要从别的线起时传 `--base`（远端分支 fetch 后用，本地分支名 / sha 照用）。`--no-sync` 不 fetch、不动主检出（旧行为，只在 fetch 失败、确认要用本地已有的代码时用）。同步、起点、复制本地文件（`.env*`、被忽略的规范文件、`.worktreeinclude`）的细节见 docs/reference.md 的 wt。

**新一轮的起点**：这个任务在这个仓库推过之后（多轮任务），`wt` 按推送记录定起点，并核实上一轮推到远端的提交都在起点里。`round_check` 拒绝（`ok: false`）时，`error` 原样写进 rollup"需要你决定"，先读 `~/.drover/pkg/flow/integrate.md` 的"新一轮的起点"。

从输出里取：

- `workspace_id`、`worktree_path`（下文 WT_PATH）、`pane_id`、`branch`。
- `branch_renamed_from` 非空 → 分支被改名了，汇报时说明。
- `reused: true` → 复用了已有 worktree：BASE_SHA 沿用状态文件里原来的；没有记录才用 `head_sha`，并在汇报里说明。`reused: false` → `head_sha` 就是 BASE_SHA。BASE_SHA 是第 6.1 节验收的对比基准（agent 按要求提交过也能看到全部改动）。
- `source_sync`：主检出同步的结果（`status` 和中文 `reason`；各个状态见 docs/reference.md 的 wt），要汇报的都会进 `warnings`。`base_ref` 是实际用的起点。
- `warnings` 非空 → 在汇报里提一句：主目录没更新（写上 `reason`，比如有没提交的改动、和上游分叉）、worktree 带着主目录没推送的提交、没法判断上游（含上游在远端已删）、主目录不在远端默认分支上（worktree 跟着主目录的分支走；用户要从默认分支起，就重建并传 `--base origin/<默认分支>`）、用了 `--no-sync`。主目录怎么处理由用户决定，不要替用户 reset / stash / 切分支；用户处理好之后，下次建 worktree 会自动快进。`--dry-run` 的 `warnings` 只有不用联网就知道的那几条（不在默认分支上、`--no-sync`）。
- `ok: false` 且 error 是 fetch 失败：先当网络 / 认证问题处理，过一会儿重跑；确认要用本地已有的代码建时才加 `--no-sync`，并在汇报里说明起点可能不是远端最新。
- `ok: false` 且 error 说需要信任仓库：脚本只对主工作台（config 的 `workspace`）下的仓库自动加 `--trust-repository`，其他位置先问用户。
- `source_workspace_opened` 非空：源仓库的 workspace 本来是关着的，herdr 建 worktree 时会自动把它重新打开，worktree 的 workspace 要挂在它下面。把这个 ID 记进状态文件，任务收尾时关掉（见 wrapup.md）。

约定：

- 条目 worktree 从远端最新起（原因：几次发布后主目录会停在旧提交，从它新建的 worktree 都从旧代码起步）：新建前 `wt` 自动 fetch 上游、快进主检出，主检出有改动或分叉时不动它、worktree 改从上游起并在 `warnings` 里报出。不切主检出的分支。worker 照旧不 fetch / rebase（brief 里写明了）；同步上游在集成时再做一次（第 9.1 节），各条目不各自 rebase。
- 所有仓库统一用 herdr 默认目录 `~/.herdr/worktrees/<仓库名>/...`（统一由 herdr 管理），路径以返回的 `worktree_path` 为准。仓库规范（CLAUDE.md / AGENTS.md）或仓库 playbook（第 2 节）对 worktree 位置有要求时按它：允许这个位置的照常用；只允许仓库内目录的，加 `--path <目录>` 并在汇报里提一句。

### 3.2 装依赖

```bash
~/.drover/bin/drover deps --repo <仓库路径> --wt <WT_PATH> --save ~/.drover/<slug>/deps-<仓库名>.json
```

依赖在 worktree 里独立安装，不软链源仓库的 `node_modules` / `.venv`：经软链安装会把包装进源仓库（主检出的 dev server 跟着变），依赖有变化的分支也会悄悄用到旧版本。各语言怎么装、依赖清单没变时跳过，见 docs/reference.md 的 deps；依赖清单变了重跑 `deps` 就会重装（integrate 摘进改依赖的条目、push rebase 后上游改了依赖时都是这样）。

输出的 `summary_for_prompt` 由第 5 节的 `brief` 从 `--save` 的存档里读出来放进 prompt 的依赖一项（子目录里不自动装的 lockfile 也写在里面）；`has_failure: true` 时也写进汇报。agent 照样用 `./.venv/bin/python` 这类已在白名单里的相对路径命令。

每建一个就把 `workspace_id / WT_PATH / branch / pane_id / BASE_SHA` 和依赖结果追加到状态文件。

## 4. 启动 agent

agent 名：`[a-z][a-z0-9_-]{0,31}`，在 `herdr agent list` 中唯一。用 `<仓库名缩写>-<条目缩写>`（如 `web-login`、`web-admin`）；跨仓条目用 `task-<条目缩写>`。名字要给复审留出 `-rev` 后缀的长度。

```bash
~/.drover/bin/drover agent-start --name <agent名> [--kind claude|codex] --pane <pane_id> --slug <slug> [--effort <level>] [--model <完整模型 ID>] [--add-dir <其他 worktree 路径>]...
```

`--kind` 只在用户写了 `--agent`、或第 6.2 节换 kind 时传；不传时脚本用 orch.json 的 `default_kind`（主会话的宿主），返回的 `kind_source` 说明用的是哪个（`explicit` / `orch` / `caller`）。原因：默认写死 claude 的话，主会话是 Codex 时派出去的编排者和 worker 仍是 Claude Code。`--model` / `--effort` 不传时继承 orch.json 记的任务默认（宿主和编排者相同才继承），再按宿主使用明确 config；没有 Codex 任务快照时读取当前 caller 线程，读不到才用兼容内置默认。

脚本拼好宿主的启动参数（见 docs/reference.md 的 agent-start；codex 带关升级检查的开关，不弹升级提示），并自动处理启动时的已知弹窗（新目录信任弹窗；有没有弹窗它自己读屏认，不看 herdr 报的是 blocked 还是 idle，批了哪些在返回的 `startup_dialogs_handled` 里），启动几秒后再确认一次 agent 还活着；起好就把续命令报给 herdr（herdr 重启后按原参数拉回，会话变了由后台维护重报，不用你管）。起不来（`herdr agent start` 失败）时返回里的 `pane_output` 是 pane 最后的输出，先看它。

结果：

- `ok: true`、`status: idle` → 可以下发任务。`startup_dialogs_handled` 记录了自动处理过哪些弹窗。
- `status: gone` → agent 启动后又退出了，`pane_output` 里是报错，修正后在同一个 pane 重新执行。
- `status: blocked` 且带 `screen` → 不认识的界面，先读 `~/.drover/pkg/flow/track.md` 第 7 节，按决策表处理。

同一个 worktree 要换一个新 agent（第 6.2 节的换 kind、缩小范围重开）时，旧 agent 还占着原来的 pane，用 `--split-from <旧 pane_id> --wt <WT_PATH>` 代替 `--pane`：脚本在旧 pane 右侧新开一个 pane 再启动，返回新的 `pane_id`。旧 pane 按第 9 节"pane 清理"关掉。

## 5. 下发任务

任务 prompt 由脚本按固定模板生成，你只写"任务"一段和完成证据。

1. 用 Write 把任务段写到 `~/.drover/<slug>/<agent名>.task.md`，**按固定小节写**（`brief` 会检查：缺必填小节或小节是空的就拒绝生成，报错里带模板；标题按前缀匹配，"## 要做的（用户已定方案 A）"这类也算）：
   - `### 用户定的（原文）`（条目涉及用户定过的事时必写，放在最前面；没有就不写）：用户定过的事是 request.md 里写的用户已定的决定、主会话转来的用户答复、用户批过的 rollup 选项。照抄用户选的那个选项的原文（rollup 里那段选项文字，加用户答复的原话），一条一个编号（同一个任务的几份任务书用同一套编号，证据说明里"对应用户定的第 N 条"才不会两份各指一件；这套编号只在任务书和证据里用，rollup 里给用户看的用"已定"里的名字），注明出处（文件路径；rollup 会被整份覆盖，写明几点那一版、哪件决定的名字）。你的理解和实现做法写在"要做的"，不混进这一节。每一条至少对应一条完成证据（`--evidence`），证据说明里写"对应用户定的第 N 条"，验收拿结果对原文（6.1 第 2 项）。`brief` 不检查这一节（必填三节之外的小节原样收下），写没写、对没对上只靠你。原因：其余小节都是你的转述，转述会走样。出过的事：用户选的是"置灰 + '未开通'标签"，写给实现方的任务书成了"原位置灰带锁"，实现方照做，上线的快捷指令按钮上看得到小锁、看不到"未开通"三个字，没人报给用户。
   - `### 背景`（必填）：为什么要做、现状和已知事实；你核实过的写明怎么核实的。
   - `### 要做的`（必填）：范围，改什么、做成什么样、关键语义；根因核实过的写出做法，没核实的写嫌疑、由摸底定；并写明哪些可以由 agent 自己定。
   - `### 不做`（必填）：明确排除的，比如不改的模块和文件、不执行的操作（迁移、推送、写共享环境数据）。
   - `### 线索（需核实）`（可选）：history 查到的决定和坑、相关文件和接口位置。
   - `### 摸底时要写清`（带 `--survey` 时必填）：摸底产出要回答的问题。只点影响决策的问题（你没核实的现状、要先盘点才能定的范围、可能要用户拍板的选择），不要让 worker 逐条确认任务书写对的部分：摸底模板已经要求它把写对的部分一句带过，逐条确认只会把摸底撑长（实测有份摸底写了 33.7KB、生成 5 分钟）。

   不用写目标、工作目录、依赖、约束、完成协议，脚本会补。
2. 生成并发送：

```bash
~/.drover/bin/drover brief --slug <slug> --name <agent名> [--kind claude|codex] --repo <源仓库> --wt <WT_PATH> --deps-json ~/.drover/<slug>/deps-<仓库名>.json --task-file ~/.drover/<slug>/<agent名>.task.md --goal "<状态文件开头的目标>" --evidence "<完成证据 1>" [--evidence-cmd "<验收重跑它的命令>"]... --evidence "<完成证据 2>" [--wt-extra <仓库>=<WT_PATH2> --deps-json <它的存档>]... [--commit-allowed] [--survey] --send
```

`--evidence-cmd` 紧跟在它所属的那条 `--evidence` 后面（可以几条），写成相对 worktree、不经 shell 的命令（同 `accept --verify`），在主 worktree（`--wt`）里跑；别的仓库的命令写进证据说明，在那个 worktree 的 accept 里用 `--verify` 跑。人工操作类的证据不配命令，验收时算"只能看自述"。

`brief` 按固定模板拼出完整 prompt（开头是 `--goal` 给的用户目标，然后是任务段、完成证据、工作目录、依赖、约束、完成协议，编码规范按语言自动追加；模板写了什么见 docs/reference.md 的 brief），写到 `<slug>/<agent名>.prompt.md`，证据清单写到 `<slug>/<agent名>.evidence.json`（第 6.1 节 accept 读它），在状态文件末尾追加 `## brief：<agent名>（时间，kind，摸底：是/否）` 段，列出完成证据和命令（第 6.1 节逐条核对）。重新生成会再追加一段，以最后一段为准；同一个 agent 上一轮的任务书、报告、摸底先挪成 `.rN`，返工时上一轮的留着可查。你要定的是这几个开关：

- `--kind`：不传时按 `--name` 这个 agent 在 herdr 里的实际宿主写（agent 还没起时同第 4 节）。
- `--commit-allowed`：用户要求提交时才加，约束改成"可以在当前分支 commit，不要 push / 切分支 / 改写已有提交"。
- `--survey`：prompt 开头加"第一步：先摸底"，见 5.1。
- `--send`：写好后立刻发出，看到 agent 开工（working）就返回（正常 1 秒内，最多等 30 秒），返回值的 `sent` 和下面 `prompt` 的结果一样。`--dry-run` 只把生成的 prompt 放在输出里，不写文件、不发送，用来检查。
- 输出的 `warnings` 非空要看：比如依赖存档是 dry-run 的、某个 worktree 没有依赖存档、传的 `--kind` 和活着的 agent 对不上、团队 profile 配了但目录不存在、被忽略的规范文件本该已复制却没有（重跑一次 `wt`，同分支复用，就会补上）。

按 `sent.outcome` 处理（脚本带 `--until working`，看到开工或停下就返回，只为确认 agent 收到了）：

- `started` → 正常，agent 开工了，进入追踪。
- `settled` → 刚发出就停下了，按 `status`（idle / done / blocked）走第 6 节事件表。走摸底的任务停下是正常的，见 5.1。
- `timeout`（`ok: true`）→ 30 秒内 herdr 没报出新状态（少见），照常进入追踪；watch 长时间不出 `working` 再看屏幕。
- `agent_prompt_stalled` → 没真正开始。`herdr agent read <agent名> --source visible --lines 40` 看屏幕（常见是弹窗或输入框残留），处理后用 `prompt --file <slug>/<agent名>.prompt.md` 重发一次；仍 stalled 才报告用户。
- `agent_blocked` → agent 停在弹窗上，prompt 没发出去。先读 `~/.drover/pkg/flow/track.md` 第 7 节，处理弹窗后重发。

之后给 worker 的补充、纠正、用户的答复一律写成 `~/.drover/<slug>/` 下的文件，文件名以 `<agent名>.` 开头（如 `<agent名>.note1.md`），再用 `~/.drover/bin/drover prompt --name <agent名> --file <文件>` 发送；只有"开始""接着做"这类一句话的固定指令可以用 `--text "<消息>"`。原因：worker 也会被自动压缩，只在对话里说过的话可能丢（编排者模式"你自己的上下文"）；`prompt --file` 发出去的是文件内容、不带路径，任务书让 worker 压缩后重读这个目录下以它名字开头的文件，靠的就是这个文件名。

### 5.1 摸底（agent 先读代码，不动手）

摸底不是复述。复述是编排者对用户做的（第 1.1 节），检查"我读懂了用户"；摸底是让 agent 先核实任务书里的事实、盘点范围，检查"任务书写的和代码实际一致"。

**什么时候要摸底**（满足任一条）：

- 任务段里有你没核实过的现状描述：依赖仓库文档、history 线索、别的 agent 的报告；
- 范围要先盘点才能定，比如"清理没用的配置""找出所有调用点"；
- 跨仓库，或一个 agent 处理多个 worktree；
- 预计改动超过 5 个文件，或跨两个以上模块 / 目录。

**可以跳过**：改动集中在 1–2 个文件、你已经读过相关代码确认现状、完成证据能写成具体命令（例如复现明确的 bug 修复、补指定函数的测试）。判断结果和理由写进状态文件。

**流程**：

1. `brief` 加 `--survey --send`。prompt 是完整任务书，开头要求 agent 只读代码，把摸底结果写到 `<slug>/<agent名>.survey.md`（和代码不符的地方、范围盘点、打算怎么做、需要决策的问题），然后停下。模板里有篇幅要求：只写结论和证据位置（文件:行），不贴代码和输出，"不符""决策"两部分写全，其余控制在 100 行左右。需要更详细的盘点（例如逐项清单）就在任务段里写明要求和存放位置。
2. agent 停下（watch 出 `done` / `idle`）后读摸底结果，分两类处理：
   - **事实偏差**（任务书写错了测试目录、漏了某个调用点、文件已被删）：你直接定，写进给 agent 的"开始"消息。
   - **影响范围、行为或产品方向的问题**（要不要删某个功能、默认值改不改、线上值是多少）：整理成选项和你的建议交给用户，等用户答复。不要自己拍板。
   - 摸底暴露出你对用户意图的理解本身有问题时，回第 1.1 节重新复述给用户。
3. 用 Write 写"开始"消息：确认的清单、事实纠正、用户的答复（照第 5 节"用户定的（原文）"的写法：原话照抄、注明出处、接着编号，每条至少对应一条完成证据）、完成证据有变就写出新版本；用 `prompt --file` 发出。只写要 worker 照做的结论，不要求它在报告里重述摸底内容（报告按完成协议写，verification 逐条对完成证据就够了）。没有任何要补充的，可以用 `prompt --name <agent名> --text "摸底结果已确认，按任务书开始实施。"`。改过的完成证据同步改到状态文件的 brief 段。这时 agent 刚停下，`prompt` 一般返回 `started`；偶尔返回 `settled` + `done`（herdr 一般 1 秒内就报 working，实测有时要 10 秒），不代表没收到：继续用 watch 追踪，确认长时间没变成 working 再看屏幕。
4. 把状态文件 brief 段的"摸底结论：待处理"改成实际结果：你直接改掉的事实偏差、交给用户的问题和用户的答复。这些记录用来以后评估摸底这一步值不值。

背景：照着过时的仓库 CLAUDE.md 写 brief，会写错测试目录（比如 `test/` 被 gitignore，在用的是 `tests/`），agent 干活途中才自己发现；摸底能在动手前暴露这类问题。清理配置这类任务，摸底先盘点出全部配置键，要删改的交用户确认后才动手。
