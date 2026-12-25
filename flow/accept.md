# 验收、pane 清理（第 6.1 节，第 9 节"pane 清理"）

这一份是编排者流程主干（`~/.drover/pkg/flow/dispatch.md`）第 6.1 节和第 9 节"pane 清理"拆出来的，走到这一步时读：worker 报完成（DONE）以后、动手验收之前；要释放 worker、关 pane、删探测 / 调研 worktree 时。节号和主干连着编，这里没有的节在哪一份，看主干开头的目录。

### 6.1 验收

每份 DONE 报告都走一遍，包括复审后修复、重新交回的报告。验收看 worktree 里的实际改动和脚本重跑的结果，不只看 agent 的自述。

完成证据里带命令的（brief 的 `--evidence-cmd`）由 `accept --slug --name` 自动当 verify 跑；再从报告的 verification 里补关键命令（相关测试、tsc、lint、构建），写成相对 worktree 的命令传给 `--verify`，和证据命令字面相同的只跑一次。相关测试：JS 仓库用 `vitest run --changed <BASE_SHA>`（按 import 关系跑受影响的测试，比只跑 worker 点名的文件多抓间接影响，又不用跑全量），Python 跑相关测试文件；lint 只查改动的文件。改动碰到测试配置、依赖、全局 setup 这类影响所有测试的文件时，才放宽范围（vitest 的 `--changed` 遇到 `package.json`、vitest / vite 配置变化本来就会跑全部）。改动没被任何测试引用（只改了文档，或写了功能没写测试）时 `--changed` 一个测试都跑不到、退出码却是 0（vitest 带 `--changed` 默认 passWithNoTests），accept 会判不通过：换一条能证明这次改动的命令（补测试、点名相关测试文件），只改了文档的不放测试命令。**条目验收不跑全量测试、全量 lint**，全量留到第 9.1 节集成时跑一次：

```bash
~/.drover/bin/drover accept --wt <WT_PATH> --base <BASE_SHA> --slug <slug> --name <agent名> --brief [--verify "./.venv/bin/python -m pytest tests/test_x.py -q"]...
```

`--name` 要配 `--slug`：读 `<slug>/<agent名>.evidence.json`（它是别的 worktree 的就报错），存档默认是 `<slug>/accept-<agent名>.json`（一个条目一份，不互相覆盖；`--save` 可另指）。旧版 brief 没留证据清单的，`evidence` 写明"没有证据清单"、只跑 `--verify`。不带 `--name` 的老写法（`--save` 任意路径）照旧。

`--brief` 只在屏幕上打印摘要：文件数、删除数、新文件数、diff 汇总、图谱风险和无测试覆盖的函数、复杂度要处理的函数、每条 verify 的结果、证据逐条的结论（`evidence`）、worker 的 heavy 流水（`worker_runs`）。完整结果在存档里，要看改动清单、图谱全文或 verify 的输出尾部时再去读，不要整份读进上下文。

仓库基线本来就有失败的命令（全量测试、全量 lint）放 `--verify-baseline` 和上游比失败条目，这是集成检查的用法，说明在 integrate.md 第 3 步；条目验收只跑相关命令，一般用不到它（相关测试碰上了主干本来就失败的用例，把这条相关测试命令改放 `--verify-baseline` 就行，不要因此换成全量）。

`--verify` 在 worktree 里重跑、不经 shell（shlex 拆分），所以不能用管道、`&&`、重定向，带 `VAR=值` 的写成 `env VAR=值 <命令>`；每条默认超时 1800 秒（`--verify-timeout` 可改，只算执行、不算排队）。多条 `--verify` / `--verify-baseline` 默认同时交给调度，结果按传入顺序；前后有依赖的（先 build 再查产物、两条命令写同一个产物目录）加 `--serial` 逐条跑。图谱步骤失败不影响其他输出（`graph.ok: false` 并带 `error`）。`--integration` 是集成检查（integrate.md 第 3 步），条目验收不要加。accept 依次做了什么、存档里记了什么，见 docs/reference.md 的 accept。

verify 命令在脚本里跑，不会触发审批；但测试多的命令（比如集成检查的全量测试）可能超过宿主单条命令的时长上限（Claude Code 的 Bash 是 10 分钟），预计会超时就放后台执行 accept（见附录），等完成再读结果。

**重命令排队**：`--verify` 的每条命令和建图都经 `drover heavy` 的调度，机器还有余量就马上跑，真满了才排队（调度规则见 docs/reference.md 的 heavy）。排过队的条目带 `lock_waited_seconds`（主命令、vitest 的单独重跑、基线上那一步排队秒数之和）。worker 的测试、lint、类型检查、构建一律经 `drover heavy -- <命令>` 进同一套调度（brief 里写明了）。全机现在谁在跑、谁在等、整机实测忙多少、heavy 占多少 / 容量：`drover heavy --status`。

