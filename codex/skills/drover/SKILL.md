---
name: drover
description: drover 的派发流程，给编排者（orchestrator）/ 子编排者用：通过 Herdr 为每个条目建 worktree、启动 claude 或 codex agent、追踪到有结果、验收、在集成 worktree 里统一检查和推送。由 `drover orch-start` 起的编排者在开场消息里要求使用它；用户写 `$drover …` 时也用它。主工作台的主会话（工作目录是 drover 配置的主工作台、AGENTS.md 里有 drover 路由区块的那个会话）做路由时不要加载它：按 AGENTS.md 的步骤写 request.md、跑 `drover orch-start` 就够了，流程细节交给编排者。
---

# drover（Codex 入口）

流程正文只有一份：主干 `~/.drover/pkg/flow/dispatch.md`（drover 包里的 `flow/dispatch.md`，install.py 把包装到 `~/.drover/pkg`；Claude Code 的 `/drover` 命令 `~/.claude/commands/drover.md` 也软链到它），加上同目录下走到那一步才读的几份（`spawn.md`、`track.md`、`accept.md`、`report.md`、`review.md`、`integrate.md`、`wrapup.md`、`sub-orch.md`）。这个文件只告诉你在 Codex 里怎么用它们。

1. **完整读主干** `~/.drover/pkg/flow/dispatch.md`（分几段读完，不要只读开头），然后照它做；拆出去的几份不用先读，主干开头的目录写了走到哪一步先读哪份。开头 frontmatter 里的 `allowed-tools` 等字段是给 Claude Code 的，忽略。
2. 你跑在 Codex 里：正文里和宿主有关的做法（追踪 agent、向用户提问、长命令、子代理、沙箱、开始前要先读的规则和记忆）一律按本文件下面的 **「附录 B：Codex」**；被自动压缩后，本文件和主干一起重读。
3. 正文里的 `$ARGUMENTS` 是调用方给的参数：编排者是开场消息里"`$ARGUMENTS` 就是："后面那串（以 `--orch <slug>` 开头，子编排者还带 `--parent <slug>`）；用户直接写 `$drover …` 时是后面的文字。
4. herdr 技能在要直接操作 herdr（处理弹窗、读屏）之前才加载（第 0 节）：用 `$herdr`（`~/.codex/skills/herdr`；设了 `CODEX_HOME` 时在 `$CODEX_HOME/skills/herdr`。install.py 装的时候已有就不动，没有时软链到 `~/.claude/skills/herdr` 或用 `herdr --skill` 生成）；没列出来就直接读 `~/.codex/skills/herdr/SKILL.md`。
5. drover CLI 是 `~/.drover/bin/drover <子命令>`，输出 JSON；`<子命令> --help` 查参数。

## 附录 B：Codex

- **入口**：`~/.codex/skills/drover/SKILL.md`（`$drover`）只是一层壳，让你完整读主干 `dispatch.md`；herdr 技能是 `$herdr`，要直接操作 herdr（处理弹窗、读屏）之前才加载（`~/.codex/skills/herdr`：drover 的 install.py 安装时已有就不动，没有时软链到 `~/.claude/skills/herdr`，没有那份就用 `herdr --skill` 生成）。
- **开始前先读**（Codex 不会自动加载）：`~/.claude/CLAUDE.md`（用户全局规则：不自行提交推送、编码规范等；里面如果有命令写法的审批规则，那是给 Claude Code 的，Codex 可以不管，附录 A"权限"那几条同理）和主工作台的记忆索引 `~/.claude/projects/<目录名>/memory/MEMORY.md`（目录名是主工作台 `workspace` 的绝对路径把非字母数字字符换成 `-`，如 `/home/me/work` → `-home-me-work`；有就读，和任务相关的条目读原文，比如推送目标分支这类经常变的约定）。项目规则（迁移流程、编码规范等）在项目仓库的 `AGENTS.md` / `CLAUDE.md` 里，第 2 节第 1 步读；团队 profile（可选）第 2 节用 `drover playbook` 读。`<workspace>/AGENTS.md` 会自动加载，编排者忽略其中的路由规则。
- **沙箱**：Codex 编排者（主会话是 Codex 时默认就是，或者 `orch-start --kind codex`）由 orch-start 以 `-s danger-full-access -a on-request` 启动。workspace-write 沙箱挡住 AF_UNIX socket，连不上 herdr（用 `codex sandbox -P :workspace -- herdr agent list` 实测报 Operation not permitted），也写不了 `~/.drover`、不能联网。主会话跑在 Codex 里时同样要 danger-full-access（`~/.codex/config.toml` 的 `sandbox_mode`）。worker 仍用 workspace-write（第 4 节），它只跑 `drover heavy`，不碰 herdr；`agent-start` 用 `--add-dir` 放行 heavy 的调度目录 `~/.drover/locks/heavy/`，它的测试、构建照样进全机调度。
- **追踪**（没有 Monitor）：`~/.drover/bin/drover watch --until-event --timeout 1500 <agent名>...`。它先输出一遍当前状态，然后在第一个事件（状态变化、同一状态的重报、子编排者的 `rollup:<状态>`）、1500 秒到期（`EVENT timeout`）或 herdr 连不上时退出。用 exec_command 启动（最多等 30 秒就会返回 session_id），没退出就用 write_stdin 空轮询（`yield_time_ms: 300000`），直到拿到 exit_code；处理完事件再挂下一轮。开头那几行是当前状态，已经处理过的不用再处理；开头就有 `blocked` / `api-error` / `gone` 时输出完就退出（这三种处理过就不会还在），所以已经退出、不再追踪的 agent 别再写进名单。编排者的窗口没人看，长时间阻塞等待是预期的，不受"阻塞不要超过 60 秒"那条的限制。写"等你决定"结束这一轮后没人盯 worker，恢复追踪的做法见编排者模式（已知局限那条）。
- **长命令**（带全量测试的 accept、integrate 装依赖）：同样 exec_command 启动、write_stdin 轮询到退出，不用 sleep 干等。
- **向用户提问**：编排者不用 request_user_input，一律写 rollup。主会话直接编排时：选项明确的用 request_user_input_async（不会结束这一轮，用户的回复作为新消息到达），其他用文字。
- **子代理**：有 spawn_agent（多 agent 功能）就派一个做只读搜索，没有就自己用 `rg` / `git grep` 搜。
- **写文件**：apply_patch 或 shell 都行；Codex 没有 Claude Code 的白名单弹窗，附录 A"权限"那几条写法不是硬性要求，但一条命令只做一件事仍然便于读和复查。
- **上下文**：同正文编排者模式"你自己的上下文"，两边一样（快满了原地压缩接着做，压缩后先重读；压缩后出错或请求太大被断开才换人），不另设阈值。
