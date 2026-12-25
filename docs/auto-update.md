# 自动更新

装好之后 drover 自己更新：有新版本就直接装，不用你确认；主会话开着好几天不 `/clear`、不 `/new` 也照样更新，新规则不用重开会话就用上。"新版本"默认指发布页上最新的发布包，见下面"更新通道"。

## 更新通道

`~/.drover/config.json` 的 `update_channel`，手动 `update`（[检查、更新、卸载](install.md#检查更新卸载)）和自动更新都按它：

| 通道 | 新版本从哪来 | 机器上装的是什么 | 给谁 |
|---|---|---|---|
| `release`（默认，没写这个键也是它） | 发布页（`https://github.com/fulanto/drover/releases`）上最新的发布包，下载来装，不用 git | 发布包：`~/.drover/pkg` 软链到 `~/.drover/releases/<版本>` | 用 drover 的人 |
| `main` | git clone 的上游最新的提交，推上去就装 | git clone（link / copy 模式） | 开发 drover 的人（作者本机：推完就装上） |

- 切通道：编辑 `config.json`，比如加一行 `"update_channel": "main"`，下一次 `update` / 自动更新就按新的走。
- 写了别的值（比如拼错了）：手动 `update` 报错、自动更新记成失败，什么都不改。
- 通道和机器上装的对不上时：
  - `release` 通道、机器还是 git clone 装的：更新时把安装换成发布包，见下面"[已经用 git clone 装的机器](#已经用-git-clone-装的机器换成发布包)"。
  - `main` 通道、机器是发布包装的：`update` 报错、什么都不改（这台机器没有 clone 可跟）。要跟发布的版本就去掉这一行；要跟分支最新，照[开发 drover](development.md#从-git-clone-安装开发-drover-的人)里的办法 clone 一份、在 clone 里安装。

作者怎么发版见[怎么发版（作者）](development.md#怎么发版作者)。

### release 通道：跟发布包

每次更新（手动、自动一样）都经装着的那份包里的入口脚本 `install.sh` 联网，drover 自己不碰 git 的远端：

1. **查最新的版本**：取发布页上最新那一版的 `VERSION` 文件（三行：`version=` 版本号、`commit=` 提交、`herdr=` 这一版钉的 herdr 版本）。版本号只认 `vX.Y.Z`（三段数字，按数字比大小：`v0.10.0` 比 `v0.9.0` 新）；带后缀的预发布版（`v1.0.0-rc1`）发版时就标成预发布、不设为最新，不会被装上。
2. **比**：最新的就是装着的，已是最新；最新的比装着的还旧，不回退；比装着的新，往下走。
3. **下哪个包**，一条规则：`~/.drover/tools/herdr/<这一版钉的 herdr 版本>/herdr` 不在，下这个系统的全包 `drover-<系统>-<CPU>.tar.gz`（带 herdr，现在约 9～11 MiB）；在，下通用小包 `drover.tar.gz`（不带 herdr，不到 1 MiB）。所以平时更新下的是小包，换 herdr 版本的那一次下全包；不看你自己有没有装 herdr。
4. **校验、解开**：先取这一版的校验清单 `SHA256SUMS`，包的校验值对上了才解；解在 `~/.drover/releases` 下的临时目录里，核对过包里的 `RELEASE.json` 再改名成 `~/.drover/releases/<版本>`。全包里的 herdr 这时挪到 `~/.drover/tools/herdr/<herdr 版本>/herdr`。下到一半的包留在 `~/.drover/downloads/<版本>/`，下次接着下；做成了整个 `downloads/` 删掉。这几步中途失败，机器上什么都没换。
5. **装**：跑新包的 `install.py`（宿主按安装记录），它把 `~/.drover/pkg` 这个软链换到新版本的目录（一步换过去，不备份），再跑一次 `--check`。
6. **只留两版**：换过去、install 也装好了，才清 `~/.drover/releases`：留新装的和上一版，更早的删掉。上一版留着，是因为已经在跑的 `watch`、`heavy`、看板还从那个目录读文件。

联网的次数和时限：手动 `update` 每个文件最多下 3 次，自动更新只试 1 次，每次最多 300 秒；卡住的连接（每秒不到 1 KB、持续 60 秒）会被断开。想改用环境变量 `DROVER_FETCH_TRIES`、`DROVER_FETCH_MAX_TIME`（你设了的不覆盖），见[配置](configuration.md#入口脚本认的环境变量)。

什么都不换的几种（自动更新把原因记下来，手动 `update` 退出码 1）：

| 情况 | 记成什么 |
|---|---|
| 发布页上还没有发布的版本 | 被挡住：看板上"drover 自动更新暂停"那一行写原因 |
| 连不上发布页、下载失败、超时 | 连不上：笔记本离线、代理没开时很常见，所以只记下来，连续 24 小时都连不上才告诉主会话一次 |
| 校验值不对（入口脚本删掉重下一次，还不对才算）、包解不开、包里的版本和发布页的对不上 | 失败，原因里带入口脚本的报错；下一次检查再试 |
| 新包的 install 某一项没装好 | `install_failed`：之后每次检查都重跑 install，直到装好（见下面"[装什么、什么时候不装](#装什么什么时候不装)"） |

### 已经用 git clone 装的机器：换成发布包

以前的版本是 `git clone` 下来装的，更新就是把 clone 快进到新的版本 tag。现在 `release` 通道跟的是发布包，这样的机器更新时会被换成发布包，不用你动手：

- **什么时候换**：旧版本先照老办法快进到新版本、跑新版本的 install；新代码装上之后，下一次更新（自动更新默认 30 分钟查一次，或者手动 `update`）把安装换成发布包。
- **怎么换**：下最新版本的包，跑它的 install，`~/.drover/pkg` 改成指向 `~/.drover/releases/<版本>`。装着的就是最新版本时只换形态，不然连版本一起换。link、copy 模式都换（copy 模式的副本换成软链）。
- **原来的 clone 不动**：不删，里面的提交、工作区、stash、tag 都不变，只是 drover 不再用它；`update` 的第一行会说一句"安装换成了发布包……原来的 clone……不再使用、没删"。要不要删你自己定。

不换的几种：

| 情况 | 会怎样 | 怎么办 |
|---|---|---|
| clone 比最新发布的版本新（以前跟过 `main`） | 不换、不回退，照旧重跑 clone 里的 install；不算被挡住 | 等下一个更新的版本；想一直跟分支最新就把通道改成 `main` |
| clone 里有已跟踪文件的本地改动 | 下载之前就挡住，什么都没换（换成发布包就不带这些改动了） | 两个办法，见表下 |
| 装着的提交不是发布过的版本（比如停在两个版本之间的某个提交上） | 下了包才查得到；不跑 install、不换，下好的包留着，下次不用重下（换成发布包等于换了代码） | 两个办法，见表下 |

被挡住时（看板上"drover 自动更新暂停"那一行，手动 `update` 的输出），原因里直接写着办法：

- **clone 还在**，两个办法选一个：
  - 想留着 git clone：在 `~/.drover/config.json` 里写 `"update_channel": "main"`（跟分支最新）。
  - 想换成发布包：先把挡住的事处理掉，再跑 `~/.drover/bin/drover update`。有本地改动的，把改动 stash 起来（`git -C <clone> stash`；提交不行：提交了 clone 就不在发布的版本上了，还是换不成）。不在发布版本上的，把 clone 切到发布的版本（`git -C <clone> fetch --tags`，再 `git -C <clone> checkout <版本>`）；copy 模式还要在 clone 里重跑一次 `./install.sh --mode copy --host <宿主>`（装着的是 clone 的副本，重跑了它才换到这一版）。
- **clone 已经不在了**（copy 模式装完把 clone 删了）：只有一个办法，重跑[安装命令](install.md#最短路径)（带上原来的宿主），它会把安装换成最新的发布包。

copy 模式装完把 clone 删了的老机器，旧版本自己更新不了（没有 clone 可快进，`update` 只给手动步骤）：同样是重跑安装命令，换成发布包。

### main 通道：跟 git（开发 drover 的人）

机器要是 git clone 装的（怎么装见[开发 drover](development.md#从-git-clone-安装开发-drover-的人)）。和以前一样：

- fetch clone 当前分支的上游（一般是 `origin/main`），干净且落后时只快进，不硬覆盖；本地比上游新（有没推送的提交）照常往下、不回退。然后按原来的 `--mode` / `--host` 重跑 clone 里的 install、`--check`。
- 这几种什么都不改，只把原因记下来：clone 有已跟踪的本地改动又落后、和上游分叉、merge / rebase 做到一半、detached 或没有上游、连不上远端。
- fetch 上游时 git 顺带拿回上游历史上的 tag（远端新打的版本 tag 进 clone，版本号才算得对）；不强制拉，你本地改过、还没推的同名 tag 不会被远端的盖掉。
- 自动更新无人值守：fetch 只试 1 次、最多 60 秒，git 不在终端上问账号密码（`GIT_TERMINAL_PROMPT=0`），ssh 不问密码、不问主机确认（`BatchMode=yes`，连不上 20 秒就放弃）。你自己配了 `GIT_SSH_COMMAND` 或 `core.sshCommand` 的不覆盖。
- copy 模式装完把 clone 删了的：`update` 报错并给出手动步骤，不替你 clone。

**从发布包改回 git clone**（开发 drover 时）：clone 一份、在 clone 里跑 `./install.sh`，`~/.drover/pkg` 就改指这份 clone（直接换，不备份）；`~/.drover/releases` 不再使用、留着没删，install 的提示里会说可以删。记得同时把通道改成 `main`：通道还是默认的 `release` 时，之后的更新可能把安装再换回发布包（上面那一节）。

### 版本号怎么写

给人看的 drover 版本号（看板第一行、"已更新"那一行，`drover update`、`drover rules` 的输出，`watch --main` 的 `drover updated(…)`）：

- 发布包：就是这一版发布的版本号（`v0.4.0`），取自包里的 `RELEASE.json`。
- git clone：正好在版本 tag 上写 tag（`v0.3.0`）；在 tag 之后 N 个提交（跟 `main` 通道时常见）写 `v0.3.0+N`，基准是这个提交历史上最新的版本 tag；历史上一个版本 tag 都没有、算不出来时写 7 位 sha。copy 模式的副本没有 `.git`，在 clone 里算。
- `auto-update.json`、`main-rules.json` 里照旧存完整 sha，显示时现算。

## 什么时候查

- 主会话那边的命令顺带查：会话开始时的登记（Claude Code 的 SessionStart hook，Codex 第一条消息时的 `main-register`）、`watch --main` 的每一轮（Claude Code 主会话一直在后台挂着它，Codex 主会话挂在后台的 `watch --main --wake` 也是）、看板（`board`、`board --json`，看板 tab 里的 `board --live` 每 15 秒一轮；Codex 主会话在会话刚开始、接上追踪时跑 `board --json`）。编排者、worker 用的命令不触发。
- 离上次尝试满 30 分钟才查（`config.json` 的 `auto_update_minutes` 可改），同一时间只跑一个（机器级的锁，手动 `update` 也拿它）。
- 查和装都在一个后台进程里跑（`drover update --auto`），触发它的命令立刻返回，不卡会话、不卡会话启动（SessionStart hook 只有 15 秒）。结果写 `~/.drover/auto-update.json`，日志在 `~/.drover/auto-update.log`。

## 装什么、什么时候不装

- 和手动的 `drover update`（[检查、更新、卸载](install.md#检查更新卸载)）走同一条路，保护全部沿用：上面两个通道各自"什么都不换 / 什么都不改"的那几种，自动更新同样什么都不动，只把原因记下来。
- 没有要装的新版本、这一版也装好了（安装记录 `~/.drover/drover-install.json` 的 `installed_commit` 就是装着的那个提交：发布包是 `RELEASE.json` 里的提交，git clone 是 clone 现在的提交）时不重跑 install；有新版本时装上、重跑 install、`--check`。
- 换了版本以后 install 没装好（某一项失败、进程被杀）：代码是新的，`installed_commit` 还是旧的，之后每次检查都重跑 install，直到装好。这段时间 `auto-update.json` 的 result 是 `install_failed`、error 一直写着失败项，装好那次才清掉。install 只有 drover 自己的各项都做成了才记 `installed_commit`（验收工具装不上只算警告，不影响）。
- 不自动退回上一版：发错了的版本靠作者再发一个修复版本。

## 怎么关

- 这台机器一直关：`~/.drover/config.json` 里写 `"auto_update": false`。
- 临时关：环境变量 `DROVER_AUTO_UPDATE=0`。它要在主会话（和看板 tab）的环境里才管用，比如在启动 herdr 的 shell 里设。
- 关了也能随时手动 `~/.drover/bin/drover update`。

## 更新完，主会话不重开就用上新规则

drover 记着主会话"载入时"的规则（`~/.drover/main-rules.json`：会话开始时的登记记一份），`drover rules` 把现在 `AGENTS.md` 里 drover 区块和它的差别送进主会话的上下文（开头一句"从现在起以下面为准，替换你上下文里 AGENTS.md drover 区块的旧版本"），主会话跑的再把"载入时"更新成现在的。

- **Claude Code**：后台更新装完，`watch --main` 报一行 `EVENT drover updated(<旧>..<新>) rules`（两头是版本号，比如 `updated(v0.1.0..v0.2.0)`、跟 `main` 通道时 `updated(v0.2.0+1..v0.2.0+4)`；写法见上面"版本号怎么写"），主会话跑 `drover rules` 读入新规则，再跑一次 `drover board --tab`（看板 tab 里还是旧代码的看板就重启，见下面"看板换新代码"），再用一句话告诉你更新了什么。万一那条没走到（没挂 watch），**你的下一条消息就带上新规则**：install 装的 UserPromptSubmit hook（`drover rules --hook`）在你提交消息时把改动一起送进上下文，飞书发来的消息也算。两条路用同一份"载入时"记录去重，不会读两遍。同一个 hook 还看追踪在不在跑（`watch --main` 的心跳 `~/.drover/main-watch-live.json` 和写它的进程）：没在跑就在这条消息里提醒主会话先用后台 Bash 挂上 `drover watch --main --until-event`，之后的更新又走回第一条路。之后 `/compact` 时 Claude Code 本来就会从磁盘重读 `AGENTS.md`。
- **Codex**：后台命令退出时不会叫醒对话，也不装 hook（[install 会改哪些地方](install.md#install-会改哪些地方)）。主会话挂在后台终端里的 `watch --main --wake` 报 `drover updated` 时把这一行经飞书插件送进主会话，主会话被叫醒、跑 `drover rules`；追踪挂着时主会话不再每条消息先查看板，新规则就靠这一句进来。追踪没挂着的时候（会话刚开始、看板送来"接上"、叫醒不了走退路时的每条消息）主会话跑 `board --json`，看到 `drover.rules_changed`（或者 `drover.auto_update.announced` 是 `false`）也跑 `drover rules`，所以叫醒不了（没装飞书插件）时新规则在你下一条消息时用上。

## `/clear`、`/new` 之后接上

- **Claude Code：`/clear` 之后自动接上**，不用你先发消息。SessionStart hook 登记时把这次的 `session_id` 写进 `~/.drover/main-session.json`；`/clear` 之前挂着的后台 `watch --main` 会活到 `/clear` 之后，它看到 `session_id` 换了（source 是 clear），报一行 `EVENT drover session-restarted` 退出，这个通知叫醒新对话，新对话按"会话刚开始"接上：看板 tab 复用、先处理看板最底下"主会话在处理"那一行的事、重新挂 watch、一两句话告诉你现在的任务（最多 5 秒，watch 一轮的间隔）。`/compact` 不算重开，不报。新开终端（不是 `/clear`）之前没有 watch 在跑，没人能叫醒它，要等你第一条消息；看板 tab 不用等，SessionStart hook 登记成功后就在后台开好了（和 `drover board --tab` 同一个结果，已有就复用），你发第一条消息时 UserPromptSubmit hook 看到追踪没在跑，会提醒主会话先挂上 watch 再处理。
- **Codex：要等你第一条消息**（随便一句，或者"接上"）：`/new` 之后新对话什么都不会自己跑，要等一条消息进来（之前挂的 `watch --main --wake` 要是还在跑，它送来的追踪事件也算一条）。看板在自己的 tab 里，照常每 15 秒刷新，任务状态一直看得到。`/new` 会让 herdr 清掉 `drover` 这个名字，飞书消息就送不进主会话；看板的 `--live` 每一轮发现主会话 pane 里的 agent 还在、名字没了、也没有别的 agent 叫 `drover`，就替它补登记（看板上留一行"已补登记主会话"），所以你在手机上发的消息也能当成第一条消息接上。

## 看板换新代码

- 看板 tab 里的 `board --live` 是常驻进程，代码是启动时加载的。以前自动更新以后它第一行显示新的版本号（每轮现读），画表的还是旧代码，要关掉 tab 重开才是新的。现在它启动时记下自己这份代码的版本，每 15 秒一轮和磁盘上装着的比（发布包是 `~/.drover/pkg` 现在指向的那一版 `RELEASE.json` 里的提交；link 模式是 clone 的 HEAD；copy 模式是副本 `.drover-copy` 里记的提交——update 先快进 clone 再重装副本，中间不会换到旧副本上），变了就先试跑一下新代码，没问题就恢复终端、原样重新执行自己：进程号不变，tab、tab 名照旧，最多 15 秒就是新的看板。取不到版本时不换；新代码跑不起来（比如有语法错误）时看板上多一行"drover 看板没换成新代码 <新>：<原因>；接着用 <旧>，下一轮再试"（两头是版本号；版本号一样、提交不同时——比如 amend 过——各自带上 7 位 sha），接着用旧代码。
- 自己没换过来的（看板停了、卡住了）有兜底：看板 tab 里的 `--live` 每轮写心跳 `~/.drover/board-live.json`（pid、pane、版本、时间）；`board --tab` 复用 tab 时看到没有心跳、心跳不是这个 pane 的、版本和装着的不一样、或者 2 分钟没更新，就在那个 pane 里按 ctrl+c 再重跑看板（返回 `restarted: true` 和原因）。Claude Code 主会话每次会话开始，SessionStart hook 登记成功后在后台跑一次 `board --tab`；主会话在会话开始（Claude Code 是兜底，Codex 靠这一次）、每次 `drover updated` 读完新规则之后也跑，旧看板就在那时换掉。
- Codex 主会话挂在后台终端里的 `watch --main --wake` 也是常驻进程，同样每轮比版本、变了就试跑新代码再原样重新执行自己（进程号不变，没送进主会话的事件记在 `main-wake-pending.json` 里不丢）；没换成在自己的输出里说一次原因，接着用旧代码跑。

## 看得到什么

- 看板第一行末尾是 drover 的版本号（`· drover v0.3.0`，跟 `main` 通道时如 `· drover v0.3.0+2`，写法见上面"版本号怎么写"）。最近 24 小时更新过的，下面一行"drover 已自动更新 <旧>→<新>（时间）"，手动 `drover update` 换了版本的写"drover 已更新 <旧>→<新>（时间，手动）"，两头也是版本号，比如"drover 已自动更新 v0.2.0→v0.3.0（11-20 10:30）"（手动更新也记进 `auto-update.json`，source 记成 manual；按跑着的这份 drover 的版本算，和第一行对得上：install 没把装着的那一份换成新的就不记——发布包是 `~/.drover/pkg` 没换指向，copy 模式是副本没复制成——之后重跑成功记旧版本→新版本；跑的人看到输出了，记成已告知，`watch --main` 不再为它叫醒主会话；之前有一次自动更新还没报给主会话的，并成一次照样报）；install 没装好的（`install_failed`），不写"已自动更新"，写一行"drover 自动更新装失败（下次自动检查重试）：<失败项>"，装好以后回到"已自动更新"那一行；被挡住或失败的，一行"drover 自动更新暂停：<原因>"，原因里写了怎么处理（比如 git clone 换不成发布包时的两个办法），处理完等下一次检查或手动 `update`。
- `watch --main` 只报一次：`drover updated(…)`、`drover update-blocked`（同一个原因一次；install 没装好也报它）、`drover update-unreachable(24h)`，重挂不重报。install 没装好时不报 `drover updated`，装好那次才报（这时带不带 `rules` 按装上的算）。`board --json` 的 `drover` 字段：`version`（版本号，同看板第一行）、`commit`（7 位 sha，给机器、排查用）、`auto_update`（`result`、`from`、`to`（7 位 sha）、`from_tag`、`to_tag`、`titles`、`routing_changed`、`announced` 等）、`rules_changed`、`wake`（和更新无关：Codex 主会话挂在后台的追踪在不在）。
- `auto-update.json` 里被挡住的类型记在 `blocked_status`：`release` 通道是 `no_release`（发布页上还没有版本）、`dirty` / `not_release`（git clone 换不成发布包：有本地改动 / 不在发布的版本上）；`main` 通道是 `dirty`、`diverged`、`in_progress`、`no_upstream` 等。
- 主会话的"载入时"只认主会话自己读的：`drover rules` 不是主会话跑的（你在终端里跑、编排者跑）照样输出差别，开头多一行"不是主会话……没记成主会话已读"，不改"载入时"、不把更新标成已报（认主会话的办法同 `drover rollup`：`HERDR_PANE_ID` 是 `main-session.json` 记的 pane）。

## 正在跑的编排者和 worker

- 不因为有任务在跑就推迟更新：几乎一直有编排者活着，推迟了就几乎永远更新不了。
- 它们的下一条 `drover` 命令跑的就是新代码：发布包是 `~/.drover/pkg` 换了指向，link 模式是 clone 原地快进，copy 模式是 install 重写了副本。已经在跑的 Python 进程（`watch`、`heavy`、`accept`）是旧代码，跑完为止；发布包留着上一版的目录，就是给它们读的。
- 编排者流程变了的（`flow_changed`：主干 `flow/dispatch.md`，拆出去的 `spawn.md`、`track.md`、`accept.md`、`report.md`、`review.md`、`integrate.md`、`wrapup.md`、`sub-orch.md`，和 Codex 入口 `codex/skills/drover/SKILL.md`，变了哪一份都算）：正在跑的编排者已经读过的按旧的做，还没走到的步骤会读到新的；新起的用新流程。以前只看主干，因为那时大部分流程都在主干里；现在派 worker、追踪、验收、汇报的规则都拆出去了，只看主干会漏报。所以 CLI 必须向后兼容，见[开发约定](development.md#开发约定)。