**偶发失败自动复核**：vitest 有失败时，accept 把失败所在的文件在同一个 worktree 上单独重跑一次，以单独跑的结果为准：单独跑不复现的不算失败（`--verify-baseline` 时不算新增），仍然失败的照常判。看的是能不能复现，不看报错是超时还是断言。整套里失败、单独重跑没复现的文件列在 `flaky_files`，重跑的命令、退出码、计数在 `isolated_rerun`（什么时候不重跑、重跑的结果什么时候不算数，见 docs/reference.md 的 accept）。汇报时把 `flaky_files` 列出来：这次改动自己引入的间歇性失败（比如新写的测试不稳）单独重跑碰巧通过也会在里面，脚本分不出来。

**没有测试真的跑不算通过**：认得出是 vitest / pytest / mvn（surefire）的输出时，脚本数实际跑了几个；退出码 0 却一个都没跑（没找到测试文件、全部跳过、被 `-k` / `-t` 筛光）判不通过，`note` 写明。认不出的命令（tsc、build、脚本）照旧只看退出码。

**读验收结果**：`--brief` 的每条 verify 已经带 `tests`（通过 / 失败 / 跳过 三个数，认得出测试框架时才有）和 `counts`（计数行：vitest 的 "Test Files / Tests"、pytest 和 selftest/run.py 的汇总行、mvn 的 "Tests run"）。要再看存档用 `drover accept-summary <存档> [--tail N] [--all] [--diff-stat]`，不要自己用 jq 读：slug 里带 `import` 之类的词时，jq 会被判成加载模块、弹无法加白名单的强制审批。

按输出判断：

1. **验证命令**：`verify` 里每条有 `exit_code`、`seconds`、`summary_line`（输出最后一行，如 pytest 的 "N passed"）、`tests`、`counts`、`output_tail`。**`verify_failed: true` 就是验收不通过**（`ok` 仍是 true，只表示脚本本身没出错）：把失败的命令和 `output_tail` 发给 agent 修。
2. **完成证据逐条核对**：`evidence.summary` 是"证据 N 条 / 有命令 M 条 / 通过 K 条 / 只能看自述 X 条"，`evidence.items` 是每条的结论（通过 / 失败 / 只能看自述）。失败的按第 1 项发回；只能看自述的对照报告的 verification、`worker_runs` 和证据目录逐条找到对应的结果，能写成命令的让 agent 补成命令（下一轮 brief 带上）；缺哪条就让 agent 补哪条。`evidence.items` 是 null（旧版 brief）时对照状态文件最后一个 brief 段人工对。
   - 对应"用户定的（原文）"的证据（说明里写了"对应用户定的第 N 条"）：拿实际结果（截图、接口响应、diff）对任务书里的用户原文，不是对你在"要做的"里的转述；"用户定的"哪一条没有证据对应，也按缺证据补。agent 偏离了就发回；任务书本身就和原文对不上的，按 6.2"需求理解偏了"处理（偏的是任务书：用户的意思以原文为准，照原文发纠正，不用再问用户；原文本身有歧义、照原文做不了的，才按第 1.1 节给用户看）。
   - `worker_runs`：worker 经 heavy 跑过的验证（流水在 `<slug>/heavy-runs.jsonl`，记法见 docs/reference.md 的 heavy），`passed_on_current` 是在现在的代码上通过过的命令，`red_then_green` 是同一条命令先失败后通过的。报告 verification 里引用的流水号（`#N`）在这里对得上。只列事实，不参与判定；没有流水时 `note` 写原因。
3. **改动和报告对得上**：`status_porcelain`（标记前的状态）非空且与 changed_files 一致。报告的 `external_api_changes`、`db_changes` 对照 diff 核对（路由 / 控制器、请求和返回结构、实体和迁移文件），漏写的让 worker 补。
4. **新文件**：`intent_to_add` 是脚本用 `git add -N` 标记的新文件。只登记路径、不暂存内容，不算提交；标记后 `git diff` 能显示新文件，用户看 diff 时不会漏。已经删除的跟踪文件会显示成暂存的删除（`D `），和删除本身一致，不用处理，agent 问起时这样答。汇报时告诉用户做过这一步。
5. **图谱**（`graph.ok: true` 时）：`graph.brief` 记为 GRAPH_CONTEXT，追加到状态文件。
   - `graph.changed_files` 比 changed_files 多：多出来的是越界改动或临时文件，让 agent 说明理由或撤回。
   - `graph.untested` 里的函数连间接调用到它的测试都没有。对照 verification：既没有测试、也没有实际运行覆盖到的，让 agent 补测试，或补一条能用 accept 重跑的命令（一条命令证明不了的写成证据目录里的脚本）。
   - `graph.risk_score` 只用来排阅读顺序，不当作通过与否的阈值。
   - `graph.ok: false` → 状态文件记 `[图谱不可用: <error>]`，用其他几项完成验收，不阻断。`graph.skipped: true` 是 `--integration`（或 `--no-graph`）跳过的，不是不可用。
