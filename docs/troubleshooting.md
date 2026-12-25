# 排障

## 安装命令下载失败，或者校验不对

[安装命令](install.md#最短路径)先下载发布包，再装。下载这一段出问题时，它打印一句原因就退出，**机器上什么都没换**（原来装着的版本照常能用）。按退出码看：

| 退出码 | 它说什么 | 怎么办 |
|---|---|---|
| 1 | 缺某个命令（`git`、`python3`、`curl`、`tar`、`mktemp`，或者算校验值的 `sha256sum` / `shasum`）；或者建不了临时目录、`~/.drover` 下建不了目录；或者"发布页上没有给这个系统打的包" | 缺命令的装好再重跑（缺 `git`、`python3` 时它给出装法，这时一个字节都还没下）。发布包只有 macOS、Linux 的 arm64 / x86_64 四种 |
| 2 | 参数写错了（比如 `--version` 后面没跟版本号、`DROVER_FETCH_TRIES` 不是正整数） | 照它说的改 |
| 3 | 发布页上还没有发布版本 | 等作者发版 |
| 4 | "连不上发布页"或"下载 … 失败"，后面带试了几次、curl 的退出码 | 网络或代理不通。网络好了重跑同一条命令：下到一半的包留在 `~/.drover/downloads/<版本>/`，重跑接着下。带了 `--version` 时报"这一版没有 …"，是版本号写错了，或者这一版的文件还没传完 |
| 5 | 包的校验值和发布页上 `SHA256SUMS` 里的不一样（它已经自己删掉重下过一次，两次都不对），或者 `SHA256SUMS` 里没有这个包 | 包没有被解开，对不上的那个文件已经删了，重跑会从头再下。设过 `DROVER_RELEASE_BASE`（或 `config.json` 里的 `release_base`）的，看它指的地址上是不是同一版的完整一套文件 |
| 6 | 解不开包；或者包里的版本和发布页上的 `VERSION` 对不上；或者发布页上的 `VERSION` 不是 `version=`、`commit=`、`herdr=` 三行 | 包和发布页上的说明对不上，它不装。要先用起来，可以带 `--version vX.Y.Z` 装另一个版本 |

- 网络慢、总是断：默认每个文件最多试 3 次，卡住（每秒不到 1 KB 持续 60 秒）就断开重试。可以用环境变量调，见[入口脚本认的环境变量](configuration.md#入口脚本认的环境变量)。
- 自动更新和 `drover update` 下新版本走的是同一个脚本，失败时报的是同样的话，旧版本照常用，下一次再试（见[自动更新](auto-update.md#release-通道跟发布包)）。
- 包下好了、后面 `install.py` 报的错不在这一条里：缺宿主见[没装 claude / codex](#没装-claude--codex或者缺-gitpython3)，某一项没装对见[`--check` 报某项没装对](#--check-报某项没装对)。

## 自带的 herdr 坏了，或者不见了

只和用发布包装、机器上又没有你自己装的 herdr 的情况有关（这时 drover 用的是包自带的那份，见[自带的 herdr](install.md#自带的-herdr)）。

现象：`drover start`、`drover preflight` 报"找不到 herdr 命令：重跑一遍 drover 的安装命令把自带的那份取回来"；或者 `--check` 的依赖栏里 `herdr` 那一行算缺，装法写的是"重跑 install"；或者 install 里"herdr 命令"那一项说自带的 herdr 不在、校验值对不上。

什么时候会这样：`~/.drover/tools/herdr/` 里的程序文件被删了；或者手工跑过 `herdr update`，把自带那份升成了别的版本（校验值就和这一版 drover 钉的对不上了）。

怎么办：

```bash
# 重跑安装命令（带上你的宿主），它会把自带那份取回来
curl -fsSL https://github.com/fulanto/drover/releases/latest/download/install.sh | sh -s -- --host claude
# 包还在的话，重跑包里的 install 也一样；手动更新每次都重跑 install，也行
python3 ~/.drover/pkg/install.py
~/.drover/bin/drover update
```

- install 做的事：对不上的那份挪到旁边（`herdr.bak-drover-<时间>`，不删），让入口脚本重新取一份带 herdr 的包，取回来再核对一次；对得上就接着装，正在用的那个软链 `~/.drover/tools/herdr/bin/herdr` 不在就建上。自动更新装新版本时重跑的也是这个 install，做的是同样的事。
- 取不回来：这一项报失败，退出码 1，"结果"里是这次的报错（常见的是连不上发布页），"提示"里写了办法：网络好了用同样的参数重跑；或者自己装一份命令行版 herdr（`curl -fsSL https://herdr.dev/install.sh | sh`，或 `brew install herdr`）再重跑，PATH 上有你自己的 herdr 时 drover 就用你那份。
- `--check` 只看不取：它报缺，要重跑 install 才会取。
- 程序在、只是软链没有：不算坏，`drover start` 和 install 都会把软链建上。
- 按名字敲 `herdr` 报找不到命令，但 `drover start` 能用：自带那份的目录 `~/.drover/tools/herdr/bin` 不在这个终端的 PATH 上（没让 install 加，或者还没开新终端）。用完整路径 `~/.drover/tools/herdr/bin/herdr`，或者把这个目录加到 PATH 末尾；`drover start` 开出来的 Herdr 窗口里可以直接敲 `herdr`。
- 不要手工升级自带的那份。它的版本跟着发布包走：drover 更新换了钉的版本之后，等 Herdr 的后台停过、下一次 `drover start` 起后台时换上。

## 没装 herdr

用安装命令（发布包）装的不会遇到这一条：包自带一份 herdr，不用另装，它出了问题见上一条。下面说的是从 git clone 装的（[开发 drover 的人](development.md#从-git-clone-安装开发-drover-的人)）。

install 的计划里，"安装 herdr"排在最前面几项：herdr 要装进的 `~/.local/bin`（或者 drover 自己的 `~/.drover/bin`）不在 PATH 上时，第一项是"把命令所在的目录加进 PATH"，第二项才是"安装 herdr"（见[最短路径](install.md#最短路径)）。在终端里直接跑，正式安装前会和别的缺的依赖一起问你一句 `[Y/n]`；在管道、CI 或者 `--json` 下不会装，计划里那一项是 `✗`，提示里给出官方命令，退出码 1。处理：

```bash
./install.sh --install-deps                      # 在 clone 里跑：不问，直接用官方脚本装（连同选定宿主缺的 claude / codex），装完接着把剩下的装好
# 装过一次以后，在哪都能这样重跑（copy 方式装的再加 --mode copy）：
python3 ~/.drover/pkg/install.py --install-deps
# 或者自己装，再重跑 install：
curl -fsSL https://herdr.dev/install.sh | sh     # 官方安装脚本，装到 ~/.local/bin/herdr
brew install herdr                               # 或者 Homebrew
```

- 装完 `~/.local/bin` 不在 PATH 里：你同意过的，install 已经往 shell 配置里加了 drover 那一段，开一个新终端就好；没让加的（答了 n、非交互），重跑 install 时加 `--install-deps` 会加，或者自己把 `export PATH="$HOME/.local/bin:$PATH"` 加进 `~/.zshrc`（bash 用 `~/.bashrc`）再开新终端。drover 自己找 herdr 不只看 PATH，还看 herdr 的官方安装目录（`HERDR_INSTALL_DIR`、`~/.local/bin`），所以 drover 的命令照样能用；加 PATH 是为了在终端里能按名字敲 `herdr`。
- 安装脚本失败（报 `curl` 退出码、下载超时、校验和不对）：install 里"herdr 命令"那一项的"结果"是脚本的原始报错，"提示"里直接写怎么办。常见原因是网络慢：官方脚本限 120 秒下完约 30 MB 的安装包，超时就失败。用同样的参数重跑一次 install（只补没装上的，装好的会跳过）；或者先 `brew install herdr` 再重跑。官方脚本要 `curl`、`awk` 和一个算 sha256 的工具，没有 `curl` 时 install 会直接提示你先装 `curl` 或改用 Homebrew。
- 内网有 herdr 的镜像时，可以设环境变量 `DROVER_HERDR_INSTALLER="<你的安装命令>"`，install 会用它代替官方命令（照样要你同意或带 `--install-deps`）。claude、codex、Node 同理（见[最短路径](install.md#最短路径)）。
- 装好 herdr 之后开主会话敲 `drover start`，见下一条和[开主会话](usage.md#开主会话)。

## 装的是桌面版 Herdr

现象：装过 Herdr、平时也在用，但 install 说没装 herdr，或者终端里输入 `herdr` 报找不到命令；或者 drover 装好了，在 Herdr 里开的会话却起不了编排者。

原因：Herdr 有两个程序。drover 用的是**命令行版 Herdr**（官网叫 Herdr TUI，在终端里输入 `herdr` 打开）。**桌面版 Herdr**（Herdr app，一个独立的桌面应用，底下是 `herdr-core`）是另一个程序，两个互不相通：装了桌面版，机器上也没有 `herdr` 命令，drover 在桌面版里用不了，也不打算适配它。

怎么办：

1. 命令行版和桌面版互不影响，桌面版不用卸。用安装命令（发布包）装的：命令行版包里自带，不用另装，重跑安装命令会核对它（见[自带的 herdr 坏了，或者不见了](#自带的-herdr-坏了或者不见了)）。从 git clone 装的：再装一份命令行版，重跑 `./install.sh`（或 `./install.sh --install-deps`），它照常装；也可以自己 `brew install herdr`。install 认出机器上有桌面版时，会在计划里"herdr 命令"那一项的"现状"、装完的"下一步"、`--check` 依赖栏 herdr 那一行下面说明这件事（怎么认的见[机器上有桌面版 Herdr 时](install.md#机器上有桌面版-herdr-时)）。
2. 开主会话时，在终端里运行 `drover start`（不在 PATH 上就用 `~/.drover/bin/drover start`），不是打开桌面应用。桌面版自带的终端也是终端：在里面敲这条命令，它会打开命令行版 Herdr、在主工作台起好主会话并把你带进去。后面的事见[开主会话](usage.md#开主会话)。
3. 拿不准现在开的是哪个：`python3 ~/.drover/pkg/install.py --check` 的依赖栏里，`herdr` 那一行有路径就是命令行版装好了。

## 没装 claude / codex，或者缺 git、python3

- 你选的宿主（`--host`）还没装：和 herdr 一起问你、或者带 `--install-deps` 时用官方安装脚本装上（[最短路径](install.md#最短路径)）。装不上（网络）只提示，drover 的入口照样装，按提示里的官方命令装好就行，不用重跑 install。装好后登录要你自己来：`claude` 第一次运行时按浏览器提示登录，Codex 先 `codex login`。
- 两个宿主都没检测到、又没传 `--host`：install 退出码 2，提示你用 `--host claude|codex|both` 说要哪个，也列出 Claude Code（`curl -fsSL https://claude.ai/install.sh | bash`）和 Codex（`curl -fsSL https://chatgpt.com/codex/install.sh | sh`）的官方安装命令。
- 安装命令（或者 clone 里的 `./install.sh`）报"缺 git""缺 python3"或者"python3 版本太旧"：按它打印的装法装好再重跑。macOS 一般 `xcode-select --install` 弹出的系统框点一下就都有了；Linux 上那几条要 sudo，install 不替你跑，你自己在终端里装。

## 不在 Herdr 里

`drover preflight` 报"不在 Herdr 中（HERDR_ENV 不是 1）"、"herdr server 没在运行"或"找不到 herdr 命令"。

主会话必须开在 Herdr 的 pane 里：在终端里运行 `drover start`（不在 PATH 上就用 `~/.drover/bin/drover start`），它把 Herdr 开起来、在主工作台起好主会话并把你带进去，已经开着就直接接进去（见[开主会话](usage.md#开主会话)）。在普通终端里直接启动 claude / codex 开的会话起不了编排者。报"找不到 herdr 命令"是机器上找不到能用的 herdr（PATH、herdr 的官方安装目录、发布包自带的那份都没有），那句话里写着怎么办：用发布包装的见[自带的 herdr 坏了，或者不见了](#自带的-herdr-坏了或者不见了)，从 git clone 装的见[没装 herdr](#没装-herdr)。明明在 Herdr 里、主会话是 Codex，却报这一条的，见[下一节](#在-herdr-里drover-却说不在-herdr-中或认错窗口codex)。

## 在 Herdr 里，drover 却说不在 Herdr 中或认错窗口（Codex）

现象：主会话是 Codex，开在 Herdr 的窗格里，可 drover 报"这个 Codex 会话连着 Codex 的共享后台服务……drover 认不出它是哪个窗口"（`reason` 是 `codex_server`），派不出编排者；旧版 drover 在这种情况下报"不在 Herdr 中""不在 Herdr 的 pane 里"，或者悄悄认错：把别的窗格登记成主会话、改别的窗格的名字。Codex 自己查会看到命令环境里没有 `HERDR_ENV`、`HERDR_PANE_ID`（或者是别的窗格的），线程 ID 和 herdr 给这个窗格记的会话 ID 对不上。
同一个原因的另外几种样子：
- 看板上（文本、`--plain`、看板 tab，`--json` 是 `main_problem`）多一行"主会话窗格 <窗格> 里的 Codex 没带 --no-daemon 起，连着 Codex 的共享后台服务……在它里面输入 /quit，再运行 ~/.drover/bin/drover start --kind codex"；飞书发的消息 30 秒后回"没找到主会话"。看板不再给这样的 Codex 补登记（改名 drover），旧版看板替它起过名的照样提示、不改它的名字。
- `drover start` 说"没用 pane <窗格> 里的 Codex 当主会话……"，另起了一个新的主会话：那个 Codex 不用了就在它里面 `/quit`。
- `drover start` 报"herdr 里叫 drover 的主会话（pane <窗格>）是 Codex，没带 --no-daemon 起……名字被它占着，这次没接管、也没另起"（`reason` 是 `codex_server`）：照下面先在那个窗格里 `/quit`，再敲 `drover start --kind codex`。

drover 怎么看出来的：herdr 给的窗格前台进程（`herdr pane process-info`）里 codex 的启动参数带没带 `--no-daemon`（herdr 没给参数的用 `ps` 补读）；参数读不到的不改名、不提示，`drover start` 照常接管它但不起名，等看板之后再看。只认 `--no-daemon`：手敲时带了 `-c`、`--profile` 这类参数的 Codex 其实也不连后台服务，但会被当成连着的，照下面重开一次就好。

原因：这个 Codex 不是带 `--no-daemon` 起的，连的是 Codex 的共享后台服务。命令在后台服务的进程里跑，用的是后台服务启动那一刻的环境（官方 [app-server-daemon/README.md](https://github.com/openai/codex/blob/main/codex-rs/app-server-daemon/README.md)："Shared clients use the environment inherited when the daemon started … per-client environment isolation is not provided"），不是这个窗格的：后台服务在 Herdr 外起的，环境里没有 Herdr 的变量；在别的窗格里起的，记着那个窗格。herdr 的会话钩子也就报不上这个会话。drover 起的 Codex 都带 `--no-daemon`；不带的多半是自己手敲的 `codex`，或者 herdr 重启后自己拉回来的主会话。桌面版 Codex 也是这样跑命令的。

怎么办（报错里也写着）：
1. 在这个 Codex 里输入 `/quit` 退出。
2. 在同一个窗格里敲 `~/.drover/bin/drover start --kind codex`：它在主工作台起一个新的主会话（带 `--no-daemon`，用主工作台里空着的窗格，没有就新开一个 workspace），焦点跟过去，原来这个窗格留在 shell 里。
3. 要接着刚才那段对话的，第 1 步之后改敲 `codex fork --no-daemon -s danger-full-access <会话 ID>`（会话 ID 报错里填好了；没填的在 Codex 里输入 `/status` 看）。不用 `codex resume`：退出后原来那份还被后台服务占着，resume 停在 "This conversation is open in another app"；fork 出的新会话带着原来的对话。
用的是桌面版 Codex 的：drover 只能在 Herdr 里用，在终端里运行 `~/.drover/bin/drover start`。

以后在 Herdr 窗口里手敲 `codex` 也不再这样：在终端里运行 `python3 ~/.drover/pkg/install.py --host codex`（copy 方式装的再加 `--mode copy`），同意往 shell 配置里加 `codex` 函数那一段，再开新终端（Herdr 里已经开着的窗口要新开一个）。之后在 Herdr 窗口里敲 `codex`、`codex "提示词"`、`codex resume <会话 ID>`、`codex fork` 这类打开对话界面的用法，会自动在最前面加 `--no-daemon`；herdr 重启后在窗口里敲的裸 `codex resume <会话 ID>` 也一样。`python3 ~/.drover/pkg/install.py --check` 里"Herdr 窗口里手敲的 codex 自动加 --no-daemon"那一项是 `!`，就是还没加。带 `--host codex` 是只补 codex 这几项（不带会按本机自动判断宿主，有 `~/.claude` 的机器会多装一套 Claude Code 的）。管不到的（fish 这类 shell、用完整路径或 `npx` 起的、不想改 shell 配置的）还是自己带 `--no-daemon`，细节见[安装说明](install.md#install-会改哪些地方)。

## agent 状态不对、一直是 unknown

Herdr 靠 agent 状态 hook 判断 working / idle / blocked，hook 没装或版本旧了，状态就不准。

```bash
herdr integration status            # claude、codex 应该是 current
herdr integration install claude    # 不是 current 就重装（codex 同理），或者重跑 python3 ~/.drover/pkg/install.py
```

重装 hook 后，已经在跑的 agent 重启一下最稳妥。

## herdr 重启后 agent 参数不对

herdr 重启后拉回的编排者、worker 换了模型 / effort、少了附加目录、codex 沙箱变只读，或者续回了 `/clear` 之前的旧会话：herdr 用的是它自己拼的裸续命令（只有会话 ID），没用 drover 报的完整续命令。drover 起的 agent 起好就报，会话变了由后台维护每分钟重报（[herdr 重启后按原参数拉回](reference.md#herdr-重启后按原参数拉回)）。查：

```bash
~/.drover/bin/drover upkeep                       # 手动同步一次：resume_sync 的 reported 是这次补报的，failed 里有报不上的原因
herdr integration status                          # claude、codex 要是 current：会话 ID 是这个 hook 报的，没有会话 ID 就没法报
```

- worker 记录（`~/.drover/<slug>/<agent>.agent.json`）或 `orch.json` 的 `resume_reported_session` 和 `herdr agent get <名>` 的 `agent_session` 一样，才算报过当前会话。
- 编排者起来以后改了 config：Claude 的续命令仍按原有规则使用新的默认，Codex 已由顶层 `orch-start` 快照的 model / effort 不随静态 config 变化，重启、resume 和子编排者继续使用任务记录中的值。
- 你在 pane 里自己退出又手动续了同一个会话：herdr 清掉了报过的续命令，drover 看不出来（会话 ID 没变）。用 `drover agent-start --resume` 续，或者等它下一次换会话。
- claude 起好或 `/clear` 之后还没对过话就重启：`--resume` 一个空会话会报 "No conversation found" 退出（herdr 自己的裸续也一样），`watch` 报 `gone`，按 `gone` 重起。
- codex 起好以后、发出第一句话之前就重启：herdr 那时还没有它的会话 ID，pane 只回到 shell；用 `drover agent-start --resume`（加上原来的参数）续。
- 拉回来的 claude 停在 "Adding a new directory" 信任框上：它问的是 `--add-dir` 加进来的任务状态目录（worker 是 `~/.drover/<slug>`，编排者是 `~/.drover`），这个框的信任只管一个进程，续同一个会话也要重新批。herdr 这时报什么看 Claude Code 的版本：2.1.327 的框 herdr 报 `blocked`，2.1.337 的框 herdr 0.9.5 认不出、报 `idle`（`watch` 跟着报 idle / done，不报卡住）。后台维护（`upkeep`）按屏幕认、不看 herdr 报的状态，会自动批：只认 drover 起的 claude、只认这个框、只认 drover 给它加的目录，光标移到 "Yes, add it" 再回车，`~/.drover/upkeep.log` 里有一行"upkeep：批了 <名>…"。多久放行：
  - 重启后最早触发后台维护的是主会话的 SessionStart hook：主会话被 herdr 拉回、会话一开始，hook 跑 `main-register --hook`，它在后台起一次 `upkeep`。前提是主会话是装了 drover hook 的 Claude Code（install.py 装的）、开在主工作台、在 Herdr 里，而且离上一次后台维护满 60 秒（重启前那次一般早就过了）。Codex 主会话没有这个 hook，要等它下一条消息跑看板 / main-register。主会话这条路是读代码确认的，没在真实重启里测过（测试会话里没有主会话）。
  - 那一次只批到当时已经停在框上的。herdr 按 workspace / tab 的顺序每隔 100 毫秒拉起一个 agent（herdr 配置 `session.startup_per_agent_delay_ms`，默认 100），实测一个 claude worker 拉回后约 4.6 秒停到框上，后台维护起来后约 2 秒批完、回到 idle。比主会话晚停到框上的，要等下一次后台维护：满 60 秒以后，而且得有 `watch`、看板或 `main-register` 在跑（重启后通常是你给主会话发下一条消息、它重新挂上 `watch --main` 或跑看板的时候）。
  - 等不及就手动跑一次 `~/.drover/bin/drover upkeep`。自己批也行：读屏确认是这个框，按 ↓ 移到 "Yes, add it" 再回车。不要直接回车（光标默认在否定项上：2.1.337 是 "No, start without it"，claude 不带这个目录起来，之后写不了任务状态目录里的报告；2.1.327 是 "No, exit"，直接退出），也不要按 Esc（退出）。退出了、或者没带目录起来的，用 `agent-start --resume` 加原来的参数续。
- 主会话：`drover start` 起的、或手动起后登记了的 Codex 主会话，也按起主会话的参数（`-s danger-full-access --no-daemon …`）报，记在 `~/.drover/main-resume.json`；Claude Code 主会话按 herdr 自己拼的续（参数本来就是空的）。

## codex 编排者 / 主会话连不上 Herdr

报 `Operation not permitted`：跑在 `workspace-write` 沙箱里了，见[Codex 注意事项](usage.md#codex-注意事项)。Codex 编排者（主会话是 Codex 时默认就是，或者写了 `--orch codex`）由 `orch-start` 起，会自动带 `danger-full-access`；主会话用 `drover start` 开的也自动带，自己手动启动的要用 `codex --no-daemon -s danger-full-access`（不带 `--no-daemon` 的见[上面](#在-herdr-里drover-却说不在-herdr-中或认错窗口codex)；install 加了 `codex` 函数那一段的，Herdr 窗口里手敲时 `--no-daemon` 会自动补上，`-s danger-full-access` 还是要自己带）。`python3 ~/.drover/pkg/install.py --check` 也会提示 `sandbox_mode`。

## 启动卡在信任 / MCP 弹窗

- worker 在新 worktree 里启动时的信任弹窗、Claude Code 对 `--add-dir` 加进来的目录（任务状态目录）弹的 "Adding a new directory" 信任框，`agent-start` 和 `orch-start` 会自动处理：把光标移到 "Yes" 那项再确认，连着弹的（每个 `--add-dir` 一个）逐个批。不能直接回车，光标默认在否定项上：Claude Code 2.1.337 是 "No, start without it"（agent 不带这个目录起来），2.1.327 是 "No, exit"（agent 退出）。有没有弹窗 drover 按屏幕认，不看 herdr 报的状态：2.1.337 的这个框 herdr 0.9.5 认不出，agent 停在框上时它报 `idle`（只按 `blocked` 认的旧版 drover 会把它当成起好了，发给它的话留在输入框里没提交）。返回里的 `startup_dialogs_handled` 记着批了哪些。codex 的升级提示不会弹：drover 起 codex 都带 `-c check_for_update_on_startup=false`；要是还弹了（新版 codex 不认这个键），agent 停在 `blocked`，按 Esc 跳过，升级你自己决定。
- 其他弹窗（比如 MCP server 的批准）会让 agent 停在 `blocked`：worker 的由编排者看屏幕后处理，编排者的由主会话处理，破坏性的才问你。
- 编排者的工作目录就是主工作台：用 `drover start` 开主会话时，主工作台的信任框它替你批了；**MCP 之类的其他弹窗它不认，接进主会话之后自己点掉一次**，之后起编排者就不会卡在这里。
- 没用 `drover start`、自己手动在主工作台启动 claude / codex 时，"是否信任这个文件夹"别直接回车：先看选中的是哪一项，不是 Yes 就按 `↓` 移过去再回车。直接回车可能选的是 No；claude 选了 No 会直接退出，看起来像"一启动就没了"，重新启动再选一次就行。
- 实在卡住了：`herdr agent focus <名字>` 过去手动选。

## 起 agent 超时，pane 里是 `command not found: laude`

`agent-start` / `orch-start` 等了两分钟报 "herdr agent start 失败"（herdr 的超时），返回里的 `pane_output` 是 pane 最后的输出，里面有 `zsh: command not found: laude`（或 `odex`）。

- 原因：这个 pane 的 shell 启动脚本停下来等你按键，herdr 打进去的启动命令被它吃掉了第一个字符，剩下的 `laude …` 当成命令执行、找不到。最常见的是 oh-my-zsh 的更新提示 `[oh-my-zsh] Would you like to update? [Y/n]`（默认每隔一段时间问一次，赶上了就中招），别的会在启动时提问的脚本（比如某些版本管理器、公司的登录脚本）也一样。
- 确认：看 `pane_output` 开头有没有一句提问；或者自己新开一个终端，看 shell 起来时是不是先停在一句提问上。
- 修：让启动脚本不再提问。oh-my-zsh 在 `~/.zshrc` 里 `source $ZSH/oh-my-zsh.sh` **之前**加一行（三选一）：

  ```zsh
  zstyle ':omz:update' mode reminder   # 只提醒有更新，不停下来问（推荐）
  zstyle ':omz:update' mode auto       # 不问，自动更新
  zstyle ':omz:update' mode disabled   # 不检查更新
  ```

  改完在同一个 pane 里重新 `agent-start`（那条没执行成的命令不用管）。
- drover 不替你回答这类提问，也不认它：它只把 pane 的输出带进报错，让你一眼看出原因。

## 权限弹窗太多

```bash
python3 ~/.drover/pkg/install.py --check    # 看权限规则装上没有
```

- 规则在 `~/.claude/settings.json` 和 `<workspace>/.claude/settings.local.json`，缺了重跑 `python3 ~/.drover/pkg/install.py`。全局只放行 `drover heavy`，整个 drover CLI 只在主工作台放行，都是 `~/.drover/bin/drover` 和完整路径两种写法各一条（写完整路径的命令还弹框，就是装的版本还没有后一条，重跑 install 补上）：worker 跑 `drover push`、`accept`、`cleanup` 之类会弹框，这是故意的（worker 只该用 heavy），别批"don't ask again"。
- Claude Code 的编排者和 worker 跑在 `acceptEdits` 下：写文件自动放行，bash 命令要命中白名单前缀才不弹。有一类弹窗没有"don't ask again"选项（`$(...)` 命令替换、heredoc、`cd X && git …`、`cp -p` 这类带参数的 `cp`、搜索正则里的反引号和 `$` 会触发），只能靠不写出这种命令来避免；流程和任务书里已经要求 agent 一条命令只做一件事、脚本先写成文件再执行。其中 `cd X && git …`（git 在前、cd 在后的也算）由 install 装的 cd+git 拦截 hook 兜底（子代理也管得到）：agent 会收到"改成 `git -C X …`"的拒绝理由，自己改写重试，不用你批。`--check` 里"Claude Code 的 cd+git 拦截 hook"一项是 `✗` 时重跑 install。
- 遇到新的弹窗类型，选"don't ask again"时优先选带 `*` 的宽前缀那项（前缀是 drover、git 写操作这类会改状态的程序时只批单次）；编排者也会在汇报里提出来，补进规则。

## `--check` 报某项没装对

`--check` 的输出里，`✗` 是没装对（退出码 1），`!` 只是提示。每一项都带"要做"的说明，照着处理就行；一般重跑 `python3 ~/.drover/pkg/install.py` 就好（已经装对的项会跳过；copy 模式记得带 `--mode copy`）。常见原因：

- 从 git clone 装的，clone 挪了位置或删了（link 模式软链断了）：在新位置重跑 install，或者改用 `--mode copy`；
- 某个位置被别的工具换成了别的文件：重跑 install 会先备份成 `.bak-drover-*` 再换回来；
- 只装了一个宿主，现在要用另一个：`python3 ~/.drover/pkg/install.py --host both`；
- 必需依赖缺失（herdr、git、python3，claude / codex 一个都没有）：照那一行的"装法"装上；缺你选的宿主命令行可以重跑 install 时加 `--install-deps`；缺 herdr，发布包装的重跑 install 会把自带的那份取回来（见[自带的 herdr 坏了，或者不见了](#自带的-herdr-坏了或者不见了)），从 git clone 装的见上面"没装 herdr"；
- `!` 路由区块过期：`flow/routing.md` 更新过、install 没重跑（比如从 git clone 装的只 `git pull` 了），跑一次 `~/.drover/bin/drover update`（或重跑 install）刷新区块；
- `!` codex 的 `sandbox_mode`：见[Codex 注意事项](usage.md#codex-注意事项)。
- `!` Codex 规则读取上限：主工作台 `AGENTS.md` 比 Codex 的读取上限大，Codex 主会话读不全 drover 的规则。照提示在 `~/.codex/config.toml` 顶层加 `project_doc_max_bytes` 那一行，见[Codex 注意事项](usage.md#codex-注意事项)。

安装时报"没检测到 Claude Code 或 Codex"（退出码 2）：PATH 里没有 `claude` / `codex`，也没有 `~/.claude`、`~/.codex`。按提示里的官方命令装一个，或者用 `--host` 指定（见上面"没装 claude / codex"）。

第一次安装报要用 `--workspace` 指定主工作台（退出码 2）：是在非交互环境里跑的（agent 的 shell、管道、CI、`--json`），带上 `--workspace <目录>` 重跑（选哪个目录见[主工作台和仓库目录](install.md#主工作台和仓库目录--workspace----repo-dir)）。

起编排者时 `orch-start` 报 `/drover` 命令或 `$drover` 技能没装（`~/.claude/commands/drover.md`、`~/.codex/skills/drover/SKILL.md` 不存在）：编排者要用的那个宿主没装上，`python3 ~/.drover/pkg/install.py --host claude`（或 `codex`、`both`）重跑。

报主工作台不能是家目录（退出码 2）：`--workspace` 给了家目录或它的上级（含 `/`），或者已有 `config.json` 里的 workspace 就是家目录（这时 `--check` 给 `!` 提示）。原因见[主工作台和仓库目录](install.md#主工作台和仓库目录--workspace----repo-dir)。换成放代码仓库的那个上级目录，`python3 ~/.drover/pkg/install.py --workspace <目录>` 重跑；原来家目录 `AGENTS.md` 里那段 drover 区块不会自动删，手动删掉两个标记之间的内容。

## 找不到仓库

报"找不到仓库 xxx：既不是仓库路径，也不在 … 下"：仓库名是按 `config.json` 的 `repo_dirs` 顺序找的。把仓库所在目录加进 `repo_dirs`（见[配置](configuration.md)，改完立即生效），或者 `@` 后面直接写路径，比如 `@~/oss/some-repo`。

仓库不在 `workspace` 下面时，Herdr 建 worktree 要求信任仓库，脚本不会自动替你信任，编排者会先问你。

## 装完 `AGENTS.md` 里规则重复了

原来的 `AGENTS.md` 有内容、没有 drover 标记时，install 把区块追加到末尾，并提示"已有内容可能和路由规则重复，请检查"。它不去猜哪段是通用规则。处理：

- 把区块外和路由规则重复的通用内容删掉，只留你个人的部分；
- 想让区块放在别的位置，就把那对标记连同中间的内容挪过去。以后重跑 install 只整段替换标记之间的内容，不再追加。

还没装的话，按[install 会改哪些地方](install.md#install-会改哪些地方)的建议，先放一对空标记再装。

## 更新被挡住

现象：看板上有一行"drover 自动更新暂停：<原因>"；或者手动跑 `~/.drover/bin/drover update` 退出码 1，说什么都没换。这时装着的那一版照常能用，drover 没改任何东西。原因那句话里直接写着办法，这里按情况列一遍：

- **连不上发布页、下载失败、校验不对**：下新版本用的是和安装命令同一个脚本，报的话、怎么办都一样，见[安装命令下载失败，或者校验不对](#安装命令下载失败或者校验不对)。下一次检查会再试。
- **发布页上还没有可装的版本**：等作者发版，到时再跑 `drover update`。
- **机器是以前用 git clone 装的，换不成发布包**（clone 里有已跟踪文件的本地改动，或者装着的提交不是发布过的版本）：两个办法选一个。想留着 git clone，在 `~/.drover/config.json` 里写 `"update_channel": "main"`；想换成发布包，先把改动 stash 起来（或者把 clone 切到发布的版本），再跑 `drover update`。要敲的命令那句话里都写了，细节见[已经用 git clone 装的机器](auto-update.md#已经用-git-clone-装的机器换成发布包)。
- **同上，但 clone 已经不在了**（copy 模式装完把 clone 删了）：上面两个办法都要动 clone，用不上。重跑一遍[安装命令](install.md#最短路径)（带上你的宿主，那句话里写着整条命令），它会把安装换成最新的发布包，之后照常自动更新。
- **`config.json` 里写了 `"update_channel": "main"`，可机器是用发布包装的**：`main` 通道跟的是 git clone 的上游，这台机器没有 clone。要跟发布的版本，去掉这一行（或改成 `"release"`）；要跟分支最新，照[从 git clone 安装](development.md#从-git-clone-安装开发-drover-的人)装一遍，再跑 `drover update`。
- **`main` 通道**（开发 drover 的人）：clone 有本地改动又落后、和上游分叉、merge / rebase 做到一半、没有上游、连不上远端时不动 clone，见[main 通道](auto-update.md#main-通道跟-git开发-drover-的人)。
- **`update_channel` 写了不认识的值**：报错，什么都不改。改成 `"release"` 或 `"main"`，或者去掉这一行。

想先看会怎样、不真的装：`~/.drover/bin/drover update --dry-run`。

## 想回滚

```bash
python3 ~/.drover/pkg/install.py --uninstall --dry-run    # 先看会撤掉什么
python3 ~/.drover/pkg/install.py --uninstall
```

从 git clone 用 copy 模式装的，这两条要在 clone 里跑（`python3 install.py --uninstall`）：从副本里跑时副本自己不删。

撤什么、留什么见[检查、更新、卸载](install.md#检查更新卸载)：只撤 install 加的东西，`config.json`、任务记录 `~/.drover/<slug>/`、worktree、herdr hook、发布包自带的 herdr（`~/.drover/tools/herdr/`）都保留。安装时备份的 `*.bak-drover-<时间>` 不会自动还原，卸载时会列出来；也可以自己找：

```bash
find ~/.claude ~/.codex ~/.drover <主工作台> -maxdepth 3 -name "*.bak-drover-*"
```

`<主工作台>` 换成你的主工作台目录。要恢复哪个，就把它挪回原名。Codex 技能目录的备份在 `~/.drover/backups/codex-skills/` 里，恢复时挪回 `~/.codex/skills/` 并去掉 `.bak-drover-<时间>` 后缀。

## 飞书收不到消息

1. `~/.drover/bin/drover oncall status`，按 `hints` 处理：插件在 herdr 里被禁用（`herdr plugin enable com.codreamer.herdr.oncall`）、插件自己的开关关着（`drover oncall on`）、飞书还没配对（`drover oncall pair`）、`drover.env` 不在或过期（重跑 `python3 ~/.drover/pkg/install.py`）、飞书 oncall 归属另一个 herdr（见下一条）。
2. `hints` 说飞书 oncall 归属另一个 herdr（`plugin_status.owner.current_session` 是 `false`、`owner.socket_path` 不空）：飞书 oncall 同一时间只属于一个 herdr，开过第二个 herdr 会话时它可能留在那边（`owner.running` 是 `false` 说明那个 herdr 已经没在运行了）。这时这个 herdr 里的主会话收不到飞书消息和按钮，`poller.alive` 是 `true` 也一样：收信进程活着，但连的不是这个 herdr。在要用的这个 herdr 里跑 `herdr plugin action invoke poll --plugin com.codreamer.herdr.oncall` 切过来。
3. `plugin_status.poller.alive` 是 `false`：插件收发飞书的常驻进程没起来。herdr 重启后会自动拉起；也可以手动重启它：`herdr plugin action invoke poll --plugin com.codreamer.herdr.oncall`。
4. 能收到推送、但飞书里回复没反应：`plugin_status.channels.feishu.replies_supported` 是 `false`，Node 低于 22，升级 Node（`brew install node`），再重启 herdr。
5. 只收到主会话的、编排者 / worker 的确认框没推：这是设计（[飞书 oncall](oncall.md) 的通知规则），它们卡满 5 / 10 分钟没人批才推。
6. 插件真实做了什么，看它的日志：`herdr plugin log list --plugin com.codreamer.herdr.oncall --limit 20`。

## 飞书配对失败

- **没弹二维码**（没装 Xcode 命令行工具、面板没编译，或者不是 macOS）：用 `drover oncall pair` 输出里的 `link`，在手机飞书里打开它，效果和扫码一样（终端里装时问的那一句也会打印这个链接）。想要桌面面板，`xcode-select --install` 后重跑 install。
- `link` 是空的、`plugin_message` 里有报错：按报错处理；更多看 `herdr plugin log list --plugin com.codreamer.herdr.oncall --limit 5`。
- 扫完不知道成没成：`drover oncall status` 看 `plugin_status.channels.feishu.paired`；或者一开始就用 `drover oncall pair --wait`，配上了它会自动发一条测试消息。链接有效期十来分钟，过期了重跑 `pair`。
- 已经配对过的机器再跑一次只会回"已配对"，不会新建机器人；要换账号先 `drover oncall unpair` 再 `pair`。

## 飞书租户不让建个人机器人

扫码配对要在你的飞书里建一个只属于你的应用（机器人）。有的企业租户关掉了个人建应用的权限，这时扫码后会提示没有权限：找飞书管理员开通，或者用个人飞书账号配对；实在不行就只用桌面面板（macOS，不配飞书也照常提醒），或者 `python3 ~/.drover/pkg/install.py --no-oncall` 不接飞书（已经装上的插件不卸）。

## 主会话没登记上

飞书里不引用发的消息回"没找到主会话"，或者 `drover oncall status` 里 `drover.main_agent.registered` 是 `false`：

- 先看 `drover oncall status` 的 `hints`：说飞书 oncall 归属另一个 herdr 的，插件是在那个 herdr 里找主会话，这边登记得再对也找不到，照[飞书收不到消息](#飞书收不到消息)第 2 条切过来。
- 在主会话里跑一次 `~/.drover/bin/drover main-register`，它会说为什么没登记：`conflict`（另一个 pane 已经登记成 `drover`，比如开了第二个主会话：关掉那个再跑）、`named`（这个会话已经有别的名字）、`orch_workspace`（在编排者的 `orch` workspace 里开的会话，不算主会话）、`not_in_herdr`（不是在命令行版 Herdr 的 pane 里开的：用 `~/.drover/bin/drover start` 开主会话；开在桌面版 Herdr 的终端里时，报错会直接写明这是桌面版 Herdr 的终端：在这个终端里运行 `~/.drover/bin/drover start`，它会打开命令行版 Herdr、在主工作台起好主会话）。
- Claude Code：SessionStart hook 在不在，`python3 ~/.drover/pkg/install.py --check` 里"主会话登记 hook"一项；主会话要在主工作台目录本身开（子目录不算）。
- Codex：没有 hook，主会话在你发第一条消息时按路由规则登记；刚开的 Codex 会话还没说过话时，飞书消息找不到它。
- `/clear` 或退出重开后，herdr 会清掉名字，hook 会在一两秒内重新登记；这期间发的飞书消息会回"没找到主会话"，再发一次就好。

## 验收工具没装上，或者验收里报"测不了"

- install 的汇总里写"只记警告"、`--check` 里"验收工具 crapper / dryer"或"验收工具用的 Python 3.11+"是 `!`：提示里写了哪一步失败（git clone、uv、`pip install -e`、`pip check`、装完分析样例代码）和原因（留报错的最后十来行，说怎么办的那一行在里面），多半是访问不了 GitHub 或 PyPI。网络好了以后重跑 install，或者 `~/.drover/bin/drover update`，会按钉的版本补装（依赖按锁的版本）。
- `--check` 里验收工具的现状是"依赖版本不对"：以前的 drover 装工具时不锁依赖版本，拉到了不兼容的新版（tree-sitter-language-pack 2.x，验收时报 `ImportError: cannot import name 'download'`、"测不了"）。不用手动修：`~/.drover/bin/drover update` 或重跑 install 会按锁的版本重装。
- 机器上的 Python 版本够、但建不了 venv（Debian / Ubuntu 的 `python3` 没装 `python3-venv` 包时就是这样，`python3 -m venv` 报 `ensurepip is not available`）：install 挑 Python 时会先试它能不能建 venv，不能就跳过它，用 uv 装一份 Python 进 `~/.drover/tools/python`，计划里"验收工具用的 Python 3.11+"那一项的"现状"写明跳过了哪个、为什么。不用你动手；想用系统的那个，自己装上 `python3-venv` 再重跑 install。
- 没有能用的 Python 3.11+、也装不上 uv：自己装一个能建 venv 的 3.11+（`brew install python@3.12`，或 python.org 的安装包；Debian / Ubuntu 上已经有 3.11+ 的话装上 `python3-venv` 包）再重跑 install。
- 验收结果里 `complexity` / `duplicates` 写"测不了：…"（汇报"验证"里"复杂度、重复"那一行也会写）：不算验收不通过。"没装"按上一条处理；带 `DownloadError` 的，是第一次分析这种语言时语法包从 GitHub 下不来，下次验收会再试。install 装完自检时语法包下不来也是这样：提示里写"语法包没从 GitHub 下下来"，工具留着，不用重装。
- 不想要这两步：`~/.drover/config.json` 写 `"quality_tools": false`（见[验收工具](quality-tools.md)）。

## 其他

- **编排者停了，rollup 却还是"进行中"**：主会话会看一眼它的屏幕，判断是在等后台任务还是卡住了；你也可以 `herdr agent focus <编排者名>` 自己看。
- **worker 好像卡住了**：`watch` 会报 `working-no-output(Nm)`（屏幕几分钟没动）或 `working-no-diff(Nm)`（worktree 很久没改动），编排者会去看、必要时打断并催报告。你不用盯。
- **worker 的 pane 里只剩 shell、`watch` 显示 `released`**：它做完后闲置 10 分钟，进程被自动释放了（腾内存），不是崩了。再给它派活时会按会话 ID 自动续上。不想自动释放：config 的 `worker_idle_release_minutes` 写 `0`。自动释放只放 claude worker；codex worker 不自动放（放了以后续上常常报 "Cannot confirm --add-dir in the current workspace before resuming."），要腾内存就手动 `drover release --name <名>`。**做完的 worker 一直不退、内存越占越多**：`~/.drover/bin/drover release --idle --dry-run` 看每个 worker 为什么没放，最常见的是 herdr 拿不到会话 ID（`herdr integration status` 里 claude / codex 不是 current）。细节见 [release](reference.md#release)。
- **卡在确认上**：`watch` 报 `blocked`，编排者看屏幕后批，破坏性的才问你。worker 连着弹两个确认时会报两次：同一状态下 herdr 的状态序号变了（中间那下 working 没被轮询到），或者弹框内容换了，`watch` 都会重报，不会再出现"批完第一个、第二个没人管"的空等。Claude Code 的 WebFetch 域名授权弹框（"Do you want to allow Claude to fetch this content?"）herdr 有时报成 done，`watch` 看到屏幕底部是确认弹框就改报 `blocked`。编排者 / worker 派的后台子 agent（Explore 等）弹确认时，主 agent 停在 "Waiting for N background agent(s) to finish"，herdr 按这一行报 working；`watch` 在 working 时也每 10 秒看一次屏幕，底部是确认框就报 `blocked`，子 agent 连着弹的每一个都会报（一直有弹框、herdr 的状态在 blocked 和 working 之间变了，也当作换了弹框重报一次）。唯一认不出的是两个弹框一字不差、中间那下又没轮询到，所以批完都会再看一眼屏幕。
- **`watch` 报 `blocked`，读屏却没有确认框，底部只有一行 "Waiting for your answer"**：确认框还在，只是滚出了屏幕（Claude Code 2.1.337）。确认框弹着的时候画面被往上翻了（在 pane 里滚了滚轮、按了 PageUp），屏幕上就只剩正文，最后一行内容的末尾盖着一句 `Waiting for your answer (click) ↓`（翻得远时是 `Waiting for your answer · fn+↓ to scroll`），没有输入框和状态栏。herdr 0.9.5 这时报 `idle`，旧版 drover 的 `watch` 跟着报 done，等确认的 worker 10 分钟后被当成闲置释放过；现在 `watch`、`orch-status`、看板都按这行提示报 `blocked`，释放前的检查也不放它。把确认框翻回来再批：给那个 pane 发 PageDown 的原始序列，`herdr pane send-text <pane_id> $'\x1b[6~'`，一次翻半屏，多发几次，到 `herdr agent read <名> --source visible` 读到 "Do you want to …?" 和选项为止（实测发到底以后再多发几次，光标还在第一项上）；herdr 的 `send-keys` 不认 `pagedown` / `end` 这类键名（报 `invalid_key`），发 `down` / `up` 画面不动；`pane send-text` 发的是字面文本，不认 `\x1b` 这类转义写法，所以上面那条命令靠 shell 的 `$'…'` 给出 ESC 字符。翻不回来时，要批的是什么可以从它的会话记录里看：最后一条没有结果的 tool_use 就是在等确认的那次调用。编排者碰到时怎么做（含命令行里不带 `$'…'` 的发法）写在 flow/dispatch.md 第 7 节末尾。
- **被接口错误打断**：`watch` 报 `api-error`，屏幕上最后一个输出块是行首的 `API Error: 503 …`（Claude Code；2.1.337 起这一行以顶格的 `∷` 开头，如 `∷ API Error: …`、`∷ Please run /login · API Error: 403 …`）或 `■ stream error …`（codex）；正文里提到这几个字、或者更早报过错但之后又有正常输出，都不算。这一轮被接口错误打断了，agent 自己不会再动。主会话会等一两分钟再让编排者接着做，编排者也会续上它的 worker。连续 3 次还报错，多半是 API 服务端（或你用的代理）的问题，会告诉你。
- **编排者写完 rollup**：`watch` 对编排者另外单独报一行 `rollup:<状态>`（状态变了就报；"等你决定 / 完成 / 受阻 / 需要换编排者"时内容变了也报，"进行中"只改进度不报）。改没改按内容判断：每行去掉首尾空白、删掉空行后比较，原样重写、只改空白空行不报；不看编排者手写的"更新："行（手写的时间不准，状态没变时还会漏报；这一行现在可以不写）。主会话用的 `watch --main` 再多一层：只报主会话还没用 `drover rollup` 读过的那一版，报过一次就记在磁盘上，重挂、`/clear` 都不重报。编排者写完"等你决定"后会继续挂着 watch 盯 worker（状态是 `waiting-background(N)`），主会话靠这行事件去读 rollup 转给你。
- **想知道某次为什么这么做**：读 `~/.drover/<slug>/dispatch.md`（状态文件），编排者每一步的决定和理由都记在里面。
