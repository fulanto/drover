# 安装

首页 [README](../README.md#安装) 是最短路径；这里是完整说明：依赖、install 的参数、它会改哪些地方、检查、更新和卸载。装好之后的自动更新见[自动更新](auto-update.md)。

## 依赖

**支持哪些系统**：drover 这一版只支持 macOS（Linux 能装，但未实测）。Windows 暂不支持：原生 Windows 上 drover 起不来（用到了只有 Unix 才有的文件锁和终端控制），herdr 的插件在 Windows 上也还是预览。想先试的，可以在 WSL2 的 Ubuntu 里按 Linux 的方式装（未实测，出了问题欢迎反馈）。

| 系统 | 这一版 | 说明 |
|---|---|---|
| macOS | 完整支持 | 依赖照下表一起装齐 |
| Linux | 能装，未实测 | 代码和 macOS 共用；缺 git、python3 时要 sudo，安装命令只给装法、你自己装 |
| Windows | 暂不支持 | 原生 Windows 起不来；WSL2 的 Ubuntu 里按 Linux 的方式试（未实测）：管理员 PowerShell 里 `wsl --install`、重启、建好 Linux 用户，再在 Ubuntu 里跑下面的安装命令，仓库放在 WSL 自己的文件系统里 |

**将来的路线**：先在 WSL2 的 Ubuntu 里把 Linux 这条路完整实测一遍；通过了，就把 WSL2 写成 Windows 的支持方式，同时写清用户自己要做的事（管理员装 WSL2、重启、装 Windows Terminal、仓库放在 WSL 的文件系统里）。原生 Windows 等 herdr 插件在 Windows 上转正、评估完移植量（文件锁、终端控制、进程管理都要换做法）再说。

| | 工具 | 用途 | 没装时 |
|---|---|---|---|
| 必需 | `herdr` | 编排者和 worker 都起在 Herdr 的 pane 里，worktree 也由它建。要的是**命令行版 Herdr**（官网叫 Herdr TUI，在终端里输入 `herdr` 打开），不是桌面版 Herdr（Herdr app）：两个互不相通，见[机器上有桌面版 Herdr 时](#机器上有桌面版-herdr-时)。**主会话必须在命令行版 Herdr 里打开**（装好后敲 `drover start`，见[开主会话](usage.md#开主会话)），否则 `drover preflight` 直接报错 | 不用另装：发布包自带一份钉住版本的 herdr，你自己装了就用你那份（见[自带的 herdr](#自带的-herdr)）。从 git clone 装（[开发 drover](development.md#从-git-clone-安装开发-drover-的人)）时没有才用官方安装脚本装到 `~/.local/bin`，先问你 |
| 必需 | `git` | 每个条目一个 git worktree（装 drover 本身不用 git clone） | 安装命令给出装法后停下（macOS 点命令行工具的系统框；Linux 要 sudo，你自己装） |
| 必需 | `python3`（3.9+） | `bin/drover` 和 `install.py` 都只用标准库，不用装包 | 安装命令给出装法后停下（同上） |
| 必需（你选的那个） | `claude` / `codex` | 主会话、编排者、worker 的宿主，两个都装可以混用 | install 只装 `--host` 选的、又没装的那个（官方安装脚本，先问你，见[最短路径](#最短路径)）；装不上只提示。登录要你自己来 |
| 飞书 oncall 要（选装，`--oncall`） | `node`（22+） | 内置的飞书 oncall（herdr-oncall 插件）跑在 Node 上：18～21 能推送，但收不到你在飞书里的回复；没有或低于 18 插件跑不起来 | 一个 node 都没有时 install 用 nvm 装一份 Node 22 到 `~/.nvm`（先问你，不改 shell 配置）；已有但版本低只提示升级（插件先用 PATH 上的 node，另装一份也用不上）。插件这一项按 Node 判断，不满足时报失败、其余照装 |
| 可选 | Xcode 命令行工具（macOS） | 飞书 oncall 的桌面面板（弹框提醒、扫码配对的二维码）装插件时现场编译，要用到它 | 没有时只是没有桌面面板，飞书照常 |
| 可选 | `code-review-graph` | 验收时建图：看改动的风险、找出没有测试覆盖的函数。没装时验收照常，只是少了图谱这一项 | 不管 |
| 默认装（不用你装） | 验收工具 crapper、dryer | 条目验收查改动函数的复杂度、集成检查查碰到改动的重复（[验收工具](quality-tools.md)）。要 Python 3.11+，还要它建得了 venv：本机没有（或者版本够但建不了 venv，比如 Ubuntu 没装 `python3-venv` 包的 `python3`）时 install 用 uv 装一份进 `~/.drover/tools`，连 uv 也没有就先装一份 drover 私有的 uv | install 装；装不上只记警告、不影响安装，验收时报"测不了" |
| 可选 | `uv` | Python 仓库在 worktree 里装依赖（有 `uv.lock` 用 `uv sync --frozen`，否则复刻源仓库的 `.venv`） | 不管 |
| 可选 | `bun` / `pnpm` | JS 仓库按 lockfile 在 worktree 里装依赖（`yarn`、`npm` 的 lockfile 也认） | 不管 |

各自的官方安装方式（install 替你装时用的就是这些命令；装到哪、改不改 shell 配置都按脚本原文核实过。herdr 那一行只在你想自己装一份、或者从 git clone 装时用得上）：

| 工具 | 官方命令 | 出处 |
|---|---|---|
| herdr | `curl -fsSL https://herdr.dev/install.sh \| sh`（装到 `~/.local/bin`，可用 `HERDR_INSTALL_DIR` 改；不用 sudo，不改 shell 配置）；或 `brew install herdr` | [herdr.dev/tui/docs/install](https://herdr.dev/tui/docs/install/) |
| Claude Code | `curl -fsSL https://claude.ai/install.sh \| bash`（官方推荐的原生安装；启动器在 `~/.local/bin/claude`，不用 sudo，不改 shell 配置）；或 `brew install --cask claude-code` | [code.claude.com/docs/en/setup](https://code.claude.com/docs/en/setup) |
| Codex CLI | `curl -fsSL https://chatgpt.com/codex/install.sh \| sh`（装到 `~/.local/bin/codex`，不用 sudo；`~/.local/bin` 不在它进程的 PATH 里时会往 shell 配置末尾追加一段带标记的 PATH，脚本没有关掉它的开关。install 替你装时先把这个目录加进 PATH，它就不加了）；或 `npm install -g @openai/codex`、`brew install --cask codex` | [github.com/openai/codex](https://github.com/openai/codex) |
| git | macOS：`xcode-select --install`（Apple 命令行工具）或 `brew install git`；Linux：`sudo apt-get install git` / `sudo dnf install git` 等 | [git-scm.com/install](https://git-scm.com/install/) |
| python3 | macOS：命令行工具自带，或 python.org 的安装包、`brew install python`；Linux：多数发行版自带 | [docs.python.org/3/using](https://docs.python.org/3/using/mac.html) |
| Node（22+） | `brew install node`，或官网安装包；用 nvm / fnm / mise 管理的也认。install 替你装时用 nvm：`curl -o- https://raw.githubusercontent.com/nvm-sh/nvm/v0.40.8/install.sh \| PROFILE=/dev/null bash`，再 `nvm install 22` | [nodejs.org](https://nodejs.org/)、[github.com/nvm-sh/nvm](https://github.com/nvm-sh/nvm) |

装完以后可以用 `python3 ~/.drover/pkg/install.py --check` 一次看清缺什么（见[检查、更新、卸载](#检查更新卸载)）。

## 最短路径

一条命令，不用 git clone，也不用先装 herdr：

```bash
curl -fsSL https://github.com/fulanto/drover/releases/latest/download/install.sh | sh
```

它下载最新的发布包来装，东西都放在 drover 自己的目录 `~/.drover` 里（配置和任务记录也在这里；隐藏目录，不占你的代码目录）。想先看计划、或者要带参数，把参数写在 `sh -s --` 后面：

```bash
curl -fsSL https://github.com/fulanto/drover/releases/latest/download/install.sh | sh -s -- --dry-run   # 先看计划：每一项的路径、现状、要做什么、会不会备份
curl -fsSL https://github.com/fulanto/drover/releases/latest/download/install.sh | sh -s -- --workspace ~/code --host claude   # 带参数的正式安装
python3 ~/.drover/pkg/install.py --check   # 装好以后：检查安装状态和依赖
```

**这条命令做了什么**（下载下来的是入口脚本 `install.sh`，下面叫它安装命令）：

1. 检查系统：macOS 往下走；Linux 提示一句"能装，但没有实测"再往下走；其他（比如 Windows）停下，说明暂不支持、可以在 WSL2 的 Ubuntu 里试（见[依赖](#依赖)）。
2. 检查 `git`、`python3`（3.9 及以上）能不能用。缺了就打印上表里的装法，**停下、不替你装**（要管理员权限或弹系统对话框），这时一个字节都还没下：macOS 上点一下命令行工具的安装框（`xcode-select --install`）两样就都有了；Linux 上照它给的 sudo 命令自己装。装好后把安装命令再跑一遍。macOS 上没装命令行工具时，`/usr/bin/git`、`/usr/bin/python3` 只是占位程序，它会真的跑一下来判断，不会被骗过去。
3. 查发布页（`https://github.com/fulanto/drover/releases`）上最新的版本；想装指定的版本，加 `--version vX.Y.Z`。
4. 下发布包、对校验值、解到 `~/.drover/releases/<版本>`。第一次装下的是这个系统的全包（带 herdr，现在约 9～11 MiB），里面的 herdr 放到 `~/.drover/tools/herdr/<herdr 版本>/herdr`（见[自带的 herdr](#自带的-herdr)）。先取校验清单 `SHA256SUMS`，包对上了才解；中途失败，机器上什么都没换。下到一半的包留在 `~/.drover/downloads/<版本>/`，重跑接着下，做成了整个 `downloads/` 删掉。
5. 执行新包的 `python3 install.py --mode release <你给的参数>`，后面的事（问主工作台、装缺的依赖、装两套入口）都由它做。

几点要知道的：

- **`--dry-run` 也会先下载**：第 1～4 步照做（发布包解到 `~/.drover/releases/<版本>`、herdr 放到 `~/.drover/tools/herdr/`），只有第 5 步的 install 是演练、什么都不写。
- **在终端里跑，它照样能问你话**：经管道跑时脚本占着标准输入，它会把 install 的输入接回终端，主工作台、要不要装依赖这些照问。不在终端里跑（agent 的 shell、CI）时不问，按非交互处理。
- **重跑不重下**：`~/.drover/releases/<版本>` 已经是完整的这一版、钉的 herdr 也在，就直接用。
- **退出码**：下完包之后，退出码是 install.py 的。之前的：1 缺命令（git、python3、curl、tar、校验工具）、目录写不了、发布页上没有给这个系统打的包；2 参数错；3 发布页上还没有发布的版本；4 连不上或下载失败（包括要的版本发布页上没有）；5 校验值不对；6 解包失败，或者包里的版本和要的对不上。失败时最后一行是一句原因，怎么办见[排障：安装命令下载失败](troubleshooting.md#安装命令下载失败或者校验不对)。
- 下面写成 `python3 install.py …` 的命令：第一次装，把参数接在安装命令的 `sh -s --` 后面；装好以后用 `python3 ~/.drover/pkg/install.py …`（跑的是装着的那一版，不下新的发布包、不换版本）。从 git clone 用 copy 方式装的（开发 drover 的人），这样重跑安装时要再加 `--mode copy`：不带 `--mode` 时 install 按 link 装（不看安装记录），包目录那一项会失败；`--check`、`--uninstall` 不用加。install 自己提示你重跑时也写着"（copy 方式装的再加 --mode copy）"。
- 想改 drover 的代码、跟 main 分支，才需要 git clone 来装，见[开发 drover](development.md#从-git-clone-安装开发-drover-的人)。

**主工作台怎么定**（`--workspace`，含义见[主工作台和仓库目录](#主工作台和仓库目录--workspace----repo-dir)）：

- 推荐用你放代码仓库的那个上级目录：仓库都在 `~/code/xxx`，主工作台就是 `~/code`。在这里开主会话，输入框的 `@` 能直接补全仓库名；路由规则也只覆盖这个目录。
- **不能是家目录**（或它的上级）：路由规则会进到家目录下所有的 claude / codex 会话，权限设置还会落进 `~/.claude/`。install 会直接拒绝（退出码 2）。
- 第一次安装（还没有 `~/.drover/config.json`）又没传 `--workspace` 时，终端里会先问一句，**没有默认值**，要自己输入。dry-run 不写配置，所以 dry-run 和正式安装各问一次。
- 不想被问，就每次都带上同一个 `--workspace`，比如安装命令后面接 `| sh -s -- --dry-run --workspace ~/code`。
- 不在交互终端里跑（agent 的 shell、输出接了管道、CI、`--json`）时不会问：直接退出码 2，提示你用 `--workspace` 指定。
- 已经有 `config.json` 时沿用里面的 workspace，不问。

**缺依赖时一次装齐**：往 `~/.drover` 以外装的几样——你选的宿主（`--host`）缺的那个命令行（claude / codex）、接飞书（`--oncall`）时一个都没有的 Node；从 git clone 装时还有 herdr（发布包自带 herdr，不走这里，见[自带的 herdr](#自带的-herdr)）——放在计划的最前面：命令所在的目录（装依赖的 `~/.local/bin`、drover 自己的 `~/.drover/bin`）不在 PATH 里时，先把它加进 shell 配置，再按 herdr → claude / codex → Node 的顺序装。都用官方安装脚本、都装在你的家目录、都不用 sudo；dry-run 里每一样写清要跑的命令、装到哪、改不改 shell 配置。接着装 drover 自己的各项，最后一项是安装记录。验收工具（它们要的 uv、Python → crapper、dryer）放在整个计划的最后：最慢、装不上也只是警告，放最后，被打断时 drover 自己的各项已经装好。

| 怎么跑的 | 会怎样 |
|---|---|
| 在终端里直接跑安装命令 | 正式安装前列出这次要装的几样，一句 `现在装吗？[Y/n]` 问完：回车或 `y` 全装，`n` 一样都不装、只给命令。没有要装的、只剩 shell 配置要改时（PATH 那一段、选了 codex 宿主时的 `codex` 函数那一段；herdr、claude 都装好了的机器多半是这样），问的是 `现在加吗？[Y/n]`：每一处写明往哪个文件末尾加什么、加了以后怎样（新开的终端里能直接敲 `drover start`；Herdr 窗口里手敲 `codex` 就能当主会话）、不加会怎样 |
| 加 `--install-deps` | 不问，直接装（agent 帮你装时，你看过 dry-run 说"装"，它就加这个） |
| 非交互（agent 的 shell、输出接了管道、CI、`--json`），没加 `--install-deps` | 不装，计划里给出命令；从 git clone 装又缺 herdr 时退出码 1 |
| `--dry-run` | 只列出会执行的命令，不装 |

| 依赖 | 装到哪 | 改不改 shell 配置 | 没装上（或你没让装）时 |
|---|---|---|---|
| herdr（只在从 git clone 装时；发布包自带） | `~/.local/bin/herdr`（设了 `HERDR_INSTALL_DIR` 就装到那里） | 安装脚本本身不改；目录不在 PATH 里时，install 会在你同意后往 shell 启动文件加一段带标记的 PATH（见表下，`--uninstall` 会删掉） | 必需项：这一项失败（退出码 1），用到 herdr 的几项（herdr 技能、状态 hook）跟着失败，其余照装。安装命令失败时，这一项的"提示"里直接写怎么办：常见原因是网络慢（官方脚本限 120 秒下完约 30 MB 的安装包，超时就失败），用同样的参数重跑一次 install（只补没装上的），或者先 `brew install herdr` 再重跑 |
| Claude Code | `~/.local/bin/claude`（程序在 `~/.local/share/claude`） | 同上 | 只提示，drover 的入口照样装，退出码不变；装好它之后不用重跑 install |
| Codex CLI | `~/.local/bin/codex`（程序在 `~/.codex/packages/standalone`） | 同上。它的安装脚本看自己进程的 PATH 里有没有 `~/.local/bin`，没有就往 profile 末尾加它自己那段（关不掉）；install 先加了 PATH、跑它时目录已在 PATH 里，它就不加了 | 同上，只提示 |
| Node 22（nvm） | `~/.nvm` | 不改（`PROFILE=/dev/null`）；飞书插件自己会去 `~/.nvm` 找 Node，终端里要用 node 时自己 `. ~/.nvm/nvm.sh` | Node 这一项和插件那一项失败（和以前没有 Node 时一样），其余照装 |

**PATH 也一起弄好**：herdr、claude、codex 的官方脚本都装到 `~/.local/bin`，全新的 Mac 上这个目录不在 PATH 里，新开的终端里 `herdr` 找不到，herdr 的 pane 里 `claude` 也找不到（drover 在 Herdr 里也是按名字调它们）。所以要往这个目录里装东西、或者里面已经有它们但不在 PATH 里时，计划的第一项是"把命令所在的目录加进 PATH"，和上面几样在同一次同意里。drover 自己的入口目录 `~/.drover/bin` 不在 PATH 里时也加进同一段，这样新开的终端里能直接敲 `drover start`：

- 往 shell 启动文件末尾加一段带 `# >>> drover PATH >>>` / `# <<< drover PATH <<<` 标记的块，块里先判断目录已在 PATH 里就不加（同一个文件 source 两次也不会叠加）；改之前备份；重跑 install 不重复写；dry-run 写清改哪个文件、加的是哪几行。
- 写哪个文件，要让"新开的终端"和"herdr 的 pane"两边都读得到：herdr 的 pane 用 `$SHELL`，macOS 上起 login shell、Linux 上起非 login 的交互 shell（herdr 的 `terminal.shell_mode` 默认 `auto`）；macOS 的终端 App 也起 login shell。所以 zsh 写 `~/.zshrc`（设了 `ZDOTDIR` 就是 `$ZDOTDIR/.zshrc`；zsh 的交互 shell 不管 login 与否都读它）；bash 在 macOS 上写 `~/.bash_profile`（已有 `~/.bash_login` 或 `~/.profile` 时写那个，login shell 只读其中第一个），在 Linux 上写 `~/.bashrc`；别的 shell（fish 等）只提示，你自己加。
- 同一次运行里，后面的安装命令 PATH 里也带上这个目录。
- 加好了，汇总的"下一步"第 1 条按这个终端的情况写：herdr、claude 刚装进 `~/.local/bin` 的，是"开一个新终端（让 PATH 生效），运行 `drover start`"；它们本来就在 PATH 上、只加了 `~/.drover/bin` 的，是"在终端里运行 `~/.drover/bin/drover start`"（这个终端的 PATH 还没生效，先用完整路径），并说明新开的终端里直接敲 `drover start`。
- 用发布包自带的 herdr 时（你自己没装 herdr），加进这一段的还有 `~/.drover/tools/herdr/bin`，它加在 PATH 的**末尾**：你以后自己装了 herdr，敲到的就是你自己那份（见[自带的 herdr](#自带的-herdr)）。
- 没让加的（答了 n、非交互没带 `--install-deps`、`drover update`）只提示：`~/.local/bin` 这类装依赖的目录缺了算一条提示（drover 按名字调用 herdr、claude，找不到就用不了），照提示把 `export PATH="$HOME/.local/bin:$PATH"` 加进 shell 配置，再开新终端。只缺 `~/.drover/bin` 不算提示（完整路径 `~/.drover/bin/drover start` 照样能用）：`drover update` 重跑 install 的退出码不变、也不会每次多出一句，`--check` 不查它；"下一步"里给完整路径和 `export PATH="$HOME/.drover/bin:$PATH"` 的写法，重跑安装时带 `--install-deps`（或在终端里重跑、答 y）会替你加。
- `--uninstall` 只删这一段（先备份，文件其余内容不动）。

其余：

- 装完在同一次运行里接着生成 herdr 技能、装 agent 状态 hook、装飞书插件，不用重跑。PATH 没刷新也找得到刚装的 herdr。
- 已经装了的跳过（PATH 上有，或者在官方安装目录里，只是不在 PATH 上）；不想用脚本装，也可以先自己 `brew install herdr` 之类，再重跑安装。
- 登录要你自己来：claude 第一次运行时按浏览器提示登录；codex 先 `codex login`。
- 本机有 Node 但低于 18：不替你换，只提示升级（`brew install node` 或 nodejs.org）。
- `drover update` 重跑 install 时不装这些（非交互、不带 `--install-deps`），缺了只在结果里提示。
- `--uninstall` 不删这几样（你也可能单独用它们；删 herdr 还会断掉正在跑的会话），只列出来、给出手动删法（见[检查、更新、卸载](#检查更新卸载)）。
- 测试或内网镜像可以用环境变量换掉安装命令：`DROVER_HERDR_INSTALLER`、`DROVER_CLAUDE_INSTALLER`、`DROVER_CODEX_INSTALLER`、`DROVER_NODE_INSTALLER`（照样要你同意或带 `--install-deps`）。

### 自带的 herdr

发布包带着一份钉住版本的 herdr（命令行版，herdr 官方发布的原文件），你不用自己认识、挑选、单独安装它：

- **放在哪**：程序文件是 `~/.drover/tools/herdr/<版本>/herdr`，安装命令下全包时放好。正在用的那一份是软链 `~/.drover/tools/herdr/bin/herdr`，指到某个版本目录里的文件。
- **用哪一份**（drover 自己和 install 同一个顺序）：PATH 上的 herdr（你自己装的）→ herdr 官方安装目录（`HERDR_INSTALL_DIR`、`~/.local/bin`）→ 自带的那份。你自己装了 herdr 就一直用你那份，自带那份放在盘上不用（新装时照样会下来）：install 不核对它、不建软链，它的目录也不进 PATH。
- **软链什么时候建、什么时候换**：没有你自己的 herdr 时，install 核对自带那份的校验值（发布包的 `RELEASE.json` 里这个系统的那一个），对得上、软链不在或断了就建；软链已经指向别的版本、那个文件还在就不动。`drover start` 在 herdr 的后台没在跑、要起后台之前，把软链换到当前钉的版本，并把别的旧版本目录删掉；后台正跑着时不换，所以按名字敲到的 `herdr` 和跑着的后台总是同一版。drover 不替你重启 herdr 的后台：更新换了钉的 herdr 版本之后，新版本要等后台停过、下一次 `drover start` 起后台时才用上。
- **PATH**：用自带那份时，install 往 shell 启动文件加的是 `~/.drover/tools/herdr/bin`，加在 PATH 末尾（以后你自己装了 herdr，按名字敲到的是你那份）；没加时"下一步"里的 herdr 写完整路径。`drover start` 起后台时也在 PATH 末尾带上它，所以 herdr 的窗口里能按名字敲 `herdr`。
- **herdr 自己的版本检查关着**：用自带那份、herdr 的配置文件又是 drover 新建的时候，里面写上 `[update]` 下的 `version_check = false`。已有的配置文件不动；你自己装的 herdr 不替你关。自带那份的版本由 drover 钉着、跟着发布包换，不要手工跑 `herdr update` 升它：升了校验值就对不上，会被当成坏的。
- **坏了怎么恢复**：自带那份不在了、或者校验值对不上时，重跑安装（自动更新装新版本时也一样）：install 把对不上的挪到旁边（`herdr.bak-drover-<时间>`，不删）、让入口脚本重新取一份、再核对；取不回来，这一项报失败（退出码 1）。`--check` 只看不取，报缺。drover 找不到 herdr 时也会提示你重跑安装命令把自带的取回来。见[排障：自带的 herdr 坏了](troubleshooting.md#自带的-herdr-坏了或者不见了)。
- **许可证**：herdr 的许可证和第三方声明随包带着，在包里的 `third_party/herdr/<版本>/`（`LICENSE`、`THIRD-PARTY-NOTICES.txt`），装好后就是 `~/.drover/pkg/third_party/herdr/<版本>/`。
- **从 git clone 装的**（开发 drover）：没有 herdr 时照旧走 herdr 官方安装脚本；`~/.drover/tools/herdr/bin/herdr` 在的话也认。

### 机器上有桌面版 Herdr 时

桌面版 Herdr（Herdr app，底下是 `herdr-core`）和 drover 用的命令行版 Herdr（官网叫 Herdr TUI，命令是 `herdr`）是两个互不相通的程序：装了桌面版，机器上也没有 `herdr` 命令，drover 在桌面版里用不了。install 不适配桌面版，也不动它，只是认出来时把话说清楚，不停下来问：

- 怎么认：看桌面版的安装位置在不在。`~/.local/share/herdr-app`（Linux，设了 `XDG_DATA_HOME` 就是它下面的 `herdr-app`）、`~/Applications/Herdr.app`、`/Applications/Herdr.app`（macOS）、`~/.local/bin/herdr-app`；只装了内核的看 `~/.local/bin/herdr-core`。
- 认出来之后：计划里"herdr 命令"那一项的"现状"、装完的"下一步"、`--check` 依赖栏 herdr 那一行下面的"提示"都会写明：这台机器上有桌面版，它和 drover 用的命令行版是两个互不相通的程序；开主会话是在终端里运行 `~/.drover/bin/drover start`，不是打开桌面应用。命令行版还没有时（只在从 git clone 装时会遇到，发布包自带）多一句：要另装一份，和桌面版互不影响。
- 命令行版照旧：发布包用自带的那份；从 git clone 装的，问不问、怎么装、装到哪都和没有桌面版时一样。

已经把主会话开在桌面版里了，见[排障：装的是桌面版 Herdr](troubleshooting.md#装的是桌面版-herdr)。

**两个宿主都没检测到、又没传 `--host` 时**：退出码 2，提示你用 `--host claude|codex|both` 说要哪个（install 会把它一起装上），也列出两个的官方安装命令。

**验收工具**：install 默认还会装两个工具 crapper、dryer 到 `~/.drover/tools`（本机有 Python 3.11+ 时连同语法包全新环境实测共 63MB、34 秒；没有时还会下一份 drover 自己的 Python 和 uv，实测共 179MB、71 秒，随网速变），要从 GitHub clone、从 PyPI 装依赖，要 Python 3.11+ 而且建得了 venv（本机没有、或者有但建不了 venv 时自动用 uv 装一份进同一个目录）。装不上（没网、pip 失败）只记警告，不影响 drover 本身，也不改 install 的退出码；不想要就在 `~/.drover/config.json` 写 `"quality_tools": false`。详见[验收工具](quality-tools.md)。

**装完之后**，汇总的"下一步"按编号写好了怎么开始用（和[开主会话](usage.md#开主会话)一样）：在终端里运行 `~/.drover/bin/drover start`——是在终端里敲这条命令，不是打开桌面版 Herdr 那个应用（install 把 `~/.drover/bin` 加进 shell 配置之后，新开的终端里直接敲 `drover start`；herdr、claude 刚装进 `~/.local/bin` 的，要先开一个新终端让 PATH 生效；没让加 PATH 的，给出手动加的写法）。它把 Herdr 开起来、在主工作台起好主会话（两个宿主都装了时先问你起 Claude Code 还是 Codex、照提示选了才起，不想被问就带 `--kind claude` 或 `--kind codex`）、批掉"是否信任这个文件夹"的框，再把终端接进去；主会话已经开着就直接接进去。要你自己做的：第一次登录（`claude` 按浏览器提示；Codex 先 `codex login`）、MCP 之类它不认的弹窗接进去之后自己点掉、离开时 `ctrl+b` 再 `q`、下次回来还是 `drover start`。drover 只能在命令行版 Herdr 的 pane 里用。

**配飞书**（选装）：飞书 oncall 默认不装。要的话安装时加 `--oncall`（要 Node 18+，见[飞书 oncall](oncall.md)；记进 `config.json`，以后重跑、`drover update` 都照旧）；以前已经装上的（安装记录里有、或者 herdr 里装着插件）不用加，重跑 install、`drover update` 照旧保留、照旧更新。没装又没选过的，汇总的"下一步"里会提一句可以加 `--oncall`。带 `--oncall` 在终端里直接跑安装的，汇总之后会问一句"现在用飞书扫码配对吗？[Y/n]"，回车就是配：终端里打印配对链接（装了 `qrencode` 还会画二维码），Mac 桌面也会弹二维码，用手机飞书扫码、点确认，配上后自动发一条测试消息（见[飞书 oncall](oncall.md)）。已经配对过的只提一句"飞书已配对"。不在交互终端里跑（agent 帮装、管道、`--json`）时不问，"下一步"里提示 `~/.drover/bin/drover oncall pair`。

完整参数：

```
python3 install.py [--host claude|codex|both] [--mode link|copy|release] [--workspace DIR] [--repo-dir DIR]... [--profile NAME|DIR] [--oncall|--no-oncall] [--install-deps] [--dry-run] [--check] [--uninstall] [--json]
```

- 安装命令（入口脚本）自己另认三个参数，其余的原样交给 install.py：`--version vX.Y.Z` 装指定的版本；`--print-latest`、`--fetch` 是给自动更新调的（只查最新版本 / 只下载解包，不跑 install.py）。
- `--mode` 用安装命令装的不用传，固定是 `release`（见[选安装方式](#选安装方式--mode-linkcopyrelease)）。
- `--check` 和 `--uninstall` 二选一；`--dry-run` 可以和安装、`--uninstall` 一起用。
- `--oncall`：接飞书 oncall（选装，见[飞书 oncall](oncall.md)），记在 `config.json` 里，以后重跑也照旧；`--no-oncall` 不接，同样记住（已经装上的插件不卸）。
- `--install-deps`：选定宿主的 claude / codex 命令、接飞书时的 Node、从 git clone 装时缺的 herdr 不问、直接装，只对安装有效（不带时终端里一句 [Y/n] 问完，非交互只给命令）。发布包里的 herdr 用自带的那份，不跑官方安装脚本，和这个参数无关（见[自带的 herdr](#自带的-herdr)）。
- `--json` 输出一个 JSON 对象、不打印文字，给脚本和测试用。
- `python3 install.py --help` 有每个参数和安装布局的完整说明。

## 选宿主：`--host`

不传时按本机装了什么自动判断：

- PATH 里有 `claude` 命令，或者 `~/.claude` 存在 → 装 Claude Code 那一套；
- PATH 里有 `codex` 命令，或者 `$CODEX_HOME`（默认 `~/.codex`）存在 → 装 Codex 那一套；
- 都满足就都装；都没检测到时退出码 2，提示你用 `--host` 指定。

也可以指定：

```bash
python3 install.py --host claude   # 只装 Claude Code 那一套
python3 install.py --host codex    # 只装 Codex 那一套
python3 install.py --host both     # 两边都装：主会话、编排者、worker 可以混用
```

## 选安装方式：`--mode link|copy|release`

用安装命令装的是发布包，方式固定是 `release`，不用选、不用传。`link`、`copy` 是从 git clone 装时的两种（[开发 drover](development.md#从-git-clone-安装开发-drover-的人)的人用）：

| | `release`（发布包，固定） | `link`（git clone 的默认） | `copy`（git clone） |
|---|---|---|---|
| 怎么装 | `~/.drover/pkg` 软链到 `~/.drover/releases/<版本>` | `~/.drover/pkg` 软链到你的 clone | 把包复制到 `~/.drover/pkg` |
| 怎么来的 | 安装命令下载、解开 | 在 clone 里跑 `./install.sh` | 在 clone 里跑 `./install.sh --mode copy` |
| 更新（[自动更新](auto-update.md)） | 下新的发布包，软链换到新版本目录 | `main` 通道：快进 clone；默认的 `release` 通道：换成发布包 | 同 link |
| 适合谁 | 用 drover 的人 | 想改流程、给 drover 提改动的人（clone 不能删、不能挪，软链会断） | 从 clone 装、又不想保留 clone 的人 |

- 认的是这份包自己的形态：包根有 `RELEASE.json` 的就是发布包，固定用 `release`，不传和传 `--mode release` 是一回事。发布包里传 `link` / `copy`、git clone 里传 `release` 都是参数错误（退出码 2）。
- `release`：换版本就是把软链换个指向（一步换过去，不备份）；原来指向的 clone、旧版本目录都不动。
- `copy`：副本排除 `.git`、`__pycache__` 等，根目录放一个 `.drover-copy` 标记文件，卸载时靠它认出这是 install 复制的；里面还记着复制自哪个 clone（`source`）、clone 当时的提交（`commit`），副本没有 `.git`，drover 的版本号（看板第一行、看板换新代码）读的是这个 `commit`。
- link 和 copy 可以随时互相切换：在 clone 里重跑时带上新的 `--mode`，切换不留备份。
- **copy 模式的机器在 clone 里重跑 install 时每次都要带 `--mode copy`**。不带就按默认的 link 装，软链到你这次运行的那份 clone。用 `drover update` 更新不用管，它按原来的模式重跑。
- 发布包和 git clone 之间也能换：git clone 装的机器跑一遍安装命令（或者等 `release` 通道的更新）就换成发布包，原来的 clone 不动；发布包装的机器在 clone 里跑 `./install.sh` 就改回 git clone，`~/.drover/releases` 留着、提示里说可以删（这时记得把[更新通道](auto-update.md#更新通道)改成 `main`）。两个方向换的都只是 `~/.drover/pkg` 这个入口，不留备份。

## 主工作台和仓库目录：`--workspace` / `--repo-dir`

- `--workspace DIR`：**主工作台**，也就是你平时开主会话的目录，编排者的工作目录也是它。它本身不必是 git 仓库。没有默认值：已有 `config.json` 时沿用里面的；第一次安装没传时，终端里会问，非交互时退出码 2、要你用 `--workspace` 指定（见[最短路径](#最短路径)）。
  - 推荐用放代码仓库的那个上级目录（仓库在 `~/code/xxx` 就用 `~/code`）：在这里开主会话，输入框的 `@` 补全出来的是相对它的路径，派发时能直接 `@仓库名`；路由规则只覆盖这个目录，在具体仓库里开的会话虽然会往上读到它，但区块里写明了要忽略。
  - 不能是家目录或它的上级（含 `/`）：Claude Code 会往上找 `CLAUDE.md`、Codex 会加载 `AGENTS.md`，路由规则会进到家目录下所有会话；`.claude/settings.local.json` 也会落进 `~/.claude/`。install 直接拒绝（退出码 2），dry-run 也一样。
  - 仓库分散在几个目录时：仓库最多的那个当主工作台，其余的用 `--repo-dir` 补进去（照样能按名字派发，只是输入框的 `@` 补全不出来）。
- `--repo-dir DIR`：按名字找仓库的目录，可以写多个，按顺序找（你说 `@order-service` 时，依次看 `<目录>/order-service`）。默认就是 workspace。

```bash
# 主工作台是 ~/work，仓库分散在 ~/work/company 和 ~/work 下
python3 install.py --workspace ~/work --repo-dir ~/work/company --repo-dir ~/work
```

上面这条写进 `config.json` 就是 workspace=`~/work`，repo_dirs 两项：`~/work/company` 在前，`~/work` 在后（[配置](configuration.md)的示例就是它）。团队有自己的 profile 时再加 `--profile <名字或目录>`（可选，见[团队 profile 和 playbook](configuration.md#团队-profile-和-playbook)）。

已经有配置（`~/.drover/config.json`）时，重跑 install 不会覆盖它。显式传了 `--workspace` / `--repo-dir` / `--profile` 时，只改传了的那个键：比如只传 `--repo-dir`，就只改 `repo_dirs`，其他键保留。改之前先备份一份。

## install 会改哪些地方

先跑 `--dry-run` 看计划，下面是安装布局（具体规则以 dry-run 的输出为准）：

**两边共用**

- 缺的外部依赖，你同意（或带了 `--install-deps`）时用官方安装脚本装：你选的宿主缺的那个命令行到 `~/.local/bin/claude` 或 `~/.local/bin/codex`，接飞书又一个 node 都没有时 nvm 和 Node 22 到 `~/.nvm`，从 git clone 装又没有 herdr 时 herdr 到 `~/.local/bin/herdr`（见[最短路径](#最短路径)）。这几样是 install 往 `~/.drover` 以外装的全部东西；都在家目录、都不用 sudo。目录不在 PATH 里时，同一次同意里还会往 shell 启动文件（zsh：`~/.zshrc`；bash：macOS 是 `~/.bash_profile`，Linux 是 `~/.bashrc`）末尾加一段带 `# >>> drover PATH >>>` 标记的 PATH（改之前备份，见[最短路径](#最短路径)；drover 自己的 `~/.drover/bin` 不在 PATH 里时也加进这一段，用自带的 herdr 时还有加在末尾的 `~/.drover/tools/herdr/bin`）。装过哪几样、PATH 加在哪个文件都记在安装记录里；`--uninstall` 不删这几样、只列出来，PATH 那一段会删掉。选了 codex 宿主时同一次同意里还有一段 `codex` 函数（见下面 Codex 那一节）
- `~/.drover/releases/<版本>/`：解开的发布包，一版一个目录，更新时只留新装的和上一版；`~/.drover/downloads/`：下到一半的包，做成了就删。这两个目录由安装命令（入口脚本）写，只有 drover 往里放东西
- `~/.drover/tools/herdr/`：发布包自带的 herdr（`<版本>/herdr` 是程序文件，`bin/herdr` 是指向正在用的那一版的软链，见[自带的 herdr](#自带的-herdr)）
- `~/.drover/tools/` 里其余的：验收工具 crapper、dryer（钉提交，各自一个 `.venv`，里面的依赖锁了版本：tree-sitter 0.26.1、tree-sitter-language-pack 1.25.2；装完真分析一段样例代码，分析不了算没装上），本机没有能建 venv 的 Python 3.11+ 时还有 uv 装的 `python/`（没有 uv 时还有 drover 私有的 `bin/uv`，钉版本 0.11.16），tree-sitter 语法包 `grammars/`（装完那次分析先下好 Python 的，别的语言第一次分析时再下）。装不上只记警告；以前装的依赖版本和锁的不一样时，`drover update`、重跑 install 会按锁的版本重装（见[验收工具](quality-tools.md)）；`"quality_tools": false` 时不装
- `~/.drover/pkg` → 包根目录（发布包：软链到 `~/.drover/releases/<版本>`；从 git clone 装的 link 模式：软链到 clone，copy 模式：副本）
- `~/.drover/bin/drover` → `~/.drover/pkg/bin/drover`（所有文档和权限规则里写的都是这个路径）
- `~/.drover/config.json`：`workspace`、`repo_dirs`，传了 `--profile` 时还有 `profile`，传了 `--oncall` / `--no-oncall` 时还有 `oncall: true` / `false`（见[配置](configuration.md)）
- `~/.drover/drover-install.json`：安装记录，记着装了哪些宿主、新建了哪些文件、加了哪些权限规则和 hook、做了哪些备份，以及飞书 oncall 插件是不是 drover 装的、`drover.env` 在哪，shell 配置里的 PATH 那一段、`codex` 函数那一段写在哪个文件。`--uninstall` 按它撤；`--check` 不给 `--host` 时按它查
- `<workspace>/AGENTS.md` 里一段带标记的区块：

  ```
  <!-- drover:routing:begin -->
  …（由包里的 flow/routing.md 渲染：主会话的路由规则）
  <!-- drover:routing:end -->
  ```

  Claude Code 通过 `CLAUDE.md` 里的 `@AGENTS.md` 读它，Codex 直接加载它。分三种情况：
  - 文件不存在：新建，里面只有这个区块。
  - 已有区块：整段替换，**区块外你自己写的内容原样保留**。
  - 有内容但没有标记：区块追加到末尾，并提示"已有内容可能和路由规则重复，请检查"。

  > 已经有 `AGENTS.md` 的话，建议装之前先在里面放一对空标记，位置你自己挑：
  >
  > ```
  > <!-- drover:routing:begin -->
  > <!-- drover:routing:end -->
  > ```
  >
  > install 就会把区块填进这里（整段替换），不再追加到末尾。原来那份里和路由规则重复的通用内容，可以趁这次删掉，只留你个人的部分。

- 飞书 oncall（drover 内置的 herdr-oncall 插件，见[飞书 oncall](oncall.md)；选装：传了 `--oncall`、或者以前已经接上的（安装记录里有、或者 herdr 里装着插件）才做这几项，其余跳过）：
  - 查 Node：一个 node 都没有时用 nvm 装 Node 22（和上面的外部依赖一起问你；没让装、没装上时这一项失败）；有但低于 18 只提示升级（这一项失败）；18～21 提示收不到飞书回复；
  - herdr 插件 `com.codreamer.herdr.oncall` 最低版本为 **0.8.4**，这版让 Codex 待决卡片跨过 drover 唤醒继续保留，并忽略自动看板消息。
    - 没装时执行 `herdr plugin install fulanto/herdr-oncall --ref stable --yes`。已启用的 GitHub 旧版如果跟着 `stable`，就执行 `herdr plugin update com.codreamer.herdr.oncall --yes`。跟着其他分支或没指定分支的旧版会从原仓库改装 `stable`，保留配对。版本已够的不会换分支。
    - 装完再查插件列表。升级还会核对插件目录里的版本和接收程序状态。命令成功但版本仍低、无法核实或接收程序没有换新，都算安装失败。处理后重跑 `~/.drover/bin/drover update`，见[接收程序与会话归属](oncall.md#接收程序与会话归属)。
    - 本地链接的插件不更新，版本低时提示去那个目录 `git pull`。在 herdr 里禁用或用 `drover oncall off` 关掉的插件只提示，不替你开启或升级。
  - 插件配置目录（`herdr plugin config-dir com.codreamer.herdr.oncall` 给的目录）里的 `drover.env`：drover 给插件的几项配置（主会话叫 `drover`、编排者名字以 `orch-` 开头、编排者 / worker 卡多久才推、不引用的飞书消息送主会话、主会话的回答只推飞书提问的回答和以 `【转达】` 开头的转达、飞书发来的图片存到 `~/.drover/oncall-images`），每次整份覆盖。**同目录的 `.env`（你的飞书配对、密钥）drover 不读不写**；要改某一项，写进 `.env`，它优先；
  - 这一项失败（访问不了 GitHub、没有 Node、herdr 没在运行）只记这一项失败、写明原因，其余照装，退出码 1（和没装 herdr 时一样）。

**Claude Code（`--host` 含 claude）**

- `~/.claude/commands/drover.md` → `~/.drover/pkg/flow/dispatch.md`（`/drover` 命令，编排者用的流程主干；拆出去的 `spawn.md`、`integrate.md` 等几份在同一目录，编排者走到那一步按路径读）
- `~/.claude/skills/herdr/SKILL.md`：没有时用 `herdr --skill` 生成
- 权限规则追加进 `~/.claude/settings.json` 的 `permissions.allow`（这里的规则对本机所有 Claude Code 会话生效，包括 worker）：drover CLI 只放行 `heavy`（worker 只用它，它只执行构建 / 测试工具），`~` 和完整路径两种写法各一条：`Bash(~/.drover/bin/drover heavy:*)`、`Bash(/Users/me/.drover/bin/drover heavy:*)`（按你的家目录写）。规则按命令原文的开头匹配，只有 `~` 那条时，agent 写成完整路径的命令就会弹确认框。另外放行 `~/.drover` 和 `~/.herdr/worktrees` 的读写（`Read(~/.drover/**)`、`Edit(~/.drover/**)` 等），`herdr agent` / `pane` / `worktree` / `workspace list` / `tab list` / `status`。以前的版本在这里放行整个 drover CLI（`Bash(~/.drover/bin/drover:*)`），worker 跑 `accept --verify "<任意命令>"`、`push`、`cleanup` 也不弹框；重跑 install（自动更新也会跑）时把它从这里删掉、挪到主工作台
- `~/.claude/settings.json` 的 `hooks.PreToolUse` 加一项 cd+git 拦截 hook（matcher `Bash`，跑装好的包里的 `~/.drover/pkg/hooks/cd_git_guard.py`，timeout 5 秒）：拒绝同一条命令里既有 cd 又有 git 的命令（不分先后：`cd <目录> && git …`、`git … && cd <目录>` 都算，和 Claude Code 内置检查的范围一样），把 `git -C <目录> …` 的改法（`cd <目录> && git …` 这种形状直接给出整条命令）回给 agent，让它自己改写重试。为什么要它：这种写法会触发 Claude Code 内置的安全确认，这个确认不走白名单、也没有 "don't ask again"，每条都要人批；编排者和 worker 派出去的子代理（Explore 等）看不到 CLAUDE.md 和任务书里"用 `git -C`"的规则，最爱这么写。hook 对子代理也生效，而且在内置确认之前执行。你已有的其他 hook（比如 herdr 的 `SessionStart`）、其他 `PreToolUse` 项原样保留；hook 自己出任何问题都放行，不会挡住正常命令
- `~/.claude/settings.json` 的 `hooks.SessionStart` 加一项主会话登记 hook（不设 matcher，跑 `~/.drover/pkg/bin/drover main-register --hook`，timeout 15 秒）：每次会话开始（新开、`/clear`、resume），把主会话在 herdr 里改名为 `drover`，飞书 oncall 靠这个名字认主会话。为什么每次都跑：herdr 的名字跟着 pane 里当前的 agent 走，`/clear`、退出重开都会被清掉。登记上了顺带在后台开看板 tab（和 `drover board --tab` 同一个结果，已经开了就复用；不等它，开失败只写进 `~/.drover/board-tab.log`，不影响登记）。不是主会话的（工作目录不是主工作台、在编排者的 `orch` workspace 里、没在 herdr 里）直接跳过。它只在一种情况下往会话里输出：工作目录是主工作台、终端却是桌面版 Herdr 的（没有 `HERDR_ENV=1`、有 `HC_TERMINAL_ID`），这时会话开头显示一句话，说明这是桌面版 Herdr 的终端、drover 要在命令行版 Herdr 里用、在这个终端里运行 `~/.drover/bin/drover start` 就进去了（同一句也进模型的上下文）；别的情况什么都不输出，出错也一律放过
- `~/.claude/settings.json` 的 `hooks.UserPromptSubmit` 加一项主会话读新规则 hook（不设 matcher，跑 `~/.drover/pkg/bin/drover rules --hook`，timeout 10 秒）：[自动更新](auto-update.md)改了 `AGENTS.md` 里的 drover 规则后，你的下一条消息提交时把规则的改动一起送进主会话，不用 `/clear`。同一个 hook 还看主会话的追踪（`drover watch --main`）在不在跑（按它的心跳 `~/.drover/main-watch-live.json` 和写心跳的进程判断）：没在跑就往上下文里送一句提醒，让主会话先用后台 Bash 挂上 `drover watch --main --until-event` 再处理这条消息。本机每个 Claude Code 会话的每条消息都会跑它：不是主会话（`session_id` 不是 `~/.drover/main-session.json` 记的）时什么都不输出；是主会话、规则没变、追踪也挂着时同样不输出。常见路径不调 herdr、不跑 git；出错也一律放过，退出码恒为 0，不会拦你的消息
- 权限规则追加进 `<workspace>/.claude/settings.local.json`：整个 drover CLI（`Bash(~/.drover/bin/drover:*)` 和写成完整路径的同一条：主会话和编排者都在主工作台里起，拿得到；worker 在 worktree 里，拿不到）、`Skill(drover)`、`Skill(herdr)`、`Bash(herdr workspace *)`、`Bash(herdr tab *)`
- `<workspace>/CLAUDE.md` 里要有 `@AGENTS.md` 这一行（文件没有就新建，有但缺这一行就追加）
- `herdr integration install claude`：装 agent 状态 hook，Herdr 靠它判断 agent 是 working、idle 还是 blocked。已经是 current 时不执行

**Codex（`--host` 含 codex；设了 `CODEX_HOME` 时用它代替 `~/.codex`）**

- `~/.codex/skills/drover` → `~/.drover/pkg/codex/skills/drover`（`$drover` 技能，入口壳，让 codex 去读同一份流程正文）
- `~/.codex/skills/herdr`（`$herdr` 技能）：已有就不动；没有时，有 `~/.claude/skills/herdr` 就软链过去，否则用 `herdr --skill` 写一份
- `herdr integration install codex`：已经是 current 时不执行
- `~/.codex/config.toml` 的 `sandbox_mode` 不是 `danger-full-access` 时**只打印提示，不改**（原因见[Codex 注意事项](usage.md#codex-注意事项)）
- 装完之后的主工作台 `AGENTS.md` 比 Codex 的读取上限大时（`~/.codex/config.toml` 顶层的 `project_doc_max_bytes`，没设是 32768 字节；Codex 把超出的规则直接丢掉）同样**只打印提示，不改**：提示里写着文件多大、上限多少、该加哪一行（见[Codex 注意事项](usage.md#codex-注意事项)）
- **shell 配置末尾一段 `codex` 小函数**（`# >>> drover codex >>>` / `# <<< drover codex <<<`，写哪个文件和 PATH 那一段一样：zsh 是 `~/.zshrc`，bash 在 macOS 上是 `~/.bash_profile`、Linux 上是 `~/.bashrc`）。为什么要：Herdr 窗口里手敲、不带 `--no-daemon` 的 `codex` 会连上 Codex 的共享后台服务，命令在后台服务启动那一刻的环境里跑，drover 认不出它在哪个窗口、当不了主会话（Codex 没有关掉这一点的配置或环境变量，只认命令行参数）。函数只在 Herdr 的窗口里（`HERDR_ENV=1`）、只对打开对话界面的用法（`codex`、`codex "提示词"`、只带选项的、`codex resume` / `fork` / `agents`）在最前面加一个 `--no-daemon`；已带 `--no-daemon` 或 `--remote` 的不再加（同一层两个 `--no-daemon`、`--no-daemon` 和 `--remote` 一起，Codex 都会报错退出）；Herdr 外面、`codex exec`、`login`、`mcp` 这类原样。认子命令按"不加的"那张表（`codex --help` 里除 `resume`、`fork`、`agents` 以外的全部）：以后 Codex 多了打开界面的子命令，自动带上。
  - 你自己定义了 `codex` 函数的以你的为准（定义在这一段前面的，这一段不定义；在后面的，后定义的生效）。`alias codex='codex …'` 这种同名别名照样经过函数（别名展开出来的 `codex` 落到函数上，两边都生效）；指向完整路径或 `npx` 的别名、用完整路径敲的、fish 这类 drover 不写配置的 shell 管不到，照[Codex 注意事项](usage.md#codex-注意事项)自己带 `--no-daemon`。
  - 什么时候写：和装依赖、加 PATH 同一次同意（交互终端里一句 `[Y/n]`，或者 `--install-deps`）；改之前备份；只选 Claude Code 的不写。非交互（agent 的 shell、`--json`、`drover update`）不写，只记一条提示，后果和修法写在提示里。内容和这一版不一样（旧版）时和没有一样处理，同样要同意才换。
  - 已经装好的机器（包括 `drover update` 更新过来的）要自己补一次：在终端里运行 `python3 ~/.drover/pkg/install.py --host codex`（copy 方式装的再加 `--mode copy`），同意加这一段，再开新终端；Herdr 里已经开着的窗口要新开一个（或者在里面 `exec zsh`）才用得上。带 `--host codex` 是为了只补 codex 这几项：不带时按本机自动判断宿主，机器上有 `~/.claude` 的会多装一套 Claude Code 的规则和 hook。
  - 写在了哪个文件记在安装记录里；`--uninstall --host codex`、全部卸载时只删这一段，其余内容不动。
- 不装主会话登记 hook 和读新规则 hook：codex 的 `SessionStart` hook 在第一条消息时才跑，新加的 hook 还要你手动信任，信任之前所有 codex 会话（包括 drover 起的 codex 编排者、worker）启动都会卡在 "Hooks need review" 上。Codex 主会话按路由规则在第一条消息时跑 `drover main-register` 登记，新规则由挂在后台的 `watch --main --wake` 送进来，追踪没挂着时看 `board --json` 的 `drover` 字段（新规则怎么用上见[自动更新](auto-update.md)）

**备份和幂等**

- 要替换的位置原来是实体文件 / 目录（或者指向别处的软链），而且内容和要装的不同：先备份成 `<原名>.bak-drover-<YYYYmmdd-HHMMSS>` 再换。内容相同的直接换成软链，不备份。
- 改 settings、`CLAUDE.md`、往没有标记的 `AGENTS.md` 追加区块之前，先复制一份备份。替换已有区块不备份，区块归 drover 管。
- Codex 技能目录的备份**不放在原地**，而是放到 `~/.drover/backups/codex-skills/`。Codex 会递归扫描 skills 目录，备份放在那里会多出一个同名的 drover 技能。
- 权限规则只追加缺的，不删、不重排你已有的规则，JSON 里的其他键原样保留（唯一会删的是 drover 以前加进全局的 `Bash(~/.drover/bin/drover:*)`，见上）。cd+git 拦截 hook、主会话登记 hook、读新规则 hook 同理：只追加这一项，脚本路径变了就更新那一项。同一个文件（`~/.claude/settings.json` 的规则和 hook）一次只备份一份。
- 已经装对的项跳过：重跑 install 是幂等的，不会产生新备份，也不会重复加规则。

## 检查、更新、卸载

```bash
python3 ~/.drover/pkg/install.py --check    # 装好以后在哪都能这样跑
```

- 逐项列出装没装对（`✓` 对、`!` 提示、`✗` 没装对），以及依赖齐不齐。缺必需依赖时，那一行下面给出官方装法（`装法：…`）；herdr 装了但不在 PATH 里也算缺，会告诉你把哪个目录加进 PATH。
- 不给 `--host` 时，按安装记录里的宿主查。
- 必需依赖缺失，或者有项没装对，退出码 1。飞书 oncall 这几项：没有 Node、插件没装、`drover.env` 不在算没装对（没接飞书的不查，不算失败）。
- 下面几种只算提示，不影响退出码：路由区块过期（和当前的 `flow/routing.md` 渲染结果不同）、copy 副本过期、codex 的 `sandbox_mode` 不是 `danger-full-access`、主工作台 `AGENTS.md` 比 Codex 的读取上限（`project_doc_max_bytes`）大、选了 codex 宿主却没加 `codex` 函数那一段（或者是旧版；提示里写后果和修法 `python3 ~/.drover/pkg/install.py --host codex`，见[上面](#install-会改哪些地方)）、Node 低于 22、插件版本低于 0.8.4、插件在 herdr 里被禁用或自己的开关关着、`drover.env` 内容过期、验收工具没装 / 版本不对 / `.venv` 坏了 / 没有 Python 3.11+。`drover update` 结束时也跑一次检查，有提示项时那一行列出名字，后面跟"详情跑 python3 ~/.drover/pkg/install.py --check"。

**更新**

```bash
~/.drover/bin/drover update             # 装新版本（默认下发布页上最新的发布包，见 docs/auto-update.md"更新通道"）、重跑 install、检查，最后告诉你下一步
~/.drover/bin/drover update --dry-run   # 只看有没有新版本：只查发布页上最新的版本，不下载、不跑 install、不写文件
```

在主会话里说"更新 drover"也行，它替你跑，再把结果和下一步转告你。平时不用手动跑：装好之后后台会[自动更新](auto-update.md)。

- **装哪一版**：按更新通道（[自动更新](auto-update.md#更新通道)）。默认的 `release` 通道跟发布包：查发布页上最新的版本，比装着的新就下载、校验、解到 `~/.drover/releases/<版本>`，跑新包的 install，`~/.drover/pkg` 换到新版本，`~/.drover/releases` 下只留新装的和上一版；最新的比装着的旧不回退。发布页上还没有版本、连不上、校验不对时什么都不换，说明原因、退出码 1。`main` 通道（开发 drover 的人，机器是 git clone 装的）跟 git：fetch 上游、只快进、按原来的 `--mode` / `--host` 重跑 clone 里的 install。`update_channel` 写了不认识的值：报错，什么都不改。
- **机器还是 git clone 装的**（以前的装法）：默认的 `release` 通道下，`update` 把安装换成发布包，换成了第一行说一句，原来的 clone 不删；clone 里有本地改动、装着的提交不是发布过的版本时不换，退出码 1，原因里写着办法。细节见[已经用 git clone 装的机器](auto-update.md#已经用-git-clone-装的机器换成发布包)。
- **宿主按安装记录**（`~/.drover/drover-install.json`），不会因为本机有 `~/.codex` 就多装一套。
- **重跑 install、再检查**：每次都重跑（已经装对的项跳过；不碰飞书配对的 `.env`、`AGENTS.md` 区块外的内容、`settings.json` 里已有的规则），过期的路由区块顺带刷新；然后跑一次 `--check`。
- **最后几行中文**：从哪个版本更新到哪个版本（写版本号，比如 `drover 已更新：v0.1.0→v0.2.0（3 个新提交）`；写法见[版本号怎么写](auto-update.md#版本号怎么写)）、几个新提交和标题、install 改了哪几项、检查结果和下一步。路由区块这次改了 → 主会话跑 `drover rules` 读入改动就生效，不用 `/clear`（[自动更新](auto-update.md)；也可以 `/clear`，Codex 用 `/new`）；编排者流程（`flow/dispatch.md`、拆出去的几份、Codex 入口的 `SKILL.md`）变了 → 正在跑的编排者已经读过的按旧的做，还没走到的步骤会读到新的，新起的用新流程（为什么拆出去的也算，见[自动更新](auto-update.md#正在跑的编排者和-worker)）；都不涉及就不用做别的。加 `--json` 输出一个 JSON 对象（`channel`、`release` 是这次的通道和目标版本，`from_tag`、`to_tag` 是更新前后的版本号）。`--dry-run` 在 `release` 通道下报装着的是什么、当前版本、发布页上最新的版本、去掉 `--dry-run` 会怎样（更新了什么在包里，不下载拿不到，不报）；`main` 通道下报落后几个提交和标题、本地能不能快进、`flow/routing.md`、`install.py` 和编排者流程的几份有没有变。
- **手动 `update` 和后台的自动更新（[自动更新](auto-update.md)）用同一把机器级的锁**：自动更新正在跑时，手动的先说一句再等它跑完，两个 install 不会同时改 `settings.json`、`AGENTS.md`。
- **想顺手改安装参数**（加 `--profile`、`--oncall`、换 `--host`）：`python3 ~/.drover/pkg/install.py <参数>`（copy 方式装的再加 `--mode copy`），用装着的那一版重跑 install，不换版本。把安装命令再跑一遍也行（参数接在 `sh -s --` 后面），那样会顺便装上最新的发布包。

**卸载**

```bash
python3 ~/.drover/pkg/install.py --uninstall --dry-run    # 先看会撤掉什么
python3 ~/.drover/pkg/install.py --uninstall              # 两个宿主都撤
python3 ~/.drover/pkg/install.py --uninstall --host codex # 只撤 Codex 那一套
```

按安装记录 `drover-install.json` 撤，只撤 install 自己加的东西：

- **撤掉**：
  - 指向 drover 的软链（指向别处的不动）。`~/.drover/pkg` 这个软链指向的目录：在 `~/.drover/releases` 里的随下一条一起删，在别处的（git clone）不动；
  - 发布包的两个目录 `~/.drover/releases`、`~/.drover/downloads`，整个删（解开的各版发布包、下到一半的文件；正在跑卸载的这一份也在里面，照删）；
  - copy 模式的副本（有 `.drover-copy` 标记的才删）；
  - `AGENTS.md` 里的 drover 区块（安装记录里的每个主工作台都撤）；
  - install 新建的 herdr 技能和 `CLAUDE.md`（`CLAUDE.md` 只在内容没改过时删）；
  - 权限规则里 install 加的那几条（你原来就有的不删）；
  - install 加的 cd+git 拦截 hook、主会话登记 hook、读新规则 hook（只撤安装记录里的这几项，别的 hook 不动；`PreToolUse`、`SessionStart`、`UserPromptSubmit`、`hooks` 撤空了就去掉）；
  - 飞书 oncall 的 `drover.env`；插件本身只在安装记录里记着"是 drover 装的"时才 `herdr plugin uninstall`，你原来就装着的不动；
  - `~/.drover/tools` 里除 `herdr/` 以外的（验收工具、它们用的 Python / uv、语法包）；
  - shell 配置里 drover 加的 PATH 那一段（按安装记录找文件，只删这一段，改之前备份；文件是 install 新建的、删完是空的就整个删）；
  - shell 配置里 drover 加的 `codex` 函数那一段（撤 codex 时就删，`--host codex` 也删；做法同上）；
  - 安装记录本身。
- **保留**：`config.json`（重装时沿用，不要了可以手动删）、任务记录 `~/.drover/<slug>/`、worktree、herdr 的 agent 状态 hook、插件配置目录里的 `.env`（飞书配对还在，以后重装不用重新扫码）。
- **自带的 herdr 留着**（`~/.drover/tools/herdr/`）：删了会断掉正在跑的会话。卸载的输出把它列在"没删的工具"里，附手动删法：先 `~/.drover/tools/herdr/bin/herdr server stop`（会结束所有正在跑的会话），再 `rm -rf ~/.drover/tools/herdr`。
- **copy 模式装的**（开发 drover 的人）：要在 clone 里跑 `python3 install.py --uninstall`。从 `~/.drover/pkg` 那份副本里跑时，副本自己不删，会提示你从 clone 跑或者手动删。
- **drover 替你装过的 herdr（从 git clone 装时）、claude / codex、nvm / Node 不删**：你也可能单独用它们，删 herdr 还会断掉正在跑的会话。卸载的输出里列出这几样（安装记录里记着哪些是 drover 装的）和手动删法，比如 herdr 是先 `herdr server stop` 再删 `~/.local/bin/herdr`，Claude Code 照官方步骤删 `~/.local/bin/claude` 和 `~/.local/share/claude`，nvm 删 `~/.nvm`。shell 配置里 drover 加的 PATH 那一段会删掉，还要在新终端里直接用它们，就自己把 `~/.local/bin` 加回 PATH。
- **带 `--host`** 时只撤那个宿主的项。另一个宿主还装着的话，共用的包、脚本入口、路由区块、飞书 oncall 都保留。
- `.bak-drover-*` 备份**不会自动还原**，只列出来让你自己决定（见[想回滚](troubleshooting.md#想回滚)）。