6. **复杂度**（`complexity`，crapper 只算圈复杂度、不跑测试）：只看这次改动碰到的函数，圈复杂度 ≥ 10 的分两类。依据：crapper 的 CRAP = CC² × (1 − 覆盖率)³ + CC，覆盖率 100% 时 CRAP 就是 CC，所以 CC ≥ 10 的函数测试写得再全也到不了编码规范要的"CRAP 10 以下"。
   - `complexity.over`：新函数，或者比 BASE 上同名函数更复杂（`base_complexity` 是 BASE 上的值）。worker 要么拆开，要么在报告里写不拆的理由（和第 5 项"没测试的函数要么补测试、要么写理由"同一种约束）；两样都没有就发回。
   - `complexity.already_complex`：本来就这么复杂、这次没变得更复杂，只作参考，不要求处理。
   - `complexity.skipped_files`：crapper 不分析的文件（文档、测试、没有扩展名的脚本），不用管。
   - `complexity.ok: false` 带 `error`（"测不了：…"：没装、语法包下不来、出错）→ 状态文件记一行，同时写进汇报"验证"里"复杂度、重复"那一行（写法见 report.md 的"验证"一段），**不算不通过**；`skipped: true` 是开关关了（config 的 `quality_tools`），那一行写"关了"。
7. **读 diff**：先看 `diff_stat` 全貌，再用 `git -C <WT_PATH> diff <BASE_SHA> -- <文件>` 读 `graph.untested`、`complexity.over` 里的函数和核心改动的 diff 本身。
8. **层次与简洁**：读 diff 时按根治三问看：改在产生问题的那一层了吗？新增的分支、特例、兜底、回落、兼容字段、名单、阈值，每一处能不能删掉或换成现有链路，写得出依据吗（现有调用方、数据）？答不上就不通过：发回 worker，或按 report.md 里 rollup 的写法交用户定。报告里的已知限制和目标冲突的（比如目标覆盖 10 种语言、判定只覆盖中英），也算答不上。
9. **客观核对**：只核对下面这些能对上证据的；"最小改动""先定数据结构"这类靠判断的原则写在编码规范里给 worker 照做，不当验收门槛。编码规范的文件见第 2 节 `drover playbook` 输出的 `coding_rules`：包默认的 `flow/coding-rules.md` 开着时（`default_coding_rules.enabled`）排第一，按整份核对（`default_coding_rules.sections` 只说明任务书带了哪几节，没带的那节照样核）；团队 profile、个人覆盖的排在后面，冲突时按后面的和仓库自己的规范（`AGENTS.md` / `CLAUDE.md`）。
   - **改 bug 的**：回归测试"改之前失败、改之后通过"要有记录：`worker_runs.red_then_green` 里有这条命令（通过那次在现在的代码上），或报告引用的两条流水号在 `worker_runs` 里对得上；只有一句自述、流水里没有的发回补。
   - **测试测的是行为**：像使用者那样调用代码、检查使用者看得到的结果；每个函数都返回空时还能通过的就是假测试（编码规范通用原则的"测行为，不测实现"）。
   - **没有只为躲崩溃的兜底**：第 8 项已经查过，不重复。
   - **没留死代码和注释掉的代码**。
   - **含 DDL 的改动**（手写 SQL、迁移文件、ORM 模型、启动期自动建列脚本）：先看用户批过没有：diff 里每处表结构变更（表、列、索引）都对得上任务书"用户定的（原文）"里的一条，多出来的不通过（让 worker 撤掉；确实需要的先问用户，核心原则"表结构变更先问用户"）。再按编码规范的 MySQL 一节和仓库规范逐条核对：表名列名不用关键字、每列 COMMENT 和 DEFAULT、表 COMMENT、索引名前缀（普通 `idx_`、唯一 `uniq_`）且手写 SQL、ORM、启动期自动建索引脚本三处一致。
   - **改了 Java 的**：按编码规范的 Java 一节核对：不内联全限定类名、不用嵌套类和内部类。

   不符合的发回 worker 改。

claude worker 验收通过、不是马上还要给它派活的（比如等着发复审的修复）：`~/.drover/bin/drover release --name <agent名>` 释放它；codex worker 不放（第 9 节"pane 清理"）。

**规矩 ↔ 谁强制**：本节每条规矩由谁把关。"脚本"的违反了会在 accept / review 的结果里直接判不通过或拒绝；"文字"的只有你照做，漏了没有任何东西报错。

| 规矩 | 谁强制 |
|---|---|
| 验证命令失败就不通过（第 1 项） | 脚本：accept 的 `verify_failed: true` |
| 认得出的测试框架一个测试都没跑就不通过 | 脚本：accept 把这条 verify 判失败，`note` 写明 |
| 带命令的完成证据要重跑（第 2 项） | 脚本：`accept --slug --name` 读 `<agent名>.evidence.json` 自动跑，结论在 `evidence.items` |
| vitest 失败时单独重跑失败的文件，不复现的不算失败 | 脚本：accept 的 `isolated_rerun`、`flaky_files`（汇报里列出 `flaky_files` 是文字） |
| 验收没过、或验收之后又改过，不起复审 | 脚本：review 拒绝（存档的 `verify_failed`，worktree / HEAD / 改动指纹核对） |
| 只能看自述的证据逐条对上结果（第 2 项） | 文字（脚本只标"只能看自述"） |
| 用户定的每条至少对应一条完成证据，结果对用户原文、不对转述（第 5 节"用户定的（原文）"、第 2 项） | 文字（`brief` 不检查这一节，accept 不认得哪条证据对应它） |
| 改动和报告对得上、没有越界改动（第 3、5 项） | 文字（脚本只给 `status_porcelain`、`graph.changed_files`） |
| 报告的对外接口变更、数据库变更和 diff 对得上（第 3 项） | 文字 |
| 无测试覆盖的函数补测试或可重跑的命令（第 5 项） | 文字（脚本列 `graph.untested`） |
| 新函数圈复杂度 ≥ 10 要拆或写理由（第 6 项） | 文字（脚本列 `complexity.over`） |
| 层次与简洁（第 8 项） | 文字 |
| 改 bug 的回归测试先红后绿有记录（第 9 项） | 文字（脚本列 `worker_runs.red_then_green`，不参与判定） |
| 测行为、无死代码、DDL / Java 规范（第 9 项） | 文字 |
| 表结构变更都对得上"用户定的（原文）"（第 9 项） | 文字（accept 不认 DDL） |
| 条目验收不跑全量测试、全量 lint | 文字 |
| 读验收结果用 `accept-summary`、不自己拼 jq | 文字 |

原则：同一条文字规矩第二次被漏，就改成脚本检查（accept / review 的判定或报错），并删掉正文里这段说明；不再为它往正文里加文字。

### pane 清理（第 9 节，用完的 pane 要关）

只关自己开的 pane，用 `herdr pane close <pane_id>`。workspace 不关（它和 worktree 对应），所以不关 workspace 里最后一个 pane。

- **复审 pane**：`collect` 存档后自动关闭（见 review.md）。
- **临时 pane**（探测、调试用的）：用完立即关闭。
- **被接替的主 agent**：同一个 worktree 换了新的主 agent 时（例如后续任务新起了 agent），把旧 agent 的报告确认已在状态文件里，然后关掉它的 pane。
- **当前主 agent**：pane、worktree、分支、workspace 留到用户说"清理"或"收尾"（那时 `drover cleanup` 删 worktree 会关掉它的 workspace；核实里面的 agent 没在干活才删，见 wrapup.md；它是 workspace 里最后一个 pane 时不单独关 pane）。claude worker 的进程不留：验收通过、不是马上还要给它派活的就 `~/.drover/bin/drover release --name <名>`，只退它的 agent 进程（连同 MCP 子进程，一个 claude worker 几百 MB）；没释放的闲置 10 分钟后也会被自动释放。上下文不丢：之后照常 `drover prompt` / `brief --send`，会先在原 pane 按会话 ID 续上再发（"这里不对，再改一下"这类后续照旧直接发）。codex worker 验收后不 release，进程留到收尾：codex 放了以后续上常常失败（见 `drover release --help`）。
- **探测 / 调研 worktree**（不交付改动的，探测、调研、测性能用）：报告记进状态文件后就删，不用问：`~/.drover/bin/drover cleanup --slug <slug> --probe --wt <WT>`。本地独有的提交和没提交、没被忽略的改动先存成 patch 到 `~/.drover/<slug>/probe-*.patch`（返回的 `patches`，存成了才删），patch 路径记进状态文件；里面的 agent 在 working / blocked 照样不删。要复用的（后面某一步还要接着测），状态文件里写明哪一步用、用完就删。
- 汇报里列出还开着的 pane 和原因。
