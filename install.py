#!/usr/bin/env python3
"""drover 安装脚本：把 drover 装进 Claude Code 和 / 或 Codex。只用 python3 标准库。

python3 install.py [--host claude|codex|both] [--mode link|copy|release] [--workspace DIR] [--repo-dir DIR]...
                   [--profile NAME|DIR] [--oncall|--no-oncall] [--install-deps] [--dry-run] [--check] [--uninstall] [--json]
（一键安装用入口脚本 install.sh，两种形态：发布包是一条 curl 命令下它来跑，它下最新的发布包再跑包里的本脚本；git clone 是在
包根目录跑 ./install.sh。两种都先检查 git、python3，再把参数原样交给本脚本。）

安装、--dry-run、--check 共用同一套"计划项"：每一项检查现状，算出要做什么（新建 / 替换 / 合并 / 跳过）、
会不会先备份；install 照做，--dry-run 只打印，--check 把"还要做事的项"报成没装对。--uninstall 另有一套计划项。
"""

from __future__ import annotations

import argparse
import contextlib
import datetime
import hashlib
import json
import os
import platform
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

PKG_ROOT = Path(__file__).resolve().parent
HOME = Path.home()
# drover 的状态目录：config.json、安装记录、任务目录、备份、基线缓存、heavy 锁都在这里（和 bin/drover 的默认值一致）。
STATE_HOME = HOME / ".drover"
# 安装布局（和 docs/install.md、分享材料一致）：包放在固定位置，其他入口都经它指过去，link / copy / release 三种模式下路径都不变。
INSTALL_ROOT = STATE_HOME / "pkg"
BIN_LINK = STATE_HOME / "bin" / "drover"
BIN_DIR = BIN_LINK.parent
BIN_TARGET = INSTALL_ROOT / "bin" / "drover"
CONFIG_FILE = STATE_HOME / "config.json"
# 安装记录：装了哪些宿主、哪种模式、新建了哪些文件、往 settings 里加了哪些规则（--uninstall 只撤这些）、做过哪些备份。
STATE_FILE = STATE_HOME / "drover-install.json"
# Codex 会递归扫描 skills 目录下的 SKILL.md：备份放在原地会多出一个同名 drover 技能，所以挪到这里。
BACKUP_DIR = STATE_HOME / "backups"
# copy 模式写在副本根目录的标记：有它说明是 drover 自己复制的，重装时直接替换、不备份。
COPY_MARKER = ".drover-copy"
# 发布包根目录的清单（打包时生成，不进仓库；bin/drover 的 RELEASE_FILE）。包根有它就是发布包：固定用 release 模式，包里没有 .git，
# 装着的提交取它的 commit。发布包由入口脚本 install.sh 解到 RELEASES_DIR/<版本>/，下到一半的文件放在 DOWNLOADS_DIR：这两个目录
# 只有 drover 往里写，--uninstall 整个删。
RELEASE_FILE = "RELEASE.json"
RELEASES_DIR = STATE_HOME / "releases"
DOWNLOADS_DIR = STATE_HOME / "downloads"
RELEASE_DIRS = (RELEASES_DIR, DOWNLOADS_DIR)  # --uninstall 整个删的就是这两个
CLAUDE_HOME = HOME / ".claude"
CODEX_HOME = Path(os.environ.get("CODEX_HOME") or HOME / ".codex")  # 和 bin/drover 一致：CODEX_HOME 优先

CLAUDE_COMMAND = CLAUDE_HOME / "commands" / "drover.md"
CLAUDE_HERDR_SKILL = CLAUDE_HOME / "skills" / "herdr" / "SKILL.md"
CLAUDE_SETTINGS = CLAUDE_HOME / "settings.json"
CODEX_SKILLS = CODEX_HOME / "skills"
CODEX_DROVER_SKILL = CODEX_SKILLS / "drover"
CODEX_HERDR_SKILL = CODEX_SKILLS / "herdr"
CODEX_CONFIG = CODEX_HOME / "config.toml"
# Codex 读项目说明（主工作台的 AGENTS.md，drover 的路由规则在里面）的总字节上限：config.toml 顶层的 project_doc_max_bytes，
# 没设是 32 KiB（openai/codex 的 codex-rs/config/src/config_toml.rs：DEFAULT_PROJECT_DOC_MAX_BYTES）。超出的部分直接截掉、
# 只在启动时出一行英文警告；设成 0 时一个字节都不读、也不出警告（codex-rs/core/src/agents_md.rs）。
CODEX_DOC_LIMIT_KEY = "project_doc_max_bytes"
CODEX_DOC_LIMIT_DEFAULT = 32 * 1024
CODEX_DOC_LIMIT_SUGGEST = 131072  # 建议值的起点：codex-cli 0.177.4 上实测，调到它之后 4 万字节的 AGENTS.md 整份读到、没有截断警告

# 主工作台没有默认值、也不给建议值：每个人的代码目录各不相同，猜错了会凭空建一个目录、往里写 AGENTS.md。
# 首次安装（config.json 里还没有 workspace）不传 --workspace 时，交互终端里问这一句，非交互时按缺参数退出（退出码 2）。
# 主工作台也不能是家目录（或它的上级目录），见 home_problem。
WORKSPACE_QUESTION = "主工作台目录（你平时放各个仓库、开主会话的目录，不能是家目录）"
# --profile 写这些值时表示去掉 config 的 profile 键（只用包默认规则）。
PROFILE_NONE = {"none", "null", ""}
PROFILE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
ROUTING_TEMPLATE = PKG_ROOT / "flow" / "routing.md"
BLOCK_BEGIN = "<!-- drover:routing:begin -->"
BLOCK_END = "<!-- drover:routing:end -->"
BLOCK_NOTE = ("<!-- 这一段由 drover 的 install.py 从 flow/routing.md 渲染，重装时整段替换；"
              "不要在区块里改，个人规则写在区块外。 -->")
BLOCK_BEGIN_RE = re.compile(r"^[ \t]*" + re.escape(BLOCK_BEGIN) + r"[ \t]*$", re.M)
BLOCK_END_RE = re.compile(r"^[ \t]*" + re.escape(BLOCK_END) + r"[ \t]*$", re.M)
TEMPLATE_COMMENT_RE = re.compile(r"\A\s*<!--.*?-->\s*", re.S)
PLACEHOLDER_RE = re.compile(r"\{\{\s*([a-z_]+)\s*\}\}")

# 权限规则：只追加缺的，不重排已有的；不删，CLAUDE_GLOBAL_RETIRED 里 drover 以前加的除外。
# 全局 settings 对本机所有 Claude Code 会话生效，包括 worker：drover CLI 只放行 heavy（worker 只用它，任务书里写成字面的
# ~/.drover/bin/drover heavy -- …；它只执行构建 / 测试工具，见 bin/drover 的 heavy_allowed）。整个 drover CLI 只在主工作台
# 放行：主会话和编排者都在主工作台里起（bin/drover 的 ORCH_CWD），worker 在 worktree 里拿不到。以前全局放行整个 CLI，
# worker 跑 accept --verify "<任意命令>"、push、cleanup、prompt 都不弹框。
# drover CLI 的规则都写 ~ 和完整路径两条：规则按命令原文的开头匹配，agent 两种写法都会用，只有 ~ 那条时写完整路径的就弹框。
CLAUDE_GLOBAL_RULES = [
    "Bash(~/.drover/bin/drover heavy:*)",
    f"Bash({BIN_LINK} heavy:*)",
    "Read(~/.drover/**)",
    "Edit(~/.drover/**)",
    "Read(~/.herdr/worktrees/**)",
    "Edit(~/.herdr/worktrees/**)",
    "Bash(herdr agent:*)",
    "Bash(herdr pane:*)",
    "Bash(herdr worktree:*)",
    "Bash(herdr workspace list:*)",
    "Bash(herdr tab list:*)",
    "Bash(herdr status:*)",
]
CLAUDE_WORKSPACE_RULES = [
    "Bash(~/.drover/bin/drover:*)",
    f"Bash({BIN_LINK}:*)",
    "Skill(drover)",
    "Skill(herdr)",
    "Bash(herdr workspace *)",
    "Bash(herdr tab *)",
]
# drover 以前加进全局、现在换掉的规则：重跑 install（自动更新也跑）时从全局 settings 删掉，在的时候 --check 报没装对。
CLAUDE_GLOBAL_RETIRED = ["Bash(~/.drover/bin/drover:*)"]
CLAUDE_MD_LINE = "@AGENTS.md"

# cd+git 拦截 hook：~/.claude/settings.json 的 hooks.PreToolUse 里加一项（matcher Bash）。同一条命令里有 cd 又有 git（不分先后）
# 会触发 Claude Code 内置的强制确认（没法加白名单、没有 "don't ask again"），子代理看不到 CLAUDE.md 里"用 git -C"的规则，
# 最爱这么写；hook 拒绝这种写法并提示改成 git -C <目录> …，agent 自己改写重试，不用人批。
# 命令指向装好的包（~/.drover/pkg，link / copy 下路径都不变），不是 clone 目录。
HOOK_SCRIPT_REL = Path("hooks") / "cd_git_guard.py"
HOOK_SCRIPT = INSTALL_ROOT / HOOK_SCRIPT_REL
HOOK_EVENT = "PreToolUse"
HOOK_MATCHER = "Bash"
HOOK_TIMEOUT = 5  # 秒

# 主会话登记 hook：hooks.SessionStart 里加一项（不设 matcher：新开、/clear、resume、compact 都跑），执行
# drover main-register --hook，把主会话在 herdr 里改名为 drover（herdr-oncall 插件按这个名字认主会话）。herdr 的名字
# 跟着 pane 里当前的 agent 走，/clear、退出重开都会清掉（实测），所以每次会话开始都登记；不是主会话（工作目录不是
# 主工作台、在编排者的 orch workspace 里）的直接跳过。它要先等 herdr 换上这次的 session（上限 8 秒），timeout 留余量。
# Codex 不装：codex 的 SessionStart 第一条消息时才跑，新 hook 还要用户手动信任，信任之前所有 codex 会话启动都卡在
# "Hooks need review"上（会弄坏 codex 派发）；Codex 主会话按路由规则在第一条消息时登记。
SESSION_HOOK_EVENT = "SessionStart"
SESSION_HOOK_ARGS = "main-register --hook"
SESSION_HOOK_TIMEOUT = 15  # 秒

# 主会话读新规则 hook：hooks.UserPromptSubmit 里加一项（不设 matcher），执行 drover rules --hook。
# 自动更新改了 AGENTS.md 里的 drover 区块之后，主会话不用 /clear：用户的下一条消息（飞书经 herdr agent prompt 打进来的也算）
# 提交时，hook 把规则的改动打到 stdout，Claude Code 把它和这条消息一起放进上下文（官方文档 hooks 的 UserPromptSubmit：
# "Plain stdout on exit 0 is also added to Claude's context"）。同一个 hook 还看主会话的追踪（watch --main）在不在跑（心跳
# main-watch-live.json 和写它的进程）：没在跑就在同一条通道里送一句提醒，让主会话先用后台 Bash 挂上 watch --main
# --until-event。不是主会话（session_id 不是 ~/.drover/main-session.json 记的）时什么都不输出；是主会话、规则没变、追踪也
# 挂着时同样不输出。本机每个会话的每条消息都跑它，常见路径不调 herdr、不跑 git。Codex 不装，理由同上。
PROMPT_HOOK_EVENT = "UserPromptSubmit"
PROMPT_HOOK_ARGS = "rules --hook"
PROMPT_HOOK_TIMEOUT = 10  # 秒

# 飞书 oncall：drover 内置的 herdr-oncall 插件（代码在独立仓库，交付上随 drover 一起装）。和插件的约定见 docs/oncall.md
# （离开电脑：飞书 oncall）：主会话在 herdr 里叫 drover；drover 的配置写在插件配置目录的 drover.env（插件只读、
# 优先级最低），用户自己的 .env（飞书配对的密钥在里面）drover 不读不写。bin/drover 里有同样的几个常量（自测断言两边一样）。
ONCALL_PLUGIN_ID = "com.codreamer.herdr.oncall"
ONCALL_REPO = "fulanto/herdr-oncall"
ONCALL_REF = "stable"
ONCALL_MIN_VERSION = "0.8.4"  # 保持 Codex 待决卡片跨 drover 唤醒，自动看板消息不关闭它
ONCALL_LEGACY_IDS = ["oncall", "oncall.telegram", "fulanto.oncall"]
ONCALL_ENV_NAME = "drover.env"
ONCALL_ENV_TEXT = """\
# 由 drover 的 install.py 写入：重装时整份覆盖，卸载时删除。
# 要改某一项，写到同目录的 .env 里（.env 优先），不要改这个文件。
MAIN_AGENT_NAME=drover
SUPERVISOR_PREFIX=orch-
SUPERVISOR_ESCALATE_SEC=300
SUPERVISOR_ESCALATE_SEC_CODEX=120
SUPERVISED_ESCALATE_SEC=600
BARE_MESSAGE_TARGET=main
MAIN_DONE_PING=relay
MAIN_RELAY_MARKER=【转达】
CHAT_IMAGE_DIR=~/.drover/oncall-images
"""
ONCALL_STATUS_SCRIPT = "src/actions/status.mjs"
ONCALL_INSTALL_TIMEOUT = 600  # 秒：装插件时要编译桌面面板、装依赖
ONCALL_NODE_MIN = 18      # 插件跑起来要的 Node
ONCALL_NODE_REPLIES = 22  # 收飞书回复要的 Node（全局 WebSocket）
# 给用户照着敲的"重跑安装程序"：~/.drover/pkg 三种安装方式下都指向装着的那份包。用发布包装的机器上没有 clone，当前目录里
# 也没有 install.py、install.sh，所以提示里不写 python3 install.py、./install.sh。
RERUN_CMD = "python3 ~/.drover/pkg/install.py"
# copy 方式装的人照 RERUN_CMD 重跑安装要多带 --mode copy：不带 --mode 时 install 按 link 装（cmd_install 里 pick_mode 的默认值，
# 不看安装记录），包目录那一项会失败。--check、--uninstall 沿用安装记录，不用带；只在发布包里走得到的提示也不用带（发布包
# 固定 release 模式），直接写 RERUN_CMD。


def rerun(args: str = "") -> str:
    """叫人重跑安装时给的写法，照着就能敲：RERUN_CMD 加上参数，括号里是 copy 方式装的要多带的那个参数。"""
    return f"{RERUN_CMD}{' ' + args if args else ''}（copy 方式装的再加 --mode copy）"


ONCALL_SKIP_HINT = "不要飞书通知可以加 --no-oncall（会记住，以后重跑不用再带）"
ONCALL_OFF = f"不接飞书 oncall（选装：要接时运行 {rerun('--oncall')}）"
NODE_INSTALL_HINT = ("装 Node 22+：brew install node，或 https://nodejs.org（一个 node 都没有时，运行 "
                     f"{rerun('--install-deps')}会用 nvm 装）")
# 在终端里装完、飞书还没配对时当场问一句要不要扫码配对：最多等多久、多久查一次插件 status（秒）。环境变量给自测缩短用。
PAIR_WAIT = float(os.environ.get("DROVER_PAIR_WAIT") or 300)
PAIR_POLL = float(os.environ.get("DROVER_PAIR_POLL") or 3)
PAIR_CMD = "~/.drover/bin/drover oncall pair"
# 开主会话的命令（和 bin/drover 的 START_CMD 是同一条：install.py 不 import bin/drover，各放一份）。从普通终端敲：开 Herdr、
# 在主工作台起主会话、接进界面；已经开着就直接接进去。子命令名只写在这里，提示、"下一步"、--help 都引用这两个常量。
# START_CMD 是完整路径，~/.drover/bin 还不在 PATH 上的终端里也能敲；START_SHORT 是它在 PATH 上之后直接敲的写法。
START_CMD = "~/.drover/bin/drover start"
START_SHORT = START_CMD.rsplit("/", 1)[1]

# copy 模式不复制的东西（也是比较"内容是否相同"时忽略的东西）。
COPY_IGNORE = {".git", "__pycache__", ".DS_Store", ".venv", "node_modules", ".pytest_cache",
               ".code-review-graph", ".idea", ".vscode", COPY_MARKER}
REQUIRED_TOOLS = ["herdr", "git", "python3"]
OPTIONAL_TOOLS = ["code-review-graph", "uv", "bun", "pnpm"]
HOSTS = ["claude", "codex"]
HERDR_TIMEOUT = 60

# 往 ~/.drover 以外装的依赖：herdr、选定宿主缺的那个命令行（claude / codex）、接飞书时没有的 Node（nvm）。都用官方安装脚本、
# 都装在家目录、都不用 sudo，共用一次同意（Ctx.deps_mode）：--install-deps 直接装；交互终端里一句 [Y/n] 问完这次要装的几样；
# 非交互又没带 --install-deps 只给命令（drover update 重跑 install 就是这样）。只写 ~/.drover/tools 的（uv、Python、验收工具）
# 算 drover 自己的安装，不在这次同意里。各脚本装到哪、改不改 shell 配置、要不要 sudo，按脚本原文核实过（2026-11）：
# - herdr（https://herdr.dev/install.sh）：装到 ${HERDR_INSTALL_DIR:-$HOME/.local/bin}（第 6、112–114 行）；不改 shell 配置，
#   目录不在 PATH 里时只打印一句提示（第 118–129 行）；全程没有 sudo。
# - Claude Code（https://claude.ai/install.sh）：下载到 ~/.claude/downloads（第 39 行），再由 claude install 放启动器
#   ~/.local/bin/claude（https://code.claude.com/docs/en/setup 的 Auto-updates 段）；在 sudo 下拒绝运行（第 14–36 行）；不改 PATH，
#   ~/.local/bin 不在 PATH 里时只在 "Setup notes" 里提示（https://code.claude.com/docs/en/troubleshoot-install："It prints the fix
#   with that note but doesn't change PATH itself"）。
# - Codex（https://chatgpt.com/codex/install.sh）：装到 ${CODEX_INSTALL_DIR:-$HOME/.local/bin}/codex（第 16 行），程序本体在
#   ${CODEX_HOME:-~/.codex}/packages/standalone（第 19–20 行）；没有 sudo；目录不在 PATH 里时往 shell 配置末尾追加一段带标记的
#   PATH（add_to_path 第 598–633 行，文件按 pick_profile 第 576–596 行选），没有关掉它的开关。CODEX_NON_INTERACTIVE=1：不在
#   /dev/tty 上问"Start Codex now?"（prompt_yes_no 第 1011–1042 行）。
# - Node（只有接飞书 oncall、本机一个 node 都没有时）：nvm 官方脚本（钉 v0.40.8）装到 ~/.nvm，PROFILE=/dev/null 不改 shell 配置
#   （nvm install.sh 第 466–468 行），再 nvm install 22。本机已有 node（哪怕版本低）不装：飞书插件的 bin/run-node.sh 先用缓存的
#   node 路径和 PATH 上的 node，都没有才去 ~/.nvm 找（run-node.sh 第 53–63 行），装了也用不上；node_candidates 的顺序和它一样。
# 测试和内网镜像可以用 *_INSTALLER 环境变量换掉安装命令（照样交给 sh -c 执行），平时不用设。
HERDR_INSTALL_CMD = "curl -fsSL https://herdr.dev/install.sh | sh"
HERDR_INSTALL_DOCS = "https://herdr.dev/tui/docs/install/"
HERDR_BREW_CMD = "brew install herdr"
HERDR_INSTALLER_ENV = "DROVER_HERDR_INSTALLER"
# herdr 装失败时固定给的一段话（原因由上面"结果"里的真实报错说）。时限和大小按官方脚本原文、实测的安装包写（2026-12）：
# 第 98 行 curl --max-time 120，安装包放在 GitHub Releases，28–30 MB。
HERDR_FAILED_HINT = ("herdr 没装上，常见原因是网络慢：官方安装脚本限 120 秒下完约 30 MB 的安装包，超时就失败（这次的原因看这一项"
                     "\"结果\"里的报错）。办法：用同样的参数重跑一次 install（只补没装上的，装好的会跳过）；或者先 "
                     f"{HERDR_BREW_CMD}（有 Homebrew 的话），再重跑")
# 桌面版 Herdr（Herdr app，底下是 herdr-core）和 drover 用的命令行版（官网叫 Herdr TUI，命令 herdr）是两个互不相通的程序，
# 装了它机器上也没有 herdr 命令。install 不适配它，只在认出它时说清楚（herdr_desktop）。/Applications 可以用这个环境变量
# 换成别的目录（os.pathsep 分隔），自测用。
HERDR_APP_DIRS_ENV = "DROVER_HERDR_APP_DIRS"
DEPS_NO_SUDO = "不用 sudo"
AGENT_INSTALL = {
    "claude": {"name": "Claude Code", "cmd": "curl -fsSL https://claude.ai/install.sh | bash",
               "alt": "brew install --cask claude-code", "docs": "https://code.claude.com/docs/en/setup",
               "installer_env": "DROVER_CLAUDE_INSTALLER", "env": {},
               "login": "第一次运行 claude 时按浏览器提示登录",
               "remove": "rm -f ~/.local/bin/claude && rm -rf ~/.local/share/claude（官方的卸载步骤，见 "
                         "https://code.claude.com/docs/en/setup#uninstall-claude-code）"},
    "codex": {"name": "Codex CLI", "cmd": "curl -fsSL https://chatgpt.com/codex/install.sh | sh",
              "alt": "npm install -g @openai/codex 或 brew install --cask codex", "docs": "https://github.com/openai/codex",
              "installer_env": "DROVER_CODEX_INSTALLER", "env": {"CODEX_NON_INTERACTIVE": "1"},
              "login": "先跑 codex login（浏览器登录），再启动",
              "remove": "rm -f {dir}/codex {dir}/codex-code-mode-host && rm -rf ~/.codex/packages/standalone；shell 配置里要是有"
                        " # >>> Codex installer >>> 到 # <<< Codex installer <<< 那一段（它的安装脚本加的 PATH），一并删掉"},
}
NVM_DIR = HOME / ".nvm"
NODE_INSTALL_VERSION = "22"
NVM_INSTALL_CMD = "curl -o- https://raw.githubusercontent.com/nvm-sh/nvm/v0.40.8/install.sh | PROFILE=/dev/null bash"
NVM_USE_CMD = f'. "$HOME/.nvm/nvm.sh" && nvm install {NODE_INSTALL_VERSION}'
NODE_INSTALLER_ENV = "DROVER_NODE_INSTALLER"
NODE_REMOVE = "rm -rf ~/.nvm（nvm 和它装的 Node 都在里面；drover 没改 shell 配置，不用再改别处）"
# 命令所在的目录不在 PATH 里时，在装依赖的那一次同意里往 shell 启动文件末尾加一段带标记的块（写哪个文件见 shell_rc），块里先
# 判断目录已在 PATH 里就不加；--uninstall 按安装记录只删这一段。管两种目录：
# - 装依赖的目录（~/.local/bin，或 HERDR_INSTALL_DIR / CODEX_INSTALL_DIR）：drover 在 Herdr 里按名字调用 herdr、claude / codex，
#   不在 PATH 里用不了，这一项算警告。
# - drover 自己的入口目录（BIN_DIR，~/.drover/bin）：只影响能不能直接敲 START_SHORT，完整路径（START_CMD）照样能用。只缺它
#   时这一项不算警告、不带提示（level ok、note 空）：已经装了的机器它都不在 PATH 上，带提示的话每次非交互重跑 install
#   （drover update 就是这样跑的）汇总和 --json 的 notes 里都多出同一句。退出码本来就不受影响：没有 run 的项只有 level 是
#   fail 才让 install 失败（execute）；--check 不列这一项（build_plan），依赖栏也不看这个目录（check_deps）。
# - 用自带的那份 herdr 时它的软链所在的目录（HERDR_LINK 的上一级）：和 drover 的入口目录同一类（own_dirs），只缺它不算警告——
#   drover 自己按完整路径找得到它，不在 PATH 上只是不能按名字敲。这个目录加在 PATH 末尾，别的加在最前（path_export）。
PATH_STEP_LABEL = "把命令所在的目录加进 PATH"
PATH_BLOCK_BEGIN = "# >>> drover PATH >>>"
# 说明那一行会写进用户的 shell 启动文件。认这一段只靠上下两行标记（rc_block_span），不看这一行：改它的写法，旧版本写进去
# 的那一段照样认得出、删得掉、不会再加一段（旧的那句话留在原处，到这一段因为别的原因重写时才换）。
PATH_BLOCK_NOTE = ("# drover 的 install.py 加的：drover、herdr、claude / codex 这几个命令在下面的目录里。"
                   f"{RERUN_CMD} --uninstall 会删掉这一段。")
PATH_BLOCK_END = "# <<< drover PATH <<<"
PATH_BY_DROVER = f"目录不在 PATH 里时，由\"{PATH_STEP_LABEL}\"那一项处理"
PATH_MARKS = (PATH_BLOCK_BEGIN, PATH_BLOCK_END)
# Herdr 窗口里手敲的 codex：Codex 0.17x 不带 --no-daemon 起的对话界面连共享后台服务（没在跑就起一个），命令用后台服务启动那一刻的
# 环境（官方 codex-rs/app-server-daemon/README.md："Shared clients use the environment inherited when the daemon started"），
# 没有这个窗口的 HERDR_PANE_ID，drover 认不出它在哪个窗口、当不了主会话。Codex 没有不连后台服务的配置或环境变量
# （codex-rs/tui/src/daemon_startup.rs 只认命令行参数）；drover 自己起的都带 --no-daemon（bin/drover 的 CODEX_BASE_ARGS），
# 手敲的只能在用户的交互 shell 里管：选了 codex 宿主时，在装依赖的那一次同意里往 shell 启动文件末尾加一段带标记的 codex 函数
# （codex_block；和 PATH 那一段同一个文件，见 shell_rc）。另起一段、不并进 PATH 那一段：PATH 那一段只在目录不在 PATH 上时才有、
# 按管的目录重算、只在全部卸载时删；这一段只看宿主，撤 codex 时就删。内容和这一版不一样（旧版）时和没有一样，要同意才换
# （和 PATH 那一段一样：不交互就不碰 shell 配置）。fish 这类认不出启动文件的 shell 只提示。
CODEX_STEP_LABEL = "Herdr 窗口里手敲的 codex 自动加 --no-daemon"
CODEX_BLOCK_BEGIN = "# >>> drover codex >>>"
CODEX_BLOCK_END = "# <<< drover codex <<<"
CODEX_MARKS = (CODEX_BLOCK_BEGIN, CODEX_BLOCK_END)
# 不加 --no-daemon 的子命令：codex --help（0.173.0）里除 resume、fork、agents（打开对话界面、默认连后台服务）以外的全部，含别名
# e、a，migrate-* 用通配。列"不加的"而不是"要加的"：新版本多了打开界面的子命令时自动带上；多了非界面的子命令，被加上根上的
# --no-daemon 也能解析（实测 codex --no-daemon exec --help、codex --no-daemon completion zsh 退出码都是 0），只是用不上。
# 根上的 --no-daemon 只有 remote-control 会读（变成前台跑），它在这张表里。
CODEX_NON_TUI = ("exec|e|review|login|logout|mcp|plugin|app-server|remote-control|app|completion|update|doctor|sandbox|debug|"
                 "apply|a|queue|archive|delete|unarchive|migrate-*|cloud|exec-server|features|help")
# 加在最前面（根上）：codex --no-daemon resume <id> 和 codex resume --no-daemon <id> 一样（官方测试
# resume_and_fork_preserve_no_daemon），不用在 shell 里跳过带值的选项去找子命令。参数里已有 --no-daemon、--remote 就不加：
# 同一层两个 --no-daemon 报错退出，--no-daemon 和 --remote 一起也报错（cli/src/main.rs）。用户自己定义了 codex 函数时不定义
# （typeset -f）；用 function 关键字定义，已有同名别名也不会被展开成语法错误。
CODEX_BLOCK_BODY = f'''\
if ! typeset -f codex >/dev/null 2>&1; then
function codex {{
  if [ "${{HERDR_ENV:-}}" = 1 ]; then
    case "${{1-}}" in
      {CODEX_NON_TUI}) ;;
      *)
        local _drover_arg
        for _drover_arg in "$@"; do
          case "$_drover_arg" in --no-daemon|--remote|--remote=*) command codex "$@"; return ;; esac
        done
        command codex --no-daemon "$@"
        return ;;
    esac
  fi
  command codex "$@"
}}
fi'''
CODEX_BLOCK_NOTE = ("# drover 的 install.py 加的：在 Herdr 的窗口里手敲 codex 打开对话界面（codex、codex \"提示词\"、codex resume / "
                    "fork / agents）时自动加 --no-daemon，命令就在这个窗口里跑，能当主会话；Herdr 外面、codex exec 这类原样。"
                    f"你自己定义了 codex 函数的话以你的为准。{RERUN_CMD} --uninstall --host codex 会删掉这一段。")
CODEX_BLOCK_WHAT = ("只在 Herdr 的窗口里（HERDR_ENV=1）、只对打开对话界面的用法（codex、codex \"提示词\"、codex resume / fork / agents）"
                    "在最前面加 --no-daemon，已带 --no-daemon 或 --remote 的不加；Herdr 外面、codex exec 这类原样；你自己定义了 codex "
                    "函数的不覆盖")
CODEX_SHELL_WHY = ("Herdr 窗口里手敲的 codex（不带 --no-daemon）会连上 Codex 的共享后台服务，命令在后台服务启动那一刻的环境里跑，"
                   "drover 认不出它在哪个窗口，当不了主会话（派编排者时报\"没有连接 Herdr\"）")
GIT_HINT = {"Darwin": "xcode-select --install（或 brew install git）", "Linux": "sudo apt-get install git / sudo dnf install git"}

# 验收工具：Robert C. Martin 的 crapper（圈复杂度）和 dryer（重复代码），都是 0BSD。条目验收跑 crapper（只算复杂度，不跑测试），
# 集成检查跑 dryer（扫全仓，只留碰到改动的重复）。装在 drover 自己的目录，钉提交，依赖锁版本（QUALITY_TOOLS_DEPS）；装完照
# bin/drover 的调用方式真分析一段样例（TOOL_PROBES）。装不上、分析不了只记警告（不挡安装、退出码不变），验收时报"测不了"。
# config.json 写 "quality_tools": false（或环境变量 DROVER_QUALITY_TOOLS=0）就不装、验收也不跑。
# 换版本时要核对：bin/drover 的 CRAP_SPANS_SCRIPT 直接调 crapper 的内部接口（crapper.discover.language_of / is_test_file、
# crapper.languages.functions_in_file，Function 的 name、namespace、complexity、start_line、end_line），dryer 读的是
# <root>/.metrics/dry.edn 的格式（:candidates，:left / :right 的 :file、:start-line、:end-line）。两样的格式自测里都有。
# 换钉的提交或依赖锁时，先在全新环境（临时 HOME、pip 不用缓存）按 install 真装一遍、真分析一段代码，通过了再改这里：
# 只跑 --help 查不出依赖不兼容（两个工具都在函数里才 import 语法包，--help 不走到）。
TOOLS_DIR = STATE_HOME / "tools"
QUALITY_TOOLS = {
    "crapper": ("https://github.com/unclebob/crapper.git", "c757ec79a6c15dc815238bbd9c2f4601eb54d3cc"),
    "dryer": ("https://github.com/unclebob/dryer.git", "66ff6d21a42c04afcad89c78a80066176d1294b0"),
}
# 两个工具运行时要的全部第三方包，锁死版本（两个工具的 pyproject 都只写了下限 tree-sitter>=0.24、
# tree-sitter-language-pack>=0.7；language-pack 2.x 去掉了它们在用的 download，不锁时新装的机器拉到 2.x，一分析就 ImportError）。
# pip install --no-deps 只装工具本身和这几个，再 pip check 核对它们满足工具声明的依赖：工具换了提交、多要一个包时 pip check
# 报出来，不会悄悄装上一个没锁的最新版。计划阶段对比 .venv 里装着的版本（tool_state），不一致就重装。
# 这一对在 PyPI 上有 Python 3.11–3.14 × macOS arm64 / x86_64 × Linux x86_64 / aarch64 的 wheel；language-pack 的 wheel 要
# macOS 15+、glibc 2.34+，更老的系统上 pip 会退到源码包，它要用 Rust 工具链现编译（build-backend 是 maturin），没有就装不上，
# 只记警告。
QUALITY_TOOLS_DEPS = {"tree-sitter": "0.26.1", "tree-sitter-language-pack": "1.25.2"}
QUALITY_TOOLS_ENV = "DROVER_QUALITY_TOOLS_SOURCE"  # 自测用：JSON {"工具": ["clone 地址", "提交"]} 代替上面的表，不联网
QUALITY_SWITCH_ENV = "DROVER_QUALITY_TOOLS"         # 0 / false / off：和 config 的 quality_tools: false 一样（和 bin/drover 一致）
QUALITY_OFF = "关了（config.json 的 quality_tools 是 false，或 DROVER_QUALITY_TOOLS=0）：不装、不查，验收也不跑"
# tree-sitter 语法包（bin/drover 的 TOOLS_GRAMMARS）：第一次分析某种语言时两个工具从 GitHub 下载，放这里。
TOOLS_GRAMMARS = TOOLS_DIR / "grammars"
# 语法包下载失败时语法包库抛的异常（两个工具都不接，带着它的完整类名退出）。装完自检碰到它是网络的事（它自己的下载有个改不了的
# 总超时，GitHub 慢时会超），不是装坏了：走到下载说明 import 已经过了（12-11 那次不兼容就坏在 import），.venv 留着、只记警告，
# 验收第一次分析时会再下（和以前一样）；别的分析失败才算没装上。
GRAMMAR_DOWNLOAD_ERROR = "tree_sitter_language_pack.DownloadError"
# 装完的自检：照 bin/drover 的调用方式分析一小段 Python（.venv 里的 python，语法包目录同上；第一次会下载语法包，顺便预热）。
# 两个函数结构一样、只差名字：crapper 要数出圈复杂度大于 1 的函数（这两个都是 3：循环、分支各加 1），dryer 要认出这一对重复。
TOOL_PROBE_SOURCE = '''\
def total_price(items, rate):
    total = 0
    for item in items:
        if item.taxable:
            total += item.price * (1 + rate)
        else:
            total += item.price
    return total


def total_weight(parcels, factor):
    weight = 0
    for parcel in parcels:
        if parcel.fragile:
            weight += parcel.mass * (1 + factor)
        else:
            weight += parcel.mass
    return weight
'''
# crapper 走 CRAP_SPANS_SCRIPT 用的那两个接口（language_of、functions_in_file），打印 [[函数名, 圈复杂度], …]。
CRAPPER_PROBE = r'''
import json, sys
from pathlib import Path
from crapper.discover import language_of
from crapper.languages import functions_in_file
path = Path(sys.argv[1])
found = functions_in_file(language_of(path.name), path.read_text(encoding="utf-8"), path.name, str(path.parent))
print(json.dumps([[f.name, f.complexity] for f in found]))
'''
# .venv 里装着的版本：{包名: 版本，没装是 None}。只读本地的包元数据，不联网（计划阶段、--check 都跑它）。
VENV_VERSIONS_PROBE = r'''
import json, sys
from importlib import metadata
def version(name):
    try:
        return metadata.version(name)
    except metadata.PackageNotFoundError:
        return None
print(json.dumps({name: version(name) for name in sys.argv[1:]}))
'''
# 两个工具要 Python 3.11+（它们的 pyproject 都是 requires-python >= 3.11）；macOS 自带的 /usr/bin/python3 是 3.9。
# 版本够还不行，得建得了 venv：Debian / Ubuntu 的 python3 不带 venv、ensurepip（在 python3-venv 包里），见 venv_ok。
# 先找本机已有的，再问 uv（也找得到 drover 自己装进 TOOLS_PYTHON_DIR 的那份），都没有才用 uv 装一份进 drover 的目录：
# --install-dir 放在 ~/.drover/tools/python，--no-bin 不往 ~/.local/bin 放 python 可执行文件（uv python install --help）。
TOOLS_PYTHON_MIN = (3, 11)
TOOLS_PYTHON_NAMES = ["python3.14", "python3.13", "python3.12", "python3.11", "python3"]
TOOLS_PYTHON_VERSION = "3.12"
TOOLS_PYTHON_DIR = TOOLS_DIR / "python"
TOOLS_PYTHON_MANUAL = ("自己装一个能建 venv 的 Python 3.11+（brew install python@3.12，或 python.org；Debian / Ubuntu 上"
                       "已经有 3.11+ 的话，装上 python3-venv 这个包就行）")
# 没有 uv 时装一份 drover 私有的：官方安装脚本（https://docs.astral.sh/uv/getting-started/installation/），UV_INSTALL_DIR
# 指到 ~/.drover/tools/bin（脚本把 uv 直接放进这个目录），UV_NO_MODIFY_PATH=1 不改 shell 配置
# （https://docs.astral.sh/uv/reference/installer/）。卸载时随 ~/.drover/tools 一起删。
# 钉版本：地址里带版本号就装那一版（同一页 "Request a specific version by including it in the URL"）。不钉时新装的机器拿到的是
# 当天最新的 uv，它改了 python install 的参数就装不上 Python；钉了 uv，uv python install 3.12 装的补丁版本也跟着定下来
# （"The available Python versions are bundled with each uv release"，https://docs.astral.sh/uv/reference/cli/ 的 uv python
# install）。本机已有的 uv（PATH 上的、以前装进 TOOLS_UV 的）照用，不换。换版本时同 QUALITY_TOOLS：先在全新环境真装一遍。
TOOLS_UV = TOOLS_DIR / "bin" / "uv"
UV_VERSION = "0.11.16"
UV_INSTALL_CMD = f"curl -LsSf https://astral.sh/uv/{UV_VERSION}/install.sh | sh"
UV_INSTALLER_ENV = "DROVER_UV_INSTALLER"  # 自测用：换成别的安装命令（照样交给 sh -c）
TOOLS_TIMEOUT = 600  # 秒：clone、装 uv / Python、pip install、分析样例（含下载语法包）、外部依赖的安装命令，每一步的上限
TOOLS_MANUAL = (f"~/.drover/bin/drover update 或重跑 {rerun()}会按钉的版本补装（依赖按锁的版本）；不要验收工具就在 "
                "~/.drover/config.json 写 \"quality_tools\": false。没装上时验收里 crapper、dryer 报\"测不了\"，drover 其余功能不受影响")

# 发布包自带的 herdr：装的人不用自己认识、安装 herdr。
# - 程序文件由入口脚本（包里的 install.sh）放：解开带 herdr 的全包时，把钉的那个版本放到 HERDR_HOME/<版本>/herdr。install.py
#   不从包里拷，只核对：RELEASE.json 的 herdr.sha256 里这个系统的那一个（系统名见 herdr_platform）。不在或对不上，就把它挪到
#   旁边（不删）、回头调入口的 --fetch 去取（入口看到那个位置上没有 herdr 就下全包），取回来再核对。只写 ~/.drover，不用问。
# - "正在用的那一份"是软链 HERDR_LINK → ../<版本>/herdr。install 在钉的那份核对通过后，软链不在或断了才建；它指向别的版本、
#   那个文件还在就不动：换版本由 bin/drover 的 start 在起 herdr 后台之前做，这样按名字敲到的 herdr 和跑着的后台是同一个版本。
# - 找 herdr 的顺序（herdr_bin，和 bin/drover 同一个）：PATH 上的 → 官方安装目录里的 → 这个软链。自己装了 herdr 的机器用自己
#   那份，自带的放着不用：不核对、不建软链、目录不进 PATH。按名字找到的那个解析后落在 HERDR_HOME 里的就是自带的这份（它的
#   软链目录会上 PATH），不算自己装的，照样核对（own_herdr）。
# - git 形态（clone，没有 RELEASE.json）没有钉的版本：软链在就用（只认不核对，从发布包改回 git 形态的机器上会留着），都没有
#   照旧走官方安装脚本。
# - --uninstall 不删 HERDR_HOME：删了会断掉正在跑的会话，和 drover 替你装的 herdr 不删是同一个规矩（deps_kept）。
HERDR_HOME = TOOLS_DIR / "herdr"
HERDR_LINK = HERDR_HOME / "bin" / "herdr"
HERDR_SYSTEMS = {"Darwin": "macos", "Linux": "linux"}
HERDR_CPUS = {"arm64": "aarch64", "aarch64": "aarch64", "x86_64": "x86_64", "amd64": "x86_64"}
HERDR_VERSION_RE = re.compile(r"[0-9][0-9A-Za-z._+-]*")  # 钉的版本要拼进路径：数字开头、整串匹配（fullmatch），和 bin/drover 同一条
ENTRY_SCRIPT = "install.sh"
HERDR_FETCH_HINT = ("自带的 herdr 没取回来（这次的原因看这一项\"结果\"里的报错），常见原因是连不上发布页。办法：网络好了用同样的"
                    f"参数重跑一次 {RERUN_CMD}（只补没做成的）；或者自己装一份命令行版 herdr（{HERDR_INSTALL_CMD}，或 "
                    f"{HERDR_BREW_CMD}）再重跑，PATH 上有自己的 herdr 时 drover 用它")

TS = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")


class InstallError(Exception):
    """计划阶段就能确定做不了的情况（参数冲突、包不完整、缺必要输入、主工作台不合适），直接退出（默认退出码 2）。
    extra 是 --json 时和 error 一起输出的字段。"""

    def __init__(self, message: str, rc: int = 2, **extra) -> None:
        super().__init__(message)
        self.rc = rc
        self.extra = extra


class StepWarning(Exception):
    """计划项没做成，但只记警告：不算失败，install 退出码不变（验收工具这类装不上也不影响 drover 本身的东西）。"""


class StepFailed(RuntimeError):
    """计划项失败，并带一段"怎么办"（hint）：run_step 把它放进这一项的提示，步骤下面、汇总、--json 的 notes 里都有。"""

    def __init__(self, message: str, hint: str) -> None:
        super().__init__(message)
        self.hint = hint


# ---------------------------------------------------------------- 路径与内容工具


def disp(p) -> str:
    """显示用：HOME 下的路径写成 ~/…。"""
    s = str(p)
    h = str(HOME)
    if s == h:
        return "~"
    if s.startswith(h + os.sep):
        return "~" + s[len(h):]
    return s


def expand(p: str) -> Path:
    """用户给的路径 → 绝对路径（不解析软链，保持用户的写法）。"""
    return Path(os.path.abspath(os.path.expanduser(str(p))))


def tilde(p: str) -> str:
    """写进 config.json 的写法：HOME 下的写成 ~/…。"""
    return disp(expand(p))


def link_points_to(link: Path) -> Path:
    """软链字面指向的路径（相对路径按软链所在目录展开，不解析后续软链）。"""
    raw = os.readlink(link)
    return Path(os.path.normpath(os.path.join(str(link.parent), raw)))


def same_file(a: Path, b: Path) -> bool:
    try:
        return a.is_file() and b.is_file() and a.read_bytes() == b.read_bytes()
    except OSError:
        return False


def ignored(name: str) -> bool:
    return name in COPY_IGNORE or name.endswith(".pyc") or ".bak-drover-" in name


def tree_files(root: Path) -> dict:
    """目录下参与比较的文件：相对路径 → 路径（跳过 COPY_IGNORE）。"""
    out = {}
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if not ignored(d))
        for name in filenames:
            if not ignored(name):
                p = Path(dirpath) / name
                out[str(p.relative_to(root))] = p
    return out


def same_tree(a: Path, b: Path) -> bool:
    if not (a.is_dir() and b.is_dir()):
        return False
    fa, fb = tree_files(a), tree_files(b)
    return fa.keys() == fb.keys() and all(same_file(fa[k], fb[k]) for k in fa)


def same_content(path: Path, source: Path) -> bool:
    """path（可能是软链）的内容和包里的 source 是否一样：文件比字节，目录逐个文件比。"""
    return same_tree(path, source) if source.is_dir() else same_file(path, source)


def is_drover_pkg(p: Path) -> bool:
    """看起来是不是一份 drover 包（clone、copy 安装的副本，或解开的发布包）。"""
    return (p / "bin" / "drover").is_file() and (p / "flow" / "dispatch.md").is_file()


def is_release_pkg(p: Path) -> bool:
    """p 是不是发布包的包根（有 RELEASE.json）。是不是包形态只在这里判；p 是软链时看它指向的目录。"""
    return (p / RELEASE_FILE).is_file()


def is_exe(p: Path) -> bool:
    """p（可以是软链）解析得到一个能执行的文件。"""
    return p.is_file() and os.access(str(p), os.X_OK)


_SHA256_SEEN: dict = {}  # (路径, inode, 大小, mtime) → sha256


def file_sha256(path: Path) -> Optional[str]:
    """文件的 sha256，读不了是 None。同一次运行里文件没变就不重算：找 herdr 的地方每次都要核对自带的那份（约 10 MB）；
    文件被换过（inode、大小、mtime 变了）会重算。"""
    try:
        st = path.stat()
        key = (str(path), st.st_ino, st.st_size, st.st_mtime_ns)
        if key not in _SHA256_SEEN:
            digest = hashlib.sha256()
            with path.open("rb") as f:
                for chunk in iter(lambda: f.read(1 << 20), b""):
                    digest.update(chunk)
            _SHA256_SEEN[key] = digest.hexdigest()
        return _SHA256_SEEN[key]
    except OSError:
        return None


def backup_target(path: Path) -> Path:
    """备份路径：<原名>.bak-drover-<时间>，放在原位置旁边。Codex skills 目录下的除外（见 BACKUP_DIR 的注释）。"""
    if path.parent == CODEX_SKILLS:
        base = BACKUP_DIR / "codex-skills" / f"{path.name}.bak-drover-{TS}"
    else:
        base = path.with_name(f"{path.name}.bak-drover-{TS}")
    cand, n = base, 2
    while cand.exists() or cand.is_symlink():
        cand = base.with_name(f"{base.name}-{n}")
        n += 1
    return cand


def remove_path(p: Path) -> None:
    """删软链 / 文件 / 目录（目录只在调用方确认是 drover 自己的东西时才传进来）。"""
    if p.is_symlink() or p.is_file():
        p.unlink()
    elif p.is_dir():
        shutil.rmtree(p)


def make_link(dest: Path, target: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    os.symlink(str(target), str(dest))


def relink(dest: Path, target: Path) -> None:
    """dest 换成指向 target 的软链：先在旁边建临时软链，再 os.replace 盖上去。原位置是软链、文件或不存在时这一步是原子的，
    dest 任何时刻都解析得到，不是旧的就是新的——hook、CLI 入口都经 ~/.drover/pkg 找脚本，先删再建的话中间那一瞬间它们会扑空。
    原位置是实体目录时软链盖不上去（IsADirectoryError），只能先删再换，这一种做不成原子的（调用方已确认可以删：内容相同、
    drover 自己的副本，或者已经备份挪走）。建了临时软链之后哪一步失败，都不把它留在旁边，错误照样往外抛。"""
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(f".{dest.name}.tmp-{os.getpid()}")
    remove_path(tmp)  # 同一个进程号上次被杀留下的
    os.symlink(str(target), str(tmp))
    try:
        if dest.is_dir() and not dest.is_symlink():
            shutil.rmtree(dest)
        os.replace(tmp, dest)
    finally:
        remove_path(tmp)  # 换成了：它已经改名成 dest，这里什么都不删；上面哪一步抛了错：删掉它


def read_json(path: Path) -> tuple[Optional[dict], Optional[str]]:
    """返回 (内容, 错误)。文件不存在时两个都是 None。"""
    if not path.exists():
        return None, None
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError) as exc:
        return None, f"读不了或不是合法 JSON：{exc}"
    if not isinstance(data, dict):
        return None, "顶层不是 JSON 对象"
    return data, None


def write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n")


# ---------------------------------------------------------------- 计划项


@dataclass
class Step:
    """一个计划项。run 为 None 表示不用动；level 是现状的判断：ok 正确，warn 能用但过期 / 只是提示，fail 没装对。"""
    key: str
    label: str
    path: str
    state: str
    action: str = "无需改动"
    run: Optional[Callable[[], Optional[str]]] = None
    level: str = "ok"
    fs: Optional[Path] = None          # 要备份的路径
    backup: Optional[Path] = None      # 备份到哪里；None 表示不备份
    backup_how: str = "move"           # move：整个挪走，原位置再新建；copy：复制一份，再改原文件
    note: str = ""
    result: str = ""

    def as_dict(self) -> dict:
        return {"key": self.key, "label": self.label, "path": self.path, "state": self.state,
                "action": self.action, "changes": self.run is not None, "level": self.level,
                "backup": disp(self.backup) if self.backup else None, "note": self.note, "result": self.result}


@dataclass
class Ctx:
    hosts: list
    mode: str
    workspace: Optional[str]             # config 写法（~/…）；只有 --check / --uninstall 时可能是 None（没配置主工作台）
    repo_dirs: list
    config_update: dict                  # 要写进 config.json 的键（没有配置时的全套默认值，或显式传的参数）
    config_existing: Optional[dict]
    config_error: Optional[str]
    profile: Optional[str] = None        # 生效的团队 profile（config 写法：名字或 ~/… 路径）；None 表示没配置
    dry_run: bool = False
    checking: bool = False
    state: dict = field(default_factory=dict)       # 上次的安装记录
    created: list = field(default_factory=list)     # 本次新建的文件（绝对路径字符串）
    added_rules: dict = field(default_factory=dict)  # 本次加的规则：settings 文件绝对路径 → 规则列表
    dropped_rules: dict = field(default_factory=dict)  # 本次删掉的 drover 旧规则（CLAUDE_GLOBAL_RETIRED）：同上
    added_hooks: dict = field(default_factory=dict)  # 本次加（或更新成）的 hook 命令：settings 文件绝对路径 → 命令列表
    dropped_hooks: dict = field(default_factory=dict)  # 本次换掉的 drover 旧 hook 命令（路径变了）：同上
    backups: list = field(default_factory=list)     # 本次做的备份
    herdr_status: Optional[dict] = None
    herdr_status_error: Optional[str] = None
    # 往 ~/.drover 以外装依赖（herdr、宿主命令行、nvm + Node）怎么办：yes（--install-deps，直接装）、ask（交互终端，一句 [Y/n]
    # 问完）、no（非交互，只给命令）。
    deps_mode: str = "no"
    deps_planned: list = field(default_factory=list)  # 这次计划要装的外部依赖：(ask 时一起问的那一行, 计划项)
    deps_consent: Optional[bool] = None  # ask 时用户的回答；还没问是 None
    edit_asks: dict = field(default_factory=dict)  # 只改 shell 配置的计划项 → ask 时它在提问里的几行（第一行是改什么，后面是加了 / 不加会怎样）
    deps_installed: dict = field(default_factory=dict)  # 这次由 drover 装上的外部依赖：名字 → 路径（记进安装记录，卸载时列出来）
    path_dirs: list = field(default_factory=list)  # shell 配置里 drover 那段 PATH 管的目录（加好了或早就加过）：后面的安装命令 PATH 里带上
    path_block: Optional[str] = None     # 这次往哪个 shell 启动文件加了 PATH 那一段（记进安装记录，--uninstall 按它删）
    codex_block: Optional[str] = None    # codex 函数那一段在哪个 shell 启动文件里（这次加的或早就加好的；记进安装记录，同上）
    herdr_planned: bool = False          # 计划里有"安装 herdr"这一项（后面要用 herdr 的项先计划好，等它装完再跑）
    herdr_installed: Optional[str] = None  # 这次装上的 herdr 路径
    node_planned: bool = False           # 计划里有"用 nvm 装 Node"这一项（插件那一项等它装完再看 Node）
    oncall: bool = False                 # 接不接飞书 oncall（选装，make_ctx 里按 oncall_enabled 算）
    oncall_plugins: Optional[list] = None  # herdr plugin list --json 的插件列表（缓存）；查不了时是 None
    oncall_list_error: Optional[str] = None
    oncall_installed_now: bool = False   # 这次由 drover 装上了插件（写进安装记录，--uninstall 才会卸它）
    oncall_old_pid: Optional[int] = None  # 升级前的接收程序（0 表示没有 PID），还没核实换新时留给重试
    oncall_legacy_poller: bool = False   # 旧 status 只报接收程序活着，未记录归属和 PID
    oncall_env_path: Optional[str] = None  # drover.env 的路径（知道了就写进安装记录，--uninstall 按它删）
    node: Optional[tuple] = None         # (node 路径, 版本)；找不到是 (None, None)
    feishu: Optional[str] = None         # 交互终端装完时飞书配没配：paired / unpaired；不查或查不了是 None
    quality_tools: bool = True           # 装不装验收工具（make_ctx 里按 quality_tools_enabled 算）
    tools_python: Optional[str] = None   # 给验收工具建 .venv 用的 Python 3.11+（找到或装上之后才有）

    @property
    def workspace_path(self) -> Path:
        return expand(self.workspace)


# ---------------------------------------------------------------- herdr


def herdr_fallback_dirs() -> list:
    """herdr 官方安装脚本装到的目录：PATH 没刷新时（刚装完、或者没把这个目录加进 PATH）去这里找。
    只看安装脚本的位置，不猜 Homebrew 之类的目录（那些本来就在 PATH 里）。"""
    dirs = []
    if os.environ.get("HERDR_INSTALL_DIR"):
        dirs.append(Path(os.path.expanduser(os.environ["HERDR_INSTALL_DIR"])))
    dirs.append(HOME / ".local" / "bin")
    return dirs


@dataclass(frozen=True)
class OwnHerdr:
    """用户自己装的 herdr：在哪，按名字（PATH）找不找得到。"""
    path: Path
    on_path: bool


def own_herdr() -> Optional[OwnHerdr]:
    """用户自己装的 herdr：PATH 上按名字找到的，没有再看官方安装目录里的（装了、那个目录不在 PATH 上）；都没有返回 None。
    "PATH 上的 → 官方安装目录里的"只在这里判，别处都经它。找到的那个解析后落在 HERDR_HOME 里的是自带的那份，不算自己装的
    （bin/drover 的 herdr_is_bundled 是同一个口径）：自带那份的软链目录本来就会上 PATH——install 往 shell 配置里加
    （path_export），drover start 起后台时也加进 herdr 窗口的 PATH——把它算成自己装的，钉的那份就没人核对了。"""
    named = shutil.which("herdr")
    exe = Path(named) if named else next((d / "herdr" for d in herdr_fallback_dirs() if is_exe(d / "herdr")), None)
    if exe is None or HERDR_HOME.resolve() in exe.resolve().parents:
        return None
    return OwnHerdr(exe, bool(named))


def herdr_off_path() -> Optional[Path]:
    """自己装的 herdr 在官方安装目录里、那个目录又不在 PATH 上时，返回那个可执行文件。"""
    own = own_herdr()
    return own.path if own and not own.on_path else None


@dataclass(frozen=True)
class HerdrPin:
    """这份发布包钉的 herdr：版本、这个系统的 sha256（清单里没有这个系统是 None）、入口脚本放它的位置。"""
    version: str
    sha256: Optional[str]
    path: Path


def herdr_platform() -> str:
    """这台机器在 RELEASE.json 的 herdr.sha256 里叫什么："系统-CPU"，叫法同 herdr 官方（入口脚本挑全包用的也是这一套）。"""
    return f"{HERDR_SYSTEMS.get(platform.system(), platform.system())}-{HERDR_CPUS.get(platform.machine(), platform.machine())}"


def herdr_pin() -> Optional[HerdrPin]:
    """这份包钉的 herdr（RELEASE.json 的 herdr）。git 形态没有清单、清单里没有像样的 herdr 版本，返回 None。"""
    data, _ = read_json(PKG_ROOT / RELEASE_FILE)
    info = (data or {}).get("herdr")
    version = info.get("version") if isinstance(info, dict) else None
    if not isinstance(version, str) or not HERDR_VERSION_RE.fullmatch(version):
        return None
    sums = info.get("sha256")
    digest = sums.get(herdr_platform()) if isinstance(sums, dict) else None
    return HerdrPin(version, digest if isinstance(digest, str) and digest else None, HERDR_HOME / version / "herdr")


def pin_state(pin: HerdrPin) -> str:
    """钉的那份在入口放的位置上是什么样：ok（在、能执行、校验值对得上）、missing（不在）、changed（在，但对不上）。"""
    if not os.path.lexists(pin.path):
        return "missing"
    return "ok" if pin.sha256 and is_exe(pin.path) and file_sha256(pin.path) == pin.sha256 else "changed"


PIN_PROBLEM = {"missing": "不在", "changed": "校验值对不上（被换过，或者没下完整）"}  # pin_state 不是 ok 时怎么说


def bundled_herdr() -> Optional[Path]:
    """正在用的自带 herdr：软链 HERDR_LINK 解析得到可执行文件时返回这个软链（经它调，和跑着的后台是同一份）。它指向的正是这份
    包钉的那一份、校验值又对不上时不算：对不上的程序不执行，plan_herdr 会把它挪开重取。指向别的版本的（换了版本、还没轮到
    drover start 换过去）、git 形态下的，没有可核对的校验值，只认不核对。"""
    if not is_exe(HERDR_LINK):
        return None
    pin = herdr_pin()
    if pin and HERDR_LINK.resolve() == pin.path.resolve() and pin_state(pin) != "ok":
        return None
    return HERDR_LINK


def bundled_in_use() -> bool:
    """这台机器用的是（或者这次装完会是）自带的那份：没有自己的 herdr，而这是发布包（自带那份由 plan_herdr 核对、取回），
    或者软链本来就在（git 形态只认）。"""
    return not own_herdr() and (is_release_pkg(PKG_ROOT) or bundled_herdr() is not None)


def bundled_herdr_used() -> bool:
    """自带的那份 herdr 用没用过：软链 HERDR_LINK 解析得到程序才算。软链不在（一直用自己的 herdr）时没有会话是它起的，
    ~/.drover/tools/herdr/bin/herdr 这条命令也不存在——卸载时留它的原因和手动删法都按这个写（unplan_tools_keeping_herdr、
    deps_kept、print_kept_deps）。"""
    return is_exe(HERDR_LINK)


def herdr_bin() -> Optional[str]:
    """drover 用哪个 herdr，顺序和 bin/drover 同一个：自己装的（own_herdr：PATH 上的 → 官方安装目录里的）→ 自带的那份。"""
    own = own_herdr()
    found = own.path if own else bundled_herdr()
    return str(found) if found else None


def herdr_missing_fix() -> str:
    """找不到 herdr 时怎么办：发布包自带 herdr，重跑 install 会核对、取回；git 形态装官方的。"""
    if is_release_pkg(PKG_ROOT):
        return f"重跑 {RERUN_CMD}：它会核对发布包自带的那份，不在或对不上就重新取"
    return f"先装 herdr（{HERDR_INSTALL_CMD}，或重跑 install 时加 --install-deps）"


def run_herdr(args: list, timeout: int = HERDR_TIMEOUT) -> subprocess.CompletedProcess:
    exe = herdr_bin()
    if not exe:
        looked = "、".join(["PATH", *[disp(d) for d in herdr_fallback_dirs()], disp(HERDR_LINK)])
        raise RuntimeError(f"找不到 herdr（{looked} 都没有）：{herdr_missing_fix()}")
    return subprocess.run([exe, *args], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, text=True, timeout=timeout)


def herdr_install_cmd() -> str:
    return os.environ.get(HERDR_INSTALLER_ENV) or HERDR_INSTALL_CMD


def herdr_desktop() -> Optional[str]:
    """机器上有桌面版 Herdr 时返回它的叫法和位置（没有返回 None）。只看官方安装脚本 / 安装包落文件的位置在不在：
    - Herdr app：Linux 是 ${XDG_DATA_HOME:-~/.local/share}/herdr-app，macOS 是 ~/Applications/Herdr.app（安装脚本）或
      /Applications/Herdr.app（dmg、brew cask）——安装脚本自己也是按这三处判断装过没有（app/install.sh 第 66 行）；
      两个系统都有软链 ~/.local/bin/herdr-app（第 89、135 行）。
    - 只有 herdr-core：~/.local/bin/herdr-core（core/install.sh 第 14、114–117 行）。
    不看 hc：别的软件也带叫 hc 的命令（core/install.sh 第 6–7 行）。不看 PATH：上面几处已经覆盖各种装法。"""
    data = Path(os.environ.get("XDG_DATA_HOME") or HOME / ".local" / "share")
    system = (os.environ.get(HERDR_APP_DIRS_ENV) or "/Applications").split(os.pathsep)
    local_bin = HOME / ".local" / "bin"
    apps = [data / "herdr-app", HOME / "Applications" / "Herdr.app", *[Path(d) / "Herdr.app" for d in system if d],
            local_bin / "herdr-app"]
    app = next((p for p in apps if os.path.lexists(p)), None)
    if app:
        return f"桌面版 Herdr（{disp(app)}）"
    core = local_bin / "herdr-core"
    return f"herdr-core（桌面版 Herdr 的内核，{disp(core)}）" if os.path.lexists(core) else None


def desktop_note(installed: bool) -> str:
    """机器上有桌面版 Herdr 时的一句说明（没有是空串）；installed：命令行版 herdr 装了没有。发布包一律按装了说（同
    plan_bundled_herdr）：herdr 跟着包走，自带那份不在、对不上（重跑 install 取回），或者包没带这个系统的（自己装一份），
    怎么办都写在计划项的要做、--check 的装法里。计划里"herdr 命令"的现状、"下一步"第 1 条、--check 依赖栏 herdr 那一行都用它。"""
    found = herdr_desktop()
    if not found:
        return ""
    head = f"这台机器上有{found}，它和 drover 用的命令行版 herdr（官网叫 Herdr TUI）是两个互不相通的程序"
    tail = f"开主会话是在终端里运行 {START_CMD}，不是打开桌面应用"
    if installed or is_release_pkg(PKG_ROOT):
        return f"{head}；{tail}"
    return f"{head}：要另装一份命令行版，和桌面版互不影响；装完{tail}"


def with_desktop_note(state: str, installed: bool) -> str:
    note = desktop_note(installed)
    return f"{state}。{note}" if note else state


def confirm(question: str) -> bool:
    """交互终端里问一句 [Y/n]：直接回车算同意。"""
    try:
        answer = input(question).strip().lower()
    except EOFError:
        return False
    return answer in ("", "y", "yes", "是", "好")


def interactive(args: argparse.Namespace) -> bool:
    """交互终端：stdin、stdout 都是终端，且不是 --json。缺依赖时问一句 [Y/n]、首次安装问主工作台，都按它判断。"""
    return not args.json and sys.stdin.isatty() and sys.stdout.isatty()


def script_blocker(installer_env: str) -> Optional[str]:
    """官方安装脚本在这台机器上跑不了的原因（只支持 macOS / Linux、要 curl）；换了安装命令（*_INSTALLER）时不查。"""
    if os.environ.get(installer_env):
        return None
    if platform.system() not in ("Darwin", "Linux"):
        return "官方安装脚本只支持 macOS / Linux"
    return None if shutil.which("curl") else "官方安装脚本要用 curl：先装 curl"


def plan_dep(ctx: "Ctx", step: "Step", name: str, cmd: str, where: str, profile: str,
             run: Callable[[], Optional[str]]) -> "Step":
    """缺的外部依赖怎么装：动作里写清要跑的命令、装到哪、改不改 shell 配置、要不要 sudo。--install-deps / 交互终端：挂上 run，
    记进这次要装的清单（交互终端里正式安装前一句 [Y/n] 问完）；非交互又没带 --install-deps：只给命令。"""
    detail = f"{cmd}（装到 {where}；{profile}；{DEPS_NO_SUDO}）"
    return plan_with_consent(
        ctx, step, f"{name}：{detail}",
        f"没自动装（不是交互终端，也没加 --install-deps）：手动执行 {detail}，或者运行 {rerun('--install-deps')}",
        (f"安装 {name}：直接执行（--install-deps） {detail}",
         f"安装 {name}：装之前问你一句（这次要装的几样一起问），同意就执行 {detail}"), run)


def plan_with_consent(ctx: "Ctx", step: "Step", line: str, manual: str, how: tuple,
                      run: Callable[[], Optional[str]]) -> "Step":
    """往 ~/.drover 以外改东西的计划项按 deps_mode 定动作：非交互又没带 --install-deps 只给 manual（不做、也不备份）；
    --install-deps / 交互终端用 how 里对应的那句、挂上 run，line 记进这次一句 [Y/n] 问完的清单。"""
    if ctx.deps_mode == "no":
        step.action, step.backup = manual, None
        return step
    step.action = how[0] if ctx.deps_mode == "yes" else how[1]
    step.run, step.note = run, ""  # 手动做法的提示用不着了
    ctx.deps_planned.append((line, step))
    return step


def deps_allowed(ctx: "Ctx") -> bool:
    """往 ~/.drover 以外改东西得到同意没有：--install-deps，或者交互终端里答了 y。"""
    return ctx.deps_mode == "yes" or bool(ctx.deps_consent)


def deps_question(ctx: "Ctx") -> tuple:
    """交互终端里正式安装前那一问的 (提问前面的几行, 提问那句)。有要装的（herdr、宿主命令行、Node）：列出这几样一起问，
    要改的 shell 配置也列在里面。这次要问的只有 shell 配置（PATH 那一段、codex 函数，都留了 ctx.edit_asks）：这一问不装东西，
    问的是加不加，每一处照实说改什么、加了 / 不加会怎样。"""
    asks = [ctx.edit_asks.get(st.key) for _, st in ctx.deps_planned]
    if not all(asks):
        return (["这次要往 ~/.drover 以外装这几样（官方安装脚本，都装在你的家目录）：",
                 *[f"  - {line}" for line, _ in ctx.deps_planned]], "现在装吗？[Y/n] ")
    if len(asks) == 1:
        detail, *rest = asks[0]
        return [f"这次不装东西，只有一处要改：{detail}", *rest], "现在加吗？[Y/n] "
    lead = [f"这次不装东西，只有 {len(asks)} 处 shell 配置要改："]
    for detail, *rest in asks:
        lead += [f"  - {detail}", *[f"  {line}" for line in rest]]
    return lead, "现在加吗？[Y/n] "


def ask_deps(ctx: "Ctx") -> None:
    """交互终端里正式安装之前：这次要往 ~/.drover 以外改的几样，一句 [Y/n] 问完（直接回车算同意；怎么问见 deps_question）。
    答 n：这几项都不做，也不先备份。Ctrl-C：还什么都没装，退出码 130。"""
    if ctx.deps_mode != "ask" or ctx.dry_run or not ctx.deps_planned:
        return
    lead, prompt = deps_question(ctx)
    print("\n".join(lead))
    try:
        ctx.deps_consent = confirm(prompt)
    except KeyboardInterrupt:
        print()
        raise InstallError("取消了：什么都没装。", rc=130)
    if not ctx.deps_consent:
        for _, st in ctx.deps_planned:
            st.backup = None
    print()


def run_dep(ctx: "Ctx", cmd: str, env: Optional[dict] = None) -> str:
    """执行一样外部依赖的安装命令（sh -c，复用装验收工具的 tool_cmd），返回最后几行输出。用户没同意、退出码不是 0、超时都抛
    RuntimeError（调用方按这一项的规则算失败或警告）。env 里值是 None 的键从环境里去掉。drover 在 shell 配置里加了 PATH 的
    目录也放进这条命令的 PATH：Codex 的安装脚本看到目录已在 PATH 里，就不再往 profile 加它自己那段（install.sh 第 602–607 行
    比的是脚本进程的 $PATH）。"""
    if not deps_allowed(ctx):
        raise RuntimeError(f"你选了不装。要装时手动执行 {cmd} 再重跑 {RERUN_CMD}，或者直接运行 {RERUN_CMD} --install-deps"
                           "（copy 方式装的都再加 --mode copy）")
    if ctx.path_dirs:
        env = {**(env or {}), "PATH": os.pathsep.join([*map(str, ctx.path_dirs), os.environ.get("PATH", "")])}
    print(f"执行：{cmd}", file=sys.stderr, flush=True)
    out = tool_cmd(["sh", "-c", cmd], cmd, env=env)
    return "；".join(line.strip() for line in out.strip().splitlines()[-4:] if line.strip())


def run_herdr_installer(ctx: "Ctx") -> str:
    """跑 herdr 的安装命令，返回输出的最后几行。跑失败时带上怎么办（HERDR_FAILED_HINT）；是用户不让装的不带。"""
    try:
        return run_dep(ctx, herdr_install_cmd())
    except RuntimeError as exc:
        raise StepFailed(str(exc), HERDR_FAILED_HINT if deps_allowed(ctx) else "")


def install_herdr(ctx: "Ctx") -> str:
    """执行 herdr 的安装命令（默认是官方安装脚本），装完在 PATH 和官方安装目录里找到它。必需项：失败算这一项失败。"""
    tail = run_herdr_installer(ctx)
    own = own_herdr()
    if not own:
        raise RuntimeError(f"安装命令跑完了，但找不到 herdr（看过 PATH 和 {'、'.join(disp(d) for d in herdr_fallback_dirs())}）：{tail[:300]}")
    exe = str(own.path)
    ctx.herdr_status, ctx.herdr_status_error = None, None  # 之前"找不到 herdr"的结果作废
    ctx.herdr_installed = ctx.deps_installed["herdr"] = exe
    on_path = own.on_path or own.path.parent in ctx.path_dirs
    return f"装好了：{disp(exe)}" + ("" if on_path else "（这个目录不在 PATH 里，见汇总里的提示）")


def fetch_cmd() -> list:
    """回头调入口去取的命令：包里的 install.sh --fetch --version <这份包的版本>（不跑 install.py；钉的 herdr 不在就下全包、
    放到 HERDR_HOME/<版本>/herdr，返回 0 就保证它在）。"""
    return ["sh", str(PKG_ROOT / ENTRY_SCRIPT), "--fetch", "--version", release_field("version") or ""]


def fetch_env(ctx: "Ctx") -> dict:
    """调入口时多带的环境。状态目录指明是这一个（入口默认也是 ~/.drover，HOME 被换过时两边才不会对不上）。发布页前缀：入口
    不读 config.json，config 写了 release_base（镜像）而环境里没设 DROVER_RELEASE_BASE 时带上，和 bin/drover 的更新同一个
    规矩；环境里设了的原样传下去。"""
    env = {"DROVER_STATE_DIR": str(STATE_HOME)}
    base = (ctx.config_existing or {}).get("release_base")
    if isinstance(base, str) and base and not os.environ.get("DROVER_RELEASE_BASE"):
        env["DROVER_RELEASE_BASE"] = base
    return env


def link_bundled_herdr(ctx: "Ctx", pin: HerdrPin) -> str:
    """钉的那份核对通过之后：软链 HERDR_LINK 不在或断了就建（相对软链 ../<版本>/herdr，原子换）；解析得到可执行文件就不动
    （指向别的版本时由 drover start 换，见 HERDR_HOME 上面的说明）。"""
    ctx.herdr_status, ctx.herdr_status_error = None, None  # 之前"找不到 herdr"的结果作废
    if is_exe(HERDR_LINK):
        return f"软链 {disp(HERDR_LINK)} 不用动"
    relink(HERDR_LINK, Path("..") / pin.version / "herdr")
    return f"建了软链 {disp(HERDR_LINK)} → ../{pin.version}/herdr"


def restore_bundled_herdr(ctx: "Ctx", pin: HerdrPin) -> str:
    """钉的那份不在或对不上：对不上的挪到旁边（不删），回头调入口去取，取回来再核对；还不对、入口失败都算这一项失败。"""
    moved = ""
    if not release_field("version"):  # 不带版本的 --fetch 取的是最新一版，钉的 herdr 可能是另一个
        raise StepFailed(f"{PKG_ROOT / RELEASE_FILE} 里没有 version，没法告诉入口取哪一版", HERDR_FETCH_HINT)
    if os.path.lexists(pin.path):
        aside = backup_target(pin.path)
        os.replace(pin.path, aside)
        moved = f"原来那份挪到了 {disp(aside)}；"
    cmd = fetch_cmd()
    try:
        tool_cmd(cmd, shlex.join(cmd), env=fetch_env(ctx))
    except RuntimeError as exc:
        raise StepFailed(f"{moved}{exc}", HERDR_FETCH_HINT)
    if pin_state(pin) != "ok":
        raise StepFailed(f"{moved}入口取回来的 {disp(pin.path)} {PIN_PROBLEM[pin_state(pin)]}（{RELEASE_FILE} 里这个系统的 "
                         f"sha256 是 {pin.sha256}）", HERDR_FETCH_HINT)
    return f"{moved}重新取了一份，校验值对得上；{link_bundled_herdr(ctx, pin)}"


def bundled_blocker() -> Optional[str]:
    """这份发布包的清单核对不了自带的 herdr 的原因（核对得了返回 None）：没钉版本，或者没有这个系统的校验值。"""
    pin = herdr_pin()
    if pin and pin.sha256:
        return None
    what = "没有钉 herdr 的版本" if pin is None else f"没有这个系统（{herdr_platform()}）的 herdr 校验值"
    return f"{PKG_ROOT / RELEASE_FILE} 里{what}：这份发布包没带这个系统能用的 herdr"


def plan_bundled_herdr(ctx: "Ctx", key: str, label: str) -> "Step":
    """发布包形态、机器上没有自己的 herdr：用自带的那份（HERDR_HOME 上面的说明）。钉的那份在、对得上：软链不在就建。不在或
    对不上：挪开、回头调入口去取。清单核对不了：这一项失败，不回落到官方安装脚本（包没带这个系统的 herdr 是包的问题）。"""
    blocker = bundled_blocker()
    if blocker:
        return Step(key, label, disp(HERDR_LINK), with_desktop_note(f"核对不了自带的 herdr：{blocker}", True), level="fail",
                    action=f"不动。自己装一份命令行版 herdr（{HERDR_INSTALL_CMD}，或 {HERDR_BREW_CMD}）再重跑 {RERUN_CMD}")
    pin = herdr_pin()
    name, state = f"drover 自带的 herdr {pin.version}", pin_state(pin)
    if state != "ok":
        step = Step(key, label, disp(pin.path), with_desktop_note(f"{name} {PIN_PROBLEM[state]}", True), level="fail",
                    action=("把它挪到旁边（不删），" if state == "changed" else "") + f"回头调入口重新取：{shlex.join(fetch_cmd())}"
                           f"（只写 {disp(STATE_HOME)}），取回来再核对",
                    run=lambda: restore_bundled_herdr(ctx, pin))
    elif not is_exe(HERDR_LINK):
        step = Step(key, label, disp(HERDR_LINK), with_desktop_note(f"{name} 在、校验值对得上，正在用的那个软链还没有", True),
                    action=f"建软链 → ../{pin.version}/herdr", run=lambda: link_bundled_herdr(ctx, pin), level="fail")
    else:
        using = HERDR_LINK.resolve()
        other = "" if using == pin.path.resolve() else f"；正在用的还是 {disp(using)}，{START_SHORT} 下次起 Herdr 后台之前换过去"
        return Step(key, label, disp(HERDR_LINK), with_desktop_note(f"已装（{name}，校验值对得上{other}）", True))
    ctx.herdr_planned = True
    return step


def herdr_integration_status(ctx: Ctx) -> Optional[dict]:
    """解析 `herdr integration status`：每行 "<agent>: <状态> (<hook 路径>)"。只读，dry-run 和 --check 也会跑。"""
    if ctx.herdr_status is not None or ctx.herdr_status_error is not None:
        return ctx.herdr_status
    try:
        res = run_herdr(["integration", "status"])
    except (RuntimeError, OSError, subprocess.SubprocessError) as exc:
        ctx.herdr_status_error = str(exc)
        return None
    if res.returncode != 0:
        ctx.herdr_status_error = f"herdr integration status 退出码 {res.returncode}：{res.stderr.strip()[:200]}"
        return None
    status = {}
    for line in res.stdout.splitlines():
        name, sep, rest = line.partition(":")
        if sep:
            status[name.strip()] = rest.strip()
    ctx.herdr_status = status
    return status


def herdr_skill_text() -> str:
    res = run_herdr(["--skill"])
    if res.returncode != 0 or not res.stdout.strip():
        raise RuntimeError(f"herdr --skill 没有输出技能内容（退出码 {res.returncode}）：{res.stderr.strip()[:200]}")
    return res.stdout if res.stdout.endswith("\n") else res.stdout + "\n"


# ---------------------------------------------------------------- 宿主、配置、安装记录


def detect_hosts() -> tuple[list, str]:
    """--host 没给时：PATH 里有 claude 命令或 ~/.claude 目录存在 → claude；codex 命令或 CODEX_HOME（~/.codex）存在 → codex。"""
    found, why = [], []
    if shutil.which("claude") or CLAUDE_HOME.is_dir():
        found.append("claude")
        why.append("claude：" + ("PATH 里有 claude 命令" if shutil.which("claude") else f"{disp(CLAUDE_HOME)} 存在"))
    if shutil.which("codex") or CODEX_HOME.is_dir():
        found.append("codex")
        why.append("codex：" + ("PATH 里有 codex 命令" if shutil.which("codex") else f"{disp(CODEX_HOME)} 存在"))
    return found, "；".join(why)


def parse_hosts(value: Optional[str]) -> Optional[list]:
    if value is None:
        return None
    return list(HOSTS) if value == "both" else [value]


def load_state() -> dict:
    data, _ = read_json(STATE_FILE)
    return data or {}


def resolve_config(args: argparse.Namespace) -> tuple[Optional[str], list, dict, Optional[dict], Optional[str]]:
    """算出生效的 workspace / repo_dirs，以及要写进 config.json 的键。
    已有配置时不覆盖，除非显式传了 --workspace / --repo-dir / --profile（只改传了的那个键）。
    --profile none 在 update 里记成 profile: None，写文件时去掉这个键。
    主工作台没有默认值：config 里没有、也没传 --workspace 时 workspace 是 None（install 之前已经由 ensure_workspace
    问过或按缺参数退出了，只有 --check / --uninstall 会拿到 None），repo_dirs 跟着为空。"""
    existing, err = read_json(CONFIG_FILE)
    base = existing or {}
    update = {}
    if args.workspace is not None:
        update["workspace"] = tilde(args.workspace)
    if args.repo_dir:
        update["repo_dirs"] = [tilde(d) for d in args.repo_dir]
    profile_arg = getattr(args, "profile", None)
    if profile_arg is not None:
        update["profile"] = profile_value(profile_arg)
    if getattr(args, "no_oncall", False):
        update["oncall"] = False
    elif getattr(args, "oncall", False):
        update["oncall"] = True
    workspace = update.get("workspace") or base.get("workspace") or None
    repo_dirs = update.get("repo_dirs") or base.get("repo_dirs") or ([workspace] if workspace else [])
    if existing is None and err is None and workspace:
        update = {"workspace": workspace, "repo_dirs": repo_dirs,
                  **({"profile": update["profile"]} if update.get("profile") else {}),
                  **({"oncall": update["oncall"]} if "oncall" in update else {})}
    return workspace, list(repo_dirs), update, existing, err


def config_workspace() -> Optional[str]:
    """已有 config.json 里的 workspace；没有文件、读不了、或者没有这个键时是 None（都算首次安装）。"""
    existing, _ = read_json(CONFIG_FILE)
    value = (existing or {}).get("workspace")
    return value if isinstance(value, str) and value.strip() else None


def home_problem(workspace: str) -> Optional[str]:
    """主工作台是家目录本身或它的上级目录（含 /）时返回原因，否则 None。
    比较解析后的真实路径：~、相对路径（按当前目录）、末尾斜杠、软链都算。"""
    real = Path(os.path.realpath(expand(workspace)))
    home_real = Path(os.path.realpath(HOME))
    if real == home_real:
        what, where = "家目录", "" if workspace.rstrip("/") == "~" else "，解析后就是家目录"
        extra = "；而且 <主工作台>/.claude/settings.local.json 就是 ~/.claude/settings.local.json，会落进 Claude Code 的用户配置目录"
    elif real in home_real.parents:
        what, where, extra = "家目录的上级目录", "" if workspace == str(real) else f"，解析后是 {real}", ""
    else:
        return None
    return (f"主工作台不能是{what}（{workspace}{where}）：Claude Code 会从当前目录往上找 CLAUDE.md、Codex 会加载 AGENTS.md，"
            f"主工作台设在这里，drover 的路由规则会进到家目录下的所有会话{extra}。换一个你平时放各个仓库的目录。")


def missing_workspace() -> InstallError:
    """非交互（agent 的 shell、管道、CI、--json）时首次安装没传 --workspace：退出码 2。不给建议值。"""
    msg = "首次安装要用 --workspace 指定主工作台（你平时放各个仓库、开主会话的目录，不能是家目录）。"
    if CONFIG_FILE.exists():
        _, err = read_json(CONFIG_FILE)
        msg += f"{disp(CONFIG_FILE)} 在，但里面没有可用的 workspace（{err or '没有这个键'}），也按首次安装算。"
    msg += ("重跑时加上 --workspace <目录>。--repo-dir（按名字找仓库的目录）默认就是 workspace，"
            "仓库不都放在主工作台下时再加。在终端里重跑安装命令会问你。")
    return InstallError(msg, missing="workspace")


def ask_workspace() -> str:
    """交互终端里问主工作台，没有默认值：空输入、不是目录、是家目录（或它的上级）时说明原因再问。
    EOF（Ctrl-D）按缺参数退出（退出码 2），Ctrl-C 退出码 130；两种都什么都没装。"""
    question = WORKSPACE_QUESTION + "："
    while True:
        try:
            answer = input(question).strip()
        except EOFError:
            print()
            raise missing_workspace()
        except KeyboardInterrupt:
            print()
            raise InstallError("取消了：没有填主工作台，什么都没装。", rc=130)
        if not answer:
            print("要填一个目录（输入支持 ~）。")
            continue
        if expand(answer).exists() and not expand(answer).is_dir():
            print(f"{disp(expand(answer))} 不是目录，换一个。")
            continue
        problem = home_problem(answer)
        if problem:
            print(problem)
            continue
        return answer


def ensure_workspace(args: argparse.Namespace) -> None:
    """安装和 --dry-run 之前：config.json 里没有 workspace、也没传 --workspace（首次安装）时，交互终端里问一句，
    答案当成 --workspace；非交互时按缺参数退出。已有 config 的 workspace 照旧沿用，不问。"""
    if args.workspace is not None or config_workspace():
        return
    if not interactive(args):
        raise missing_workspace()
    args.workspace = ask_workspace()


def check_workspace(args: argparse.Namespace) -> None:
    """安装和 --dry-run 之前：生效的主工作台（--workspace、交互输入、已有 config.json）是家目录或它的上级目录时拒绝，
    退出码 2，什么都不写。--check 只提示（plan_workspace_location），--uninstall 不查（要能撤掉以前装在家目录的区块）。"""
    if args.workspace is not None:
        problem = home_problem(args.workspace)
        if problem:
            raise InstallError(f"--workspace {args.workspace}：{problem}", invalid="workspace",
                               rejected_workspace=args.workspace)
        return
    current = config_workspace()
    problem = home_problem(current) if current else None
    if problem:
        raise InstallError(f"{disp(CONFIG_FILE)} 里的 workspace 是 {current}：{problem}"
                           "重跑时加上 --workspace <目录>（只改这个键，改之前先备份）。",
                           invalid="workspace", rejected_workspace=current)


def profile_value(raw: str) -> Optional[str]:
    """--profile 的写法 → 写进 config 的值：none 去掉（None）；名字原样；路径（带 / 或以 ~ 开头）写成 ~/… 的绝对形式。"""
    raw = raw.strip()
    if raw.lower() in PROFILE_NONE:
        return None
    return tilde(raw) if ("/" in raw or raw.startswith("~")) else raw


def profile_dir(value: str, pkg_root: Path) -> Path:
    """和 bin/drover 的 profile_info 一致：名字 → <包根>/profiles/<名>/；带 / 或以 ~ 开头 → 那个目录（相对路径按 config.json 所在目录算）。"""
    value = str(value).strip()
    if "/" in value or value.startswith("~"):
        p = Path(os.path.expanduser(value))
        return p if p.is_absolute() else CONFIG_FILE.parent / p
    return pkg_root / "profiles" / value


def effective_profile(existing: Optional[dict], update: dict) -> Optional[str]:
    if "profile" in update:
        return update["profile"]
    value = (existing or {}).get("profile")
    return str(value).strip() if value and str(value).strip() else None


def check_profile_arg(args: argparse.Namespace) -> None:
    """显式传了 --profile 时先确认它能解析到目录：写进去一个不存在的 profile，drover playbook 会报错、团队规则会丢。"""
    if args.profile is None:
        return
    value = profile_value(args.profile)
    if value is None:
        return
    if "/" not in value and not value.startswith("~") and not PROFILE_NAME_RE.match(value):
        raise InstallError(f"--profile {args.profile!r}：名字只能用字母、数字、._-（写目录时带 / 或以 ~ 开头）")
    d = profile_dir(value, PKG_ROOT)
    if not d.is_dir():
        names = sorted(p.name for p in (PKG_ROOT / "profiles").iterdir() if p.is_dir()) \
            if (PKG_ROOT / "profiles").is_dir() else []
        raise InstallError(f"--profile {args.profile!r} 解析到 {disp(d)}，目录不存在。包里有的 profile："
                           f"{'、'.join(names) or '没有'}；也可以写团队 profile 目录的路径，或 --profile none 去掉")


# ---------------------------------------------------------------- 路由区块（<workspace>/AGENTS.md）


class BlockError(Exception):
    pass


def render_routing(workspace: str, workspace_abs: str, template: Optional[str] = None) -> str:
    """flow/routing.md → 区块正文。模板开头的 HTML 注释（写给维护者的说明）去掉；占位符：
    {{workspace}} 主工作台（config 写法，如 ~/work），{{workspace_abs}} 它的绝对路径。"""
    text = ROUTING_TEMPLATE.read_text() if template is None else template
    text = TEMPLATE_COMMENT_RE.sub("", text, count=1)
    values = {"workspace": workspace, "workspace_abs": workspace_abs}
    unknown = sorted({m.group(1) for m in PLACEHOLDER_RE.finditer(text)} - values.keys())
    if unknown:
        raise BlockError(f"flow/routing.md 里有不认识的占位符：{', '.join(unknown)}")
    body = PLACEHOLDER_RE.sub(lambda m: values[m.group(1)], text).strip()
    if BLOCK_BEGIN_RE.search(body) or BLOCK_END_RE.search(body):
        raise BlockError("flow/routing.md 里不能单独成行地出现区块标记")
    return body


def render_block(workspace: str, workspace_abs: str, template: Optional[str] = None) -> str:
    body = render_routing(workspace, workspace_abs, template)
    return "\n".join([BLOCK_BEGIN, BLOCK_NOTE, "", body, "", BLOCK_END])


def find_block(text: str) -> Optional[tuple[int, int]]:
    """区块的 [起点, 终点)：从 begin 行行首到 end 行行尾（不含换行）。没有标记返回 None，标记不成对报错。"""
    begins, ends = list(BLOCK_BEGIN_RE.finditer(text)), list(BLOCK_END_RE.finditer(text))
    if not begins and not ends:
        return None
    if len(begins) != 1 or len(ends) != 1 or ends[0].start() < begins[0].end():
        raise BlockError(f"标记不成对（begin {len(begins)} 个、end {len(ends)} 个，或顺序反了），先手动修好再重跑")
    return begins[0].start(), ends[0].end()


def merge_block(text: str, block: str) -> tuple[str, str]:
    """把区块放进 AGENTS.md 的内容里。返回 (新内容, "replace" | "append")。区块外的内容一个字节都不动。"""
    span = find_block(text)
    if span is None:
        base = text.rstrip("\n")
        return (base + "\n\n" if base else "") + block + "\n", "append"
    start, end = span
    return text[:start] + block + text[end:], "replace"


def strip_block(text: str) -> str:
    """去掉区块（含标记），区块前后的空行收成一个空行。"""
    span = find_block(text)
    if span is None:
        return text
    start, end = span
    before, after = text[:start].rstrip("\n"), text[end:].lstrip("\n")
    out = before + ("\n\n" if before and after else "") + after
    return out if not out or out.endswith("\n") else out + "\n"


# ---------------------------------------------------------------- 计划项：包、软链、配置


def plan_link(ctx: Ctx, key: str, label: str, dest: Path, target: Path, source: Path,
              by_resolve: bool = False) -> Step:
    """dest 应该是指向 target 的软链；source 是包里的对应内容，用来判断原位置的东西要不要备份。
    by_resolve：软链字面写法不同、但解析后是同一个地方也算对（包目录用）。"""
    tdisp = disp(target)
    if dest.is_symlink():
        pointed = link_points_to(dest)
        good = pointed == Path(os.path.normpath(str(target)))
        if not good and by_resolve and dest.exists() and target.exists():
            good = dest.resolve() == target.resolve()
        if good:
            if ctx.checking and not dest.exists():
                return Step(key, label, disp(dest), f"软链 → {tdisp}，但目标不存在", action=f"重跑 {rerun()}",
                            level="fail")
            return Step(key, label, disp(dest), f"已是软链 → {tdisp}")
        same = dest.exists() and same_content(dest, source)
        state = f"软链指向别处（{os.readlink(dest)}）" + ("，内容和包里相同" if same else "")
    elif dest.exists():
        same = same_content(dest, source)
        kind = "目录" if dest.is_dir() else "文件"
        state = f"实体{kind}，内容" + ("和包里相同" if same else "和包里不同")
    else:
        return Step(key, label, disp(dest), "不存在", action=f"新建软链 → {tdisp}",
                    run=lambda: make_link(dest, target), level="fail")

    def run() -> None:
        relink(dest, target)  # 有备份时原位置已经挪走；内容相同、没有备份时直接换掉

    backup = None if same else backup_target(dest)
    action = f"换成软链 → {tdisp}" + ("" if backup else "（内容相同，不备份）")
    return Step(key, label, disp(dest), state, action=action, run=run, level="fail", fs=dest, backup=backup)


def release_field(name: str) -> Optional[str]:
    """包根 RELEASE.json 里的一个字符串键；清单读不了、没有这个键返回 None。"""
    data, _ = read_json(PKG_ROOT / RELEASE_FILE)
    value = (data or {}).get(name)
    return value if isinstance(value, str) and value else None


def release_commit() -> Optional[str]:
    """这份发布包的提交：包根 RELEASE.json 的 commit。清单读不了、里面没有 commit 返回 None（安装时按包不完整退出，见
    check_package）。"""
    return release_field("commit")


def pkg_commit() -> Optional[str]:
    """这份包的提交，记进安装记录的 installed_commit 和 copy 副本的标记。发布包没有 .git，取 RELEASE.json 的 commit
    （release_commit）：bin/drover 的自动更新拿 installed_commit 和装着那一版的 commit 比，对不上就每次检查都重跑 install。
    别的取包所在 git 仓库的 HEAD（clone_head）。"""
    return release_commit() if is_release_pkg(PKG_ROOT) else clone_head()


def clone_head() -> Optional[str]:
    """包所在 git 仓库（clone 或 worktree）的 HEAD：bin/drover 的 drover_version 在 copy 模式读副本标记里的它（副本没有 .git；
    update 先快进 clone、再重装副本，中间 clone 的 HEAD 比副本新，不能拿 clone 的）。包不是 git 仓库的根目录、git 跑不了返回 None。"""
    try:
        p = subprocess.run(["git", "-C", str(PKG_ROOT), "rev-parse", "--show-toplevel", "HEAD"],
                           capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return None
    out = p.stdout.split()
    return out[1] if p.returncode == 0 and len(out) == 2 and os.path.realpath(out[0]) == str(PKG_ROOT) else None


def copy_package(dest: Path) -> str:
    """把包复制到 dest：先复制到旁边的临时目录，再换上去。标记 .drover-copy 记 source（clone）、commit（clone 当时的 HEAD）。"""
    tmp = dest.with_name(f".{dest.name}.tmp-{TS}")
    if tmp.exists() or tmp.is_symlink():
        remove_path(tmp)
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(PKG_ROOT, tmp, symlinks=True, ignore=lambda d, names: [n for n in names if ignored(n)])
    marker = {"source": str(PKG_ROOT), "commit": pkg_commit(),
              "copied_at": datetime.datetime.now().isoformat(timespec="seconds")}
    (tmp / COPY_MARKER).write_text(json.dumps(marker, ensure_ascii=False) + "\n")
    if dest.exists() or dest.is_symlink():
        remove_path(dest)
    os.rename(tmp, dest)
    return f"复制了 {len(tree_files(dest))} 个文件"


# ~/.drover/pkg 是实体目录、又正好是当前运行的这份包：软链模式下不能把它换成指向自己的软链（那要先删掉正在运行的这一份）。
# 模式 → (现状, 该怎么办)。
PKG_IN_PLACE = {
    "link": ("就是当前运行的这份副本（copy 安装）", "link 模式要从 git clone 里运行 install.py；或者加 --mode copy"),
    "release": ("就是当前运行的这份发布包（解在了安装位置上）",
                f"发布包要解到 {disp(RELEASES_DIR)}/<版本>/ 再跑 python3 {disp(RELEASES_DIR)}/<版本>/install.py"
                "（用安装命令装会放好）"),
}


def left_release_note(ctx: Ctx) -> str:
    """从 git clone 装、~/.drover/pkg 原来指向发布包（改回 git 形态）时这一项的提示：releases/ 不删（已经在跑的看板、watch 还从
    旧目录读文件，和换成发布包时不删 clone 一样）；更新通道没写 main 时，bin/drover 的 update 之后可能把安装再换回发布包——
    换不换由它按当时的情况定，这里不说一定会换。config.json 只读 update_channel 这一个键，读不了当成没写。"""
    note = f"{disp(RELEASES_DIR)} 不再使用，可以删"
    if (ctx.config_existing or {}).get("update_channel") != "main":
        note += (f"；更新通道是默认的 release，之后的更新可能把安装再换回发布包：要留在 git 形态，在 {disp(CONFIG_FILE)} 写 "
                 '"update_channel": "main"')
    return note


def plan_pkg_link(ctx: Ctx, key: str, label: str, dest: Path, in_place: bool) -> Step:
    """link 和 release 模式：~/.drover/pkg 是指向当前这份包（git clone / 解开的发布包）的软链。"""
    if in_place:
        state, action = PKG_IN_PLACE[ctx.mode]
        return Step(key, label, disp(dest), state, action=action, level="fail")
    if ctx.checking and dest.is_symlink() and is_drover_pkg(dest):
        pointed = dest.resolve()
        note = "" if pointed == PKG_ROOT else f"指向的不是当前运行的这份包（{PKG_ROOT}）"
        return Step(key, label, disp(dest), f"已是软链 → {pointed}", note=note)
    if not dest.is_symlink() and (dest / COPY_MARKER).is_file():
        # 从 copy 换过来：旧副本是 drover 自己复制的，直接换掉，不备份。
        return Step(key, label, disp(dest), "drover 复制的旧副本（copy 安装）",
                    action=f"删掉副本，换成软链 → {PKG_ROOT}",
                    run=lambda: relink(dest, PKG_ROOT), level="fail")
    if pkg_swaps_directly(ctx, dest):
        return plan_pkg_swap(ctx, key, label, dest)
    return plan_link(ctx, key, label, dest, PKG_ROOT, PKG_ROOT, by_resolve=True)


def pkg_swaps_directly(ctx: Ctx, dest: Path) -> bool:
    """~/.drover/pkg 是软链、指向的不是当前这份包，而且这次直接换指向、不备份（plan_pkg_swap）：装的是发布包，或者原来指向的
    是发布包。"""
    elsewhere = dest.is_symlink() and not (dest.exists() and dest.resolve() == PKG_ROOT)
    return elsewhere and (ctx.mode == "release" or is_release_pkg(dest))


def plan_pkg_swap(ctx: Ctx, key: str, label: str, dest: Path) -> Step:
    """~/.drover/pkg 这个软链直接换成指向当前这份包，不走 plan_link 的"指向别处、内容不同就备份"：软链是 install 自己建的，
    换掉不丢东西，原来指向的目录不动。两种情形：装的是发布包——每次更新都换一次指向（原来指向 clone、旧版本目录都一样），备份的话
    每次留一个 pkg.bak-*；从 git clone 装、原来指向发布包——改回 git 形态（left_release_note）。"""
    left_release = ctx.mode != "release"
    return Step(key, label, disp(dest), f"软链 → {os.readlink(dest)}" + ("（发布包）" if left_release else ""),
                action=f"换成软链 → {PKG_ROOT}（不备份，原来指向的目录不动）", run=lambda: relink(dest, PKG_ROOT),
                level="fail", note=left_release_note(ctx) if left_release else "")


def plan_pkg(ctx: Ctx) -> Step:
    key, label, dest = "pkg", "包目录", INSTALL_ROOT
    in_place = not dest.is_symlink() and dest.is_dir() and dest.resolve() == PKG_ROOT
    if ctx.mode != "copy":
        return plan_pkg_link(ctx, key, label, dest, in_place)
    if in_place:
        return Step(key, label, disp(dest), "就是当前运行的这份副本")
    note = ""
    if dest.is_symlink():
        same = dest.exists() and same_tree(dest, PKG_ROOT)
        left_release = is_release_pkg(dest)  # 原来装的是发布包（改回 git 形态）：软链是 install 建的，不备份
        state = f"软链 → {os.readlink(dest)}（{'发布包' if left_release else 'link 安装'}）"
        backup, level = (None if same or left_release else backup_target(dest)), "fail"
        note = left_release_note(ctx) if left_release else ""
    elif dest.is_dir():
        marker = (dest / COPY_MARKER).exists()
        same = same_tree(dest, PKG_ROOT)
        if same and marker:
            return Step(key, label, disp(dest), "已是副本，和包内容一致")
        if marker:
            state, backup, level = "旧的 drover 副本，和包内容不同", None, "warn"
        else:
            state = "实体目录，" + ("内容和包相同" if same else "不是 drover 复制的")
            backup, level = (None if same else backup_target(dest)), "fail"
    elif dest.exists():
        state, backup, level = "实体文件", backup_target(dest), "fail"
    else:
        state, backup, level = "不存在", None, "fail"
    action = "复制包内容（排除 .git、__pycache__ 等）" + ("，替换旧副本" if state.startswith("旧的") else "")
    return Step(key, label, disp(dest), state, action=action, run=lambda: copy_package(dest), level=level,
                fs=dest, backup=backup, note=note)


def plan_config(ctx: Ctx) -> Step:
    key, label, path = "config", "本机配置", CONFIG_FILE
    if not ctx.workspace:  # 只有 --check 会走到这里：install 之前已经问过主工作台，或者按缺参数退出了
        state = ctx.config_error or ("不存在" if ctx.config_existing is None else "没有 workspace（主工作台）")
        return Step(key, label, disp(path), state, action=f"运行 {rerun('--workspace <目录>')}指定主工作台", level="fail")
    if ctx.config_error:
        if not ctx.config_update:
            return Step(key, label, disp(path), ctx.config_error,
                        action="不动：先修好这个文件，或显式传 --workspace / --repo-dir 重写", level="fail")
        data = {"workspace": ctx.workspace, "repo_dirs": ctx.repo_dirs}
        if ctx.profile:
            data["profile"] = ctx.profile
        if "oncall" in ctx.config_update:
            data["oncall"] = ctx.config_update["oncall"]
        return Step(key, label, disp(path), ctx.config_error, action=f"重写成 {json.dumps(data, ensure_ascii=False)}",
                    run=lambda: write_json(path, data), level="fail", fs=path, backup=backup_target(path),
                    backup_how="copy")
    existing = ctx.config_existing
    if existing is None:
        data = dict(ctx.config_update)
        return Step(key, label, disp(path), "不存在", action=f"写入 {json.dumps(data, ensure_ascii=False)}",
                    run=lambda: write_json(path, data), level="fail")
    desired = dict(existing)
    desired.update(ctx.config_update)
    if "profile" in ctx.config_update and ctx.config_update["profile"] is None:
        desired.pop("profile", None)  # --profile none：去掉这个键
    keys = ["workspace", "repo_dirs"] + [k for k in ("profile", "oncall") if k in desired]
    shown = json.dumps({k: desired.get(k) for k in keys}, ensure_ascii=False)
    if desired == existing:
        return Step(key, label, disp(path), f"已有 {shown}（不覆盖）")
    removed = "，去掉 profile" if "profile" in existing and "profile" not in desired else ""
    return Step(key, label, disp(path), "已有，和这次显式传的参数不同",
                action=f"改成 {shown}{removed}（只改显式传的键）", run=lambda: write_json(path, desired), level="fail",
                fs=path, backup=backup_target(path), backup_how="copy")


def installed_pkg_root() -> Path:
    """装好的 bin/drover 算出的包根（它按名字解析 profile 时用的就是这个）；还没装时用这份包。"""
    return BIN_LINK.resolve().parent.parent if BIN_LINK.exists() else PKG_ROOT


def plan_profile(ctx: Ctx) -> Step:
    """团队 profile（config 的 profile 键）能不能解析到目录。解析不到时 drover playbook 报错、
    团队规则（迁移流程、编码规范）会丢，算没装对。安装时按这份包解析，--check 按装好的包解析。"""
    key, label = "profile", "团队 profile"
    if not ctx.profile:
        return Step(key, label, disp(CONFIG_FILE), "没配置 profile（只用包默认规则；要用团队规则时传 --profile <名字|目录>）")
    d = profile_dir(ctx.profile, installed_pkg_root() if ctx.checking else PKG_ROOT)
    if d.is_dir():
        return Step(key, label, disp(d), f"profile={ctx.profile}，目录在")
    return Step(key, label, disp(d),
                f"profile={ctx.profile}，目录不存在：drover playbook 会报错，团队规则（迁移流程、编码规范）读不到",
                action=f"运行 {rerun('--profile <名字|目录>')}改成存在的（写 --profile none 是去掉）", level="fail")


# ---------------------------------------------------------------- 计划项：依赖（herdr、claude / codex 命令）


def shell_dir(d: Path) -> str:
    """写进 export PATH=… 的写法：HOME 下的写成 $HOME/…。"""
    s, h = str(d), str(HOME)
    return "$HOME" + s[len(h):] if s.startswith(h + os.sep) else s


def path_note(d: Path, name: str = "herdr") -> str:
    """--check 里 herdr / 宿主命令行不在 PATH 上时的提示：drover 已经加进 shell 配置的，说开一个新终端就好。"""
    rc = rc_with_path(d)
    if rc:
        return f"{name} 装在 {disp(d)}：drover 已把这个目录加进 {disp(rc)}，这个终端还没生效，开一个新终端就好"
    return (f"{name} 装在 {disp(d)}，这个目录不在 PATH 里：drover 按名字调用 {name}，不在 PATH 里会报找不到。"
            f"运行 {rerun('--install-deps')}会替你往 shell 配置里加；也可以自己把 "
            f"export PATH=\"{shell_dir(d)}:$PATH\" 加进 ~/.zshrc（bash 用 ~/.bashrc），开一个新终端再运行 {START_CMD}")


def off_path_step(key: str, label: str, exe: Path) -> Step:
    """herdr / 宿主命令行装了、但目录不在 PATH 上：PATH 怎么办统一由 PATH_STEP_LABEL 那一项说。"""
    return Step(key, label, disp(exe), f"已装，但 {disp(exe.parent)} 不在 PATH 里", level="warn",
                note=f"{disp(exe.parent)} 不在 PATH 里：见\"{PATH_STEP_LABEL}\"那一项")


def plan_own_herdr(key: str, label: str) -> Optional[Step]:
    """自己装的 herdr（own_herdr：PATH 上的、官方安装目录里的）：有就是这一项，没有返回 None。"""
    own = own_herdr()
    if not own:
        return None
    if own.on_path:
        return Step(key, label, disp(own.path), with_desktop_note("已装", True))
    step = off_path_step(key, label, own.path)
    step.state = with_desktop_note(step.state, True)
    return step


def plan_official_herdr(ctx: Ctx, key: str, label: str) -> Step:
    """哪里都没有 herdr（git 形态）：按 ctx.deps_mode 决定官方安装脚本直接装、先问一句、还是只给命令；装失败算这一项失败
    （退出码 1，其余照装）。"""
    cmd = herdr_install_cmd()
    alt = f"或者 {HERDR_BREW_CMD}，见 {HERDR_INSTALL_DOCS}"
    target = herdr_fallback_dirs()[0] / "herdr"
    step = Step(key, label, disp(target), with_desktop_note("没装（PATH 和官方安装目录里都没有）", False), level="fail",
                note=f"缺 herdr：官方安装命令 {cmd}（{alt}）；装好后重跑 install")
    blocker = script_blocker(HERDR_INSTALLER_ENV)
    if blocker:
        step.action, step.note = f"{blocker}，{alt}", ""
        return step
    step = plan_dep(ctx, step, "herdr", cmd, disp(target), f"脚本不改 shell 配置（{PATH_BY_DROVER}）",
                    lambda: install_herdr(ctx))
    ctx.herdr_planned = step.run is not None
    return step


def plan_herdr(ctx: Ctx) -> Step:
    """herdr 是必需依赖，按找它的顺序（herdr_bin）一档一档看：自己装了的用自己的（plan_own_herdr）；没有时发布包用自带的那份
    （plan_bundled_herdr），git 形态软链 HERDR_LINK 在就用它（只认不核对）；都没有走官方安装脚本（plan_official_herdr）。
    机器上有桌面版 Herdr 时在"现状"里接一句说明（不进提示：提示每次重跑、每次 drover update 都会带出来）。"""
    key, label = "herdr", "herdr 命令"
    own = plan_own_herdr(key, label)
    if own:
        return own
    if is_release_pkg(PKG_ROOT):
        return plan_bundled_herdr(ctx, key, label)
    if bundled_herdr():
        return Step(key, label, disp(HERDR_LINK),
                    with_desktop_note(f"已装（drover 自带的那份，→ {disp(HERDR_LINK.resolve())}）", True))
    return plan_official_herdr(ctx, key, label)


def host_cli_dir(host: str) -> Path:
    """宿主命令行的官方安装目录：都是 ~/.local/bin（Codex 设了 CODEX_INSTALL_DIR 时用它）。"""
    custom = os.environ.get("CODEX_INSTALL_DIR") if host == "codex" else None
    return Path(os.path.expanduser(custom)) if custom else HOME / ".local" / "bin"


def host_cli_off_path(host: str) -> Optional[Path]:
    """PATH 里没有、但官方安装目录里有时，返回那个可执行文件（刚装完、PATH 没刷新）。"""
    exe = host_cli_dir(host) / host
    return exe if not shutil.which(host) and is_exe(exe) else None


def codex_profile_change(ctx: Ctx) -> str:
    """Codex 安装脚本会不会改 shell 配置、改哪个文件。它的 add_to_path 看脚本进程的 $PATH 里有没有安装目录，有就不改
    （install.sh 第 602–607 行）；没有就往 profile 追加，macOS 的 zsh 是 ~/.zprofile、bash 是 ~/.bash_profile，Linux 的 zsh 是
    ~/.zshrc、bash 是 ~/.bashrc，其他 ~/.profile（pick_profile 第 576–596 行）。drover 会在同一次同意里先加 PATH 时，跑它的时候
    目录已经在 PATH 里了（run_dep），它就不改。"""
    d = host_cli_dir("codex")
    if str(d) in os.environ.get("PATH", "").split(os.pathsep):
        return f"不改 shell 配置（{disp(d)} 已在 PATH 里）"
    if ctx.deps_mode != "no" and shell_rc() is not None:
        return (f"脚本不改 shell 配置：drover 先把 {disp(d)} 加进 PATH，跑脚本时它已在 PATH 里，脚本就不再往 profile 加"
                "它自己那段")
    shell = os.path.basename(os.environ.get("SHELL", ""))
    names = {("zsh", True): ".zprofile", ("bash", True): ".bash_profile", ("zsh", False): ".zshrc",
             ("bash", False): ".bashrc"}
    profile = HOME / names.get((shell, platform.system() == "Darwin"), ".profile")
    return f"会往 {disp(profile)} 末尾追加一段带标记的 PATH（脚本没有关掉它的开关）"


def host_install_cmd(host: str) -> str:
    info = AGENT_INSTALL[host]
    return os.environ.get(info["installer_env"]) or info["cmd"]


def install_host_cli(ctx: Ctx, host: str) -> str:
    """装选定宿主的命令行（官方安装脚本）。装不上只记警告：不挡 drover 本身，装好它之后不用重跑 install。登录留给用户。"""
    info = AGENT_INSTALL[host]
    try:
        tail = run_dep(ctx, host_install_cmd(host), info["env"])
        exe = shutil.which(host) or host_cli_off_path(host)
        if not exe:
            raise RuntimeError(f"安装命令跑完了，但找不到 {host}（看过 PATH 和 {disp(host_cli_dir(host))}）：{tail[:300]}")
    except RuntimeError as exc:
        raise StepWarning(f"{info['name']} 没装上：{exc}。drover 的入口照样装好了，装好 {host} 之后不用重跑 install")
    ctx.deps_installed[host] = str(exe)
    on_path = shutil.which(host) or exe.parent in ctx.path_dirs
    return (f"装好了：{disp(exe)}" + ("" if on_path else "（这个目录不在 PATH 里，见汇总里的提示）")
            + f"；登录要你自己来：{info['login']}")


def plan_host_cli(ctx: Ctx, host: str) -> Step:
    """选定宿主的命令行：没有时和 herdr 共用一次同意，用官方安装脚本装；装不上、不让装都只提示，drover 的入口照样装。"""
    info = AGENT_INSTALL[host]
    key, label = f"{host}-cli", f"{info['name']} 命令"
    found = shutil.which(host)
    if found:
        return Step(key, label, disp(found), "已装")
    off = host_cli_off_path(host)
    if off:
        return off_path_step(key, label, off)
    target = host_cli_dir(host) / host
    step = Step(key, label, disp(target), "没装（PATH 和官方安装目录里都没有）", level="warn",
                note=f"没找到 {host} 命令：官方安装 {info['cmd']}（或 {info['alt']}，见 {info['docs']}）；"
                     f"drover 的入口照样装，装好它之后不用重跑 install；{info['login']}")
    blocker = script_blocker(info["installer_env"])
    if blocker:
        step.action = f"只提示：{blocker}"
        return step
    if host == "claude":
        where, profile = f"{disp(target)}（程序在 ~/.local/share/claude）", f"脚本不改 shell 配置（{PATH_BY_DROVER}）"
    else:
        where, profile = f"{disp(target)}（程序在 {disp(CODEX_HOME / 'packages' / 'standalone')}）", codex_profile_change(ctx)
    return plan_dep(ctx, step, info["name"], host_install_cmd(host), where, profile, lambda: install_host_cli(ctx, host))


# ---------------------------------------------------------------- 计划项：把命令所在的目录加进 PATH（shell 配置）


def shell_rc() -> Optional[Path]:
    """往哪个 shell 启动文件加 PATH：要让"新开的终端"和"herdr 的 pane"两边都读得到。
    - herdr 的 pane：shell 是 [terminal] default_shell，没配就是 $SHELL（herdr v0.9.5 src/pane.rs 第 1826–1847 行）；
      shell_mode 默认 auto（docs config-reference.json terminal.shell_mode），auto 在 macOS 上起 login shell、其他 Unix 上起
      非 login 的交互 shell（pane.rs 第 2023–2032 行；login 走 portable-pty 的 new_default_prog，argv0 前面加 "-"，
      pane.rs 第 2132–2137 行、vendor/portable-pty/src/cmdbuilder.rs 第 562–568 行）。
    - 新开的终端：macOS 的终端 App 起 login shell（code.claude.com/docs/en/troubleshoot-install："Terminal on macOS starts
      Bash as a login shell"），Linux 的桌面终端一般起非 login 的交互 shell。
    zsh：交互 shell 不管 login 与否都读 $ZDOTDIR/.zshrc（没设 ZDOTDIR 就是 ~，zsh 手册 5.1 Startup/Shutdown Files）→ 写它，
    两边都读得到。bash：login 只读 ~/.bash_profile、~/.bash_login、~/.profile 里第一个存在的，非 login 的交互 shell 只读
    ~/.bashrc（bash 手册 6.2 Bash Startup Files）→ macOS 两边都是 login，写 login 的那个；Linux 两边都是非 login，写 ~/.bashrc。
    其他 shell（fish 等）认不出启动文件，返回 None，只提示。"""
    shell = os.path.basename(os.environ.get("SHELL", ""))
    if shell == "zsh":
        return Path(os.path.expanduser(os.environ.get("ZDOTDIR") or str(HOME))) / ".zshrc"
    if shell != "bash":
        return None
    if platform.system() != "Darwin":
        return HOME / ".bashrc"
    return next((HOME / n for n in (".bash_profile", ".bash_login", ".profile") if (HOME / n).exists()),
                HOME / ".bash_profile")


def path_export(d: Path) -> str:
    """把目录 d 加进 PATH 的那一句。自带 herdr 的目录加在末尾：以后自己装了 herdr，按名字敲到的是自己那份（和 herdr_bin 的
    顺序一致）；别的目录加在最前。加在哪头只在这里定。"""
    s = shell_dir(d)
    return f'export PATH="$PATH:{s}"' if d == HERDR_LINK.parent else f'export PATH="{s}:$PATH"'


def path_block(dirs: list) -> str:
    """shell 配置里 drover 那一段：每个目录一行，已在 PATH 里就不加（同一个文件被 source 两次也不会叠加）。sh / bash / zsh 都认。"""
    lines = [PATH_BLOCK_BEGIN, PATH_BLOCK_NOTE]
    for d in dirs:
        lines.append(f'case ":$PATH:" in *":{shell_dir(d)}:"*) ;; *) {path_export(d)} ;; esac')
    return "\n".join(lines + [PATH_BLOCK_END])


def rc_block_span(text: str, marks: tuple) -> Optional[tuple]:
    """shell 配置里 drover 的一段（marks 是上下两行标记：PATH_MARKS、CODEX_MARKS）的 [起点, 终点)：从开始标记到结束标记那一行
    的换行（含）。没有返回 None。"""
    begin, end_mark = marks
    start = text.find(begin)
    end = text.find(end_mark, start) if start >= 0 else -1
    if start < 0 or end < 0:
        return None
    end += len(end_mark)
    return start, end + 1 if text[end:end + 1] == "\n" else end


def merge_rc_block(text: str, block: str, marks: tuple) -> str:
    """已有 drover 的这一段就原地整段换掉；没有就空一行追加到末尾。其余内容一个字节都不动。"""
    span = rc_block_span(text, marks)
    if span:
        return text[:span[0]] + block + "\n" + text[span[1]:]
    return text + ("" if not text else "\n" if text.endswith("\n") else "\n\n") + block + "\n"


def strip_rc_block(text: str, marks: tuple) -> str:
    """去掉 drover 的这一段和追加时空出来的那一行：追加前的内容原样还回来。"""
    span = rc_block_span(text, marks)
    if span is None:
        return text
    before = text[:span[0]]
    return (before[:-1] if before.endswith("\n\n") else before) + text[span[1]:]


# path_export 的两种写法（目录在 $PATH 前面或后面），目录都在同一组里
PATH_LINE_RE = re.compile(r'export PATH="(?:\$PATH:)?((?:\$HOME)?[^"$:]+)(?::\$PATH)?"')


def block_dirs(text: str) -> list:
    """shell 配置里 drover 那一段已经管着的目录（$HOME/… 换回绝对路径）。"""
    span = rc_block_span(text, PATH_MARKS)
    if span is None:
        return []
    return [Path(str(HOME) + m.group(1)[len("$HOME"):] if m.group(1).startswith("$HOME") else m.group(1))
            for m in PATH_LINE_RE.finditer(text[span[0]:span[1]])]


def rc_with_path(d: Path) -> Optional[Path]:
    """drover 已经把 d 加进 shell 配置（那一段在、管着 d）时返回那个文件。"""
    rc = shell_rc()
    try:
        text = rc.read_text() if rc and rc.is_file() else ""
    except OSError:
        return None
    return rc if d in block_dirs(text) else None


def off_path(dirs: list) -> list:
    """dirs 里不在这个进程的 PATH 上的（去重，按出现顺序）。"""
    on_path = os.environ.get("PATH", "").split(os.pathsep)
    return [d for d in dict.fromkeys(dirs) if str(d) not in on_path]


def dep_candidates(ctx: Ctx) -> list:
    """要看目录在不在 PATH 上的外部依赖：(命令, 装了但不在 PATH 上的那个文件, 官方安装脚本会装到哪)。herdr、选定宿主的
    命令行；用自带的那份 herdr 时没有东西往官方安装目录里装，herdr 不算（它的目录见 own_dirs）。"""
    herdr = [] if bundled_in_use() else [("herdr", herdr_off_path(), herdr_fallback_dirs()[0] / "herdr")]
    return [*herdr, *[(h, host_cli_off_path(h), host_cli_dir(h) / h) for h in ctx.hosts]]


def dep_dirs_needed(ctx: Ctx) -> list:
    """装依赖的目录里要加进 PATH 的：herdr、选定宿主的命令行要装进去的（还没装，不管这次是 drover 装还是你照提示自己装），
    或者已经装在里面、但不在 PATH 里的。"""
    found = []
    for name, off, target in dep_candidates(ctx):
        if off or not shutil.which(name):
            found.append((off or target).parent)
    return off_path(found)


def own_dirs() -> dict:
    """drover 自己的目录 → (在里面的命令怎么敲, 完整写法)：入口目录，用自带的那份 herdr 时还有它的软链所在的目录。它们不在
    PATH 上只影响能不能按名字敲（drover 自己按完整路径找得到），不算警告，见 PATH_STEP_LABEL 上面的说明。"""
    herdr = {HERDR_LINK.parent: ("herdr", disp(HERDR_LINK))} if bundled_in_use() else {}
    return {**herdr, BIN_DIR: (START_SHORT, START_CMD)}


def read_if_exists(path: Path) -> str:
    """文件内容；不存在是空串（读不了照样抛 OSError）。"""
    return path.read_text() if path.exists() else ""


def backup_if_exists(path: Path) -> Optional[Path]:
    """改之前要不要备份：文件在才备份，备份到哪（backup_target）。"""
    return backup_target(path) if path.exists() else None


def write_rc_block(ctx: Ctx, rc: Path, block: str, marks: tuple, manual: str) -> None:
    """把 drover 的一段写进 rc（已有就原地换；先备份由 run_step 做）。按写的那一刻的内容合并：同一次运行里 PATH 和 codex
    两段先后写同一个文件，后写的不会冲掉先写的。没同意、写不成只记警告（manual：自己怎么补）。"""
    if not deps_allowed(ctx):
        raise StepWarning(f"你选了不加。{manual}")
    existed = rc.exists()
    try:
        text = read_if_exists(rc)
        rc.parent.mkdir(parents=True, exist_ok=True)
        rc.write_text(merge_rc_block(text, block, marks))
    except OSError as exc:
        raise StepWarning(f"没写成 {disp(rc)}：{exc}。{manual}")
    if not existed:
        ctx.created.append(str(rc))


def add_path_block(ctx: Ctx, rc: Path, dirs: list, manual: str) -> str:
    """把 drover 那一段写进 rc，之后这次运行里的安装命令 PATH 里也带上这些目录（run_dep）。"""
    write_rc_block(ctx, rc, path_block(dirs), PATH_MARKS, manual)
    ctx.path_block, ctx.path_dirs = str(rc), list(dirs)
    return f"加好了：{disp(rc)}（新开的终端、herdr 的 pane 里就有 {'、'.join(disp(d) for d in dirs)}）"


def path_state(deps: list, own: list) -> tuple:
    """PATH 那一项的 (现状, 为什么要加)。deps 是装依赖的目录里不在 PATH 上的，own 是 drover 自己的目录（own_dirs）里不在
    PATH 上的（见 PATH_STEP_LABEL 上面的说明：两种目录缺了后果不一样）。"""
    names = own_dirs()
    own_why = "。".join(f"{disp(d)} 不在 PATH 里：不影响使用，只是 {names[d][0]} 要敲完整路径 {names[d][1]}" for d in own)
    if not deps:
        return own_why, own_why
    shown = "、".join(disp(d) for d in deps)
    why = f"{shown} 不在 PATH 里：新开的终端里找不到 herdr、claude / codex，drover 在 Herdr 里按名字调用它们也会报找不到"
    return ("、".join(disp(d) for d in [*deps, *own]) + " 不在 PATH 里", "。".join([why, own_why] if own else [why]))


def path_ask(deps: list, own: list, detail: str) -> list:
    """交互终端里这次要问的只有 shell 配置时，PATH 那一段在提问里的几行（deps_question）：这一问不装东西，照实说往哪个文件加
    什么（detail）、加了以后怎样、不加会怎样。deps、own 同 path_state：两种目录不加的后果不一样。"""
    names = own_dirs()
    gain = [*(["找得到 herdr、claude / codex"] if deps else []),
            *([f"能直接敲 {'、'.join(names[d][0] for d in own)}"] if own else [])]
    skip = ("drover 在 Herdr 里按名字调用 herdr、claude / codex 会报找不到，得自己把目录加进 PATH" if deps
            else "也能用，" + "、".join(f"{names[d][0]} 敲完整路径 {names[d][1]}" for d in own))
    return [detail, f"  加了以后：新开的终端里{'、'.join(gain)}", f"  不加：{skip}"]


def plan_shell_path(ctx: Ctx) -> Step:
    """命令所在的目录不在 PATH 里（装依赖的目录、drover 自己的目录，见 PATH_STEP_LABEL 上面的说明）：和装依赖共用一次
    同意，往 shell 启动文件末尾加 drover 那一段（改之前备份）。没同意、非交互、认不出 shell 时只提示。已经加过（PATH 还没
    刷新）的不重复写。只缺 drover 自己的目录时不算警告、不带提示（level ok、note 空）：非交互重跑不多出提示。"""
    key, label = "shell-path", PATH_STEP_LABEL
    deps = dep_dirs_needed(ctx)
    own = off_path(list(own_dirs()))
    dirs = list(dict.fromkeys([*deps, *own]))
    if not dirs:
        return Step(key, label, "PATH", "不用加（herdr、claude / codex、drover 所在的目录都在 PATH 里）")
    shown = "、".join(disp(d) for d in dirs)
    exports = "、".join(path_export(d) for d in dirs)
    state, why = path_state(deps, own)
    manual = f"{why}。要自己加：把 {exports} 加进 shell 的启动文件，开一个新终端"
    level, note = ("warn", manual) if deps else ("ok", "")
    rc = shell_rc()
    if rc is None:
        return Step(key, label, "PATH", state, level=level, note=note,
                    action=f"只提示：认不出你的 shell（SHELL={os.environ.get('SHELL') or '没设'}）读哪个启动文件")
    try:
        current = read_if_exists(rc)
    except OSError as exc:
        return Step(key, label, disp(rc), f"读不了：{exc}", level=level, note=note, action="只提示")
    have = block_dirs(current)
    if all(d in have for d in dirs):
        ctx.path_dirs = have
        return Step(key, label, disp(rc), f"drover 加过这一段（{shown}），这个终端还没生效，开一个新终端就好")
    want = have + [d for d in dirs if d not in have]  # 以前那一段管的目录留着，只补新的
    block = path_block(want)
    detail = (f"往 {disp(rc)} 末尾加一段带 drover 标记的 PATH，这几行：{' ⏎ '.join(block.splitlines())}"
              "（目录已在 PATH 里就不加；--uninstall 会删掉这一段）")
    step = Step(key, label, disp(rc), state, level=level, note=note, fs=rc,
                backup=backup_if_exists(rc), backup_how="copy")
    ctx.edit_asks[key] = path_ask(deps, own, detail)
    return plan_with_consent(
        ctx, step, f"PATH：{detail}",
        f"没自动加（不是交互终端，也没加 --install-deps）：运行 {rerun('--install-deps')}会{detail}",
        (f"直接加（--install-deps）：{detail}", f"加之前问你一句（和要装的几样一起问），同意就加：{detail}"),
        lambda: add_path_block(ctx, rc, want, manual))


def codex_block() -> str:
    """shell 配置里 codex 函数那一段（说明见 CODEX_STEP_LABEL 上面）。bash、zsh 都认。"""
    return "\n".join([CODEX_BLOCK_BEGIN, CODEX_BLOCK_NOTE, CODEX_BLOCK_BODY, CODEX_BLOCK_END])


def codex_shell_fix() -> str:
    """codex 函数那一段没加时的后果和修法（--check、非交互的提示都是它）。修法带 --host codex：不带时按本机自动判断宿主，有
    ~/.claude 的机器会被多装一套 Claude Code 的（pick_hosts）；带了只计划 codex 那几项，记录里原有的宿主照样留着。"""
    return (f"{CODEX_SHELL_WHY}。修法：在终端里运行 {rerun('--host codex')}，同意加这一段，再开新终端（Herdr 里已经开着的窗口"
            "也要新开）；不想改 shell 配置的话，在 Herdr 窗口里手敲时自己带 --no-daemon")


def plan_codex_shell(ctx: Ctx) -> Step:
    """选了 codex 宿主：往 shell 启动文件（shell_rc，和 PATH 那一段同一个）末尾加 codex 函数那一段，和装依赖共用一次同意、
    改前备份；没同意、非交互只提示（警告，--check 里是提示项）。已有、内容是这一版的算装好；旧版和没有一样。认不出的 shell
    只提示怎么手敲，不算警告：drover 这边修不了，不该每次 update、--check 都报。"""
    key, label = "codex-shell", CODEX_STEP_LABEL
    rc = shell_rc()
    if rc is None:
        return Step(key, label, "shell 配置", f"认不出你的 shell（SHELL={os.environ.get('SHELL') or '没设'}）读哪个启动文件",
                    action="只提示", note="drover 没法替你加：在 Herdr 窗口里手敲 codex 开主会话时自己带 --no-daemon"
                                          "（codex --no-daemon、codex --no-daemon resume <id>）")
    manual = codex_shell_fix()
    try:
        current = read_if_exists(rc)
    except OSError as exc:
        return Step(key, label, disp(rc), f"读不了：{exc}", level="warn", note=manual, action="只提示")
    block = codex_block()
    span = rc_block_span(current, CODEX_MARKS)
    if span and current[span[0]:span[1]].rstrip("\n") == block:
        ctx.codex_block = str(rc)
        return Step(key, label, disp(rc), "加好了（新开的 Herdr 窗口里生效）")
    marks = f"{CODEX_BLOCK_BEGIN} 到 {CODEX_BLOCK_END}"
    if span:
        state, detail = ("drover 加的这一段是旧版本", f"把 {disp(rc)} 里 drover 加的 codex 函数换成这一版（{marks}，其余内容不动）："
                         f"{CODEX_BLOCK_WHAT}")
    else:
        state, detail = "没加", f"往 {disp(rc)} 末尾加一段带 drover 标记的 codex 函数（{marks}）：{CODEX_BLOCK_WHAT}"
    detail += "；--uninstall 会删掉这一段"
    step = Step(key, label, disp(rc), state, level="warn", note=manual, fs=rc, backup=backup_if_exists(rc), backup_how="copy")
    ctx.edit_asks[key] = [detail, "  加了以后：新开的 Herdr 窗口里手敲 codex 就能当主会话",
                          f"  不加：{CODEX_SHELL_WHY}，得自己敲 codex --no-daemon"]
    return plan_with_consent(
        ctx, step, f"codex 函数：{detail}", f"没自动加（不是交互终端，也没加 --install-deps）：只提示。会做的是{detail}",
        (f"直接加（--install-deps）：{detail}", f"加之前问你一句（和要装的几样一起问），同意就加：{detail}"),
        lambda: add_codex_block(ctx, rc, block, manual))


def add_codex_block(ctx: Ctx, rc: Path, block: str, manual: str) -> str:
    write_rc_block(ctx, rc, block, CODEX_MARKS, manual)
    ctx.codex_block = str(rc)
    return f"加好了：{disp(rc)}（新开的 Herdr 窗口里生效，已经开着的窗口要新开一个）"


def plan_deps(ctx: Ctx) -> list:
    """依赖那几项：加 PATH 排在最前面（后面的安装命令就带上它），再 herdr、选定宿主的命令行；一次同意里列的顺序也是这样。"""
    return [plan_shell_path(ctx), plan_herdr(ctx), *[plan_host_cli(ctx, h) for h in ctx.hosts]]


# ---------------------------------------------------------------- 计划项：Claude Code


def write_herdr_skill(ctx: Ctx, path: Path) -> str:
    text = herdr_skill_text()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    ctx.created.append(str(path))
    return f"写了 {len(text.splitlines())} 行"


def plan_claude_herdr_skill(ctx: Ctx) -> Step:
    key, label, path = "claude-herdr-skill", "Claude Code 的 herdr 技能", CLAUDE_HERDR_SKILL
    if path.exists():
        return Step(key, label, disp(path), "已有（不覆盖）")
    state = "坏软链" if path.is_symlink() else "不存在"
    if not herdr_bin() and not ctx.herdr_planned:
        return Step(key, label, disp(path), state, action=f"用 herdr --skill 的输出写一份：但 herdr 没装，装好后重跑 {rerun()}",
                    level="fail")
    action = "用 herdr --skill 的输出写一份" if herdr_bin() else "装好 herdr 后，用 herdr --skill 的输出写一份"
    return Step(key, label, disp(path), state, action=action,
                run=lambda: write_herdr_skill(ctx, path), level="fail", fs=path,
                backup=backup_target(path) if path.is_symlink() else None)


def plan_rules(ctx: Ctx, key: str, label: str, path: Path, rules: list, retired: tuple = ()) -> Step:
    """permissions.allow 里只追加缺的规则，不重排已有内容，JSON 其他键原样保留；retired 是 drover 以前加的、现在换掉的规则，
    在就删掉。改之前先备份。"""
    data, err = read_json(path)
    if err:
        return Step(key, label, disp(path), err, action=f"不动：先修好这个文件再重跑 {rerun()}", level="fail")
    perms = (data or {}).get("permissions", {})
    allow = perms.get("allow", []) if isinstance(perms, dict) else None
    if not isinstance(allow, list):
        return Step(key, label, disp(path), "permissions / permissions.allow 不是预期的类型", action="不动：先手动修好",
                    level="fail")
    _, stale, missing = split_rules(allow, rules, retired)
    if not missing + stale:
        return Step(key, label, disp(path), f"{len(rules)} 条规则都在")
    state, action = rules_todo(len(rules), missing, stale)
    return Step(key, label, disp(path), "不存在" if data is None else state, action=action,
                run=lambda: write_rules(ctx, path, rules, retired), level="fail",
                fs=path, backup=backup_target(path) if data is not None else None, backup_how="copy")


def split_rules(allow: list, rules: list, retired: tuple) -> tuple[list, list, list]:
    """(留下的, 要删的旧规则, 要加的)：allow 里 retired 的删掉、别的原样不重排，rules 里缺的加在后面。计划和执行共用。"""
    kept = [r for r in allow if r not in retired]
    return kept, [r for r in allow if r in retired], [r for r in rules if r not in kept]


def rules_todo(total: int, missing: list, stale: list) -> tuple[str, str]:
    """plan_rules 的现状和动作：缺几条、追加哪些；有换下来的旧规则时再加一段删哪些。"""
    state = [f"缺 {len(missing)} 条（共 {total} 条）"] if missing else []
    action = ["追加：" + "、".join(missing)] if missing else []
    if stale:
        state.append(f"有换下来的旧规则 {len(stale)} 条")
        action.append("删掉换下来的旧规则：" + "、".join(stale))
    return "，".join(state), "；".join(action)


def write_rules(ctx: Ctx, path: Path, rules: list, retired: tuple) -> str:
    """plan_rules 那一项的执行：重读文件（计划之后可能被别的项改过），删掉换下来的旧规则、追加缺的，记进 ctx。"""
    cur, cur_err = read_json(path)
    if cur_err:
        raise RuntimeError(cur_err)
    data = {} if cur is None else cur
    perms = data.setdefault("permissions", {})
    kept, dropped, added = split_rules(perms.setdefault("allow", []), rules, retired)
    perms["allow"] = kept + added
    write_json(path, data)
    note_rules(ctx.added_rules, path, added)
    note_rules(ctx.dropped_rules, path, dropped)
    if cur is None:
        ctx.created.append(str(path))
    return f"加了 {len(added)} 条" + (f"，删了换下来的旧规则 {len(dropped)} 条" if dropped else "")


def note_rules(record: dict, path: Path, rules: list) -> None:
    """往 ctx.added_rules / dropped_rules 里记一笔；没有就不记（空列表会让安装记录多出一个空键、白白重写一次）。"""
    if rules:
        record.setdefault(str(path), []).extend(rules)


@dataclass
class HookSpec:
    """drover 往 ~/.claude/settings.json 加的一项 hook：hooks.<event> 里一组 {matcher, hooks: [{type, command, timeout}]}。
    命令一律是 python3 -I <装好的包里的脚本> [参数] || true：指向 ~/.drover/pkg（link / copy 下路径都不变），
    带 || true：脚本不在时（包删了、clone 切到了没有它的版本）python3 的退出码是 2，Claude Code 会把 2 当成"拦下"，
    PreToolUse 那项就会挡住所有 Bash；脚本自己出错也一律放行。-I：不读 PYTHONPATH 和用户 site-packages。"""
    key: str
    label: str
    event: str
    matcher: Optional[str]   # None：这一组不写 matcher（这个事件的所有情况都跑）
    script: Path             # 命令里跑的、装好的包里的文件（--check 要它在）
    args: str                # 跟在脚本后面的参数
    marker: str              # 命令里有它就认作 drover 加的（路径变了的旧项靠它认出来）
    timeout: int

    def command(self) -> str:
        return f"python3 -I {shlex.quote(str(self.script))}{' ' + self.args if self.args else ''} || true"

    def entry(self) -> dict:
        return {"type": "command", "command": self.command(), "timeout": self.timeout}

    def where(self) -> str:
        return f"{self.event}" + (f" / matcher {self.matcher}" if self.matcher else "（不设 matcher）")


CD_GIT_HOOK = HookSpec("claude-hook", "Claude Code 的 cd+git 拦截 hook", HOOK_EVENT, HOOK_MATCHER, HOOK_SCRIPT, "",
                       HOOK_SCRIPT_REL.name, HOOK_TIMEOUT)
SESSION_HOOK = HookSpec("claude-session-hook", "Claude Code 的主会话登记 hook（SessionStart）", SESSION_HOOK_EVENT, None,
                        BIN_TARGET, SESSION_HOOK_ARGS, SESSION_HOOK_ARGS, SESSION_HOOK_TIMEOUT)
PROMPT_HOOK = HookSpec("claude-prompt-hook", "Claude Code 的主会话读新规则 hook（UserPromptSubmit）", PROMPT_HOOK_EVENT, None,
                       BIN_TARGET, PROMPT_HOOK_ARGS, PROMPT_HOOK_ARGS, PROMPT_HOOK_TIMEOUT)


def hook_command() -> str:
    """cd+git 拦截 hook 的命令（--help 里和测试照着写的那一条）。"""
    return CD_GIT_HOOK.command()


def event_groups(data: dict, event: str) -> tuple[Optional[list], Optional[str]]:
    """settings 里 hooks.<event> 的各个 matcher 组（没有就是空列表），类型不对时返回错误。"""
    hooks = data.get("hooks", {})
    if not isinstance(hooks, dict):
        return None, "hooks 不是 JSON 对象"
    groups = hooks.get(event, [])
    if not isinstance(groups, list):
        return None, f"hooks.{event} 不是数组"
    return groups, None


def iter_hooks(groups: list):
    """(matcher 组, 组里的一项 hook)，跳过形状不对的。"""
    for g in groups:
        if isinstance(g, dict) and isinstance(g.get("hooks"), list):
            for h in g["hooks"]:
                if isinstance(h, dict):
                    yield g, h


def has_hook(groups: list, spec: HookSpec) -> bool:
    return any(g.get("matcher") == spec.matcher and h.get("type") == "command" and h.get("command") == spec.command()
               for g, h in iter_hooks(groups))


def recorded_hooks(state: dict, path: Path) -> list:
    return list((state.get("added_hooks") or {}).get(str(path), []))


def drover_hook(h: dict, recorded: list, spec: HookSpec) -> bool:
    """是不是 drover 加的那一项：命令就是现在要的、或者是安装记录里的，或者命令里有特征串（路径变了的旧项）。"""
    cmd = h.get("command")
    return isinstance(cmd, str) and (cmd == spec.command() or cmd in recorded or spec.marker in cmd)


def merge_hook(data: dict, recorded: list, spec: HookSpec) -> list:
    """把 drover 的 hook 合并进 data（就地改），返回换掉的旧命令。已有的 drover 旧项在 matcher 对得上的组里就地更新，
    别处的、重复的删掉（删空的组一并去掉）；都没有就在这个事件末尾追加一组。别的 hook、别的组原样保留。"""
    groups = data.setdefault("hooks", {}).setdefault(spec.event, [])
    want = spec.command()
    replaced, placed, emptied = [], False, []
    for g in groups:
        if not (isinstance(g, dict) and isinstance(g.get("hooks"), list)):
            continue
        kept = []
        for h in g["hooks"]:
            if not (isinstance(h, dict) and drover_hook(h, recorded, spec)):
                kept.append(h)
                continue
            if h.get("command") != want:
                replaced.append(h.get("command"))
            if not placed and g.get("matcher") == spec.matcher:
                h.update(spec.entry())
                kept.append(h)
                placed = True
        if len(kept) != len(g["hooks"]):
            g["hooks"] = kept
            if not kept:
                emptied.append(g)
    groups[:] = [g for g in groups if not any(g is e for e in emptied)]
    if not placed:
        groups.append({**({"matcher": spec.matcher} if spec.matcher else {}), "hooks": [spec.entry()]})
    return replaced


def plan_hook(ctx: Ctx, spec: HookSpec) -> Step:
    """~/.claude/settings.json 的 hooks.<event> 里要有 drover 的这一项 hook（命令指向装好的包）。只追加缺的这一项
    （脚本路径变了就更新那一项），其他 hook、这个事件的其他项、JSON 的其他键原样保留；改之前先备份。"""
    key, label, path = spec.key, spec.label, CLAUDE_SETTINGS
    want = spec.command()
    data, err = read_json(path)
    if err:
        return Step(key, label, disp(path), err, action=f"不动：先修好这个文件再重跑 {rerun()}", level="fail")
    groups, err = event_groups(data or {}, spec.event)
    if err:
        return Step(key, label, disp(path), err, action="不动：先手动修好", level="fail")
    recorded = recorded_hooks(ctx.state, path)
    if has_hook(groups, spec):
        if ctx.checking and not spec.script.is_file():
            return Step(key, label, disp(path), f"hook 在，但脚本 {disp(spec.script)} 不存在（这时 hook 什么都不做）",
                        action=f"重跑 {rerun()}", level="fail")
        return Step(key, label, disp(path), f"已有（{spec.where()} → {want}）")
    stale = [h.get("command") for _, h in iter_hooks(groups) if drover_hook(h, recorded, spec)]

    def run() -> str:
        cur, cur_err = read_json(path)
        if cur_err:
            raise RuntimeError(cur_err)
        cur = cur if cur is not None else {}
        _, cur_err = event_groups(cur, spec.event)
        if cur_err:
            raise RuntimeError(cur_err)
        replaced = merge_hook(cur, recorded, spec)
        write_json(path, cur)
        ctx.added_hooks.setdefault(str(path), []).append(want)
        if replaced:
            ctx.dropped_hooks.setdefault(str(path), []).extend(c for c in replaced if c != want)
        if data is None and str(path) not in ctx.created:
            ctx.created.append(str(path))
        return f"更新了 {len(replaced)} 项" if replaced else "加了 1 项"

    if stale:
        state, action = f"有 drover 加的旧项，命令不对（{'；'.join(map(str, stale))}）", f"更新那一项：{want}"
    else:
        state = "不存在" if data is None else f"{spec.event} 里没有这一项"
        action = f"追加：{spec.where()} → {want}（timeout {spec.timeout} 秒）"
    return Step(key, label, disp(path), state, action=action, run=run, level="fail",
                fs=path, backup=backup_target(path) if data is not None else None, backup_how="copy")


def share_backups(steps: list) -> None:
    """同一次运行里同一个文件只备份一次：第一项改之前备份的就是原文件（~/.claude/settings.json 的权限规则和 hook 两项）。"""
    seen = set()
    for st in steps:
        if st.run is None or st.fs is None:
            continue
        if st.fs in seen and st.backup is not None and st.backup_how == "copy":
            st.backup = None
            st.action += "（备份和前面改这个文件的那一项共用）"
        elif st.backup is not None:
            seen.add(st.fs)


def plan_claude_md(ctx: Ctx) -> Step:
    key, label = "claude-md", "主工作台 CLAUDE.md 引用 AGENTS.md"
    path = ctx.workspace_path / "CLAUDE.md"
    if not path.exists():
        def create() -> None:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(CLAUDE_MD_LINE + "\n")
            ctx.created.append(str(path))
        return Step(key, label, disp(path), "不存在", action=f"新建，只有一行 {CLAUDE_MD_LINE}", run=create, level="fail")
    text = path.read_text()
    if any(line.strip() == CLAUDE_MD_LINE for line in text.splitlines()):
        return Step(key, label, disp(path), f"已含 {CLAUDE_MD_LINE}")

    def append() -> None:
        cur = path.read_text()
        path.write_text(cur + ("" if not cur or cur.endswith("\n") else "\n") + CLAUDE_MD_LINE + "\n")

    return Step(key, label, disp(path), f"存在，没有 {CLAUDE_MD_LINE}", action=f"末尾追加一行 {CLAUDE_MD_LINE}",
                run=append, level="fail", fs=path, backup=backup_target(path), backup_how="copy")


def integration_install(agent: str) -> str:
    res = run_herdr(["integration", "install", agent])
    if res.returncode != 0:
        raise RuntimeError(f"herdr integration install {agent} 退出码 {res.returncode}：{(res.stderr or res.stdout).strip()[:200]}")
    return (res.stdout.strip().splitlines() or [""])[-1][:200]


def ensure_integration(ctx: Ctx, agent: str) -> str:
    """herdr 是这次才装上的：重新查一次状态，不是 current 再装。"""
    ctx.herdr_status, ctx.herdr_status_error = None, None
    status = herdr_integration_status(ctx)
    if status is None:
        raise RuntimeError(ctx.herdr_status_error or "查不到 herdr integration status")
    cur = status.get(agent, "没列出")
    return f"已是 {cur}" if cur.startswith("current") else integration_install(agent)


def plan_integration(ctx: Ctx, agent: str) -> Step:
    """herdr 靠 agent 状态 hook 识别 working / idle / blocked；不是 current 就装。"""
    key, label = f"{agent}-integration", f"herdr 的 {agent} 状态 hook"
    path = f"herdr integration（{agent}）"
    if ctx.herdr_planned and not herdr_bin():
        return Step(key, label, path, "herdr 还没装", level="fail",
                    action=f"装好 herdr 后：{agent} 的 hook 不是 current 就执行 herdr integration install {agent}",
                    run=lambda: ensure_integration(ctx, agent))
    status = herdr_integration_status(ctx)
    if status is None:
        return Step(key, label, path, ctx.herdr_status_error or "查不到",
                    action=f"装好 herdr 后重跑 {rerun()}（要执行 herdr integration install {agent}）", level="fail")
    cur = status.get(agent, "没列出")
    if cur.startswith("current"):
        return Step(key, label, path, cur)
    return Step(key, label, path, cur, action=f"执行 herdr integration install {agent}",
                run=lambda: integration_install(agent), level="fail")


# ---------------------------------------------------------------- 计划项：Codex


def codex_top_value(pattern: str) -> Optional[str]:
    """config.toml 顶层（第一个 [表] 之前）第一处匹配 pattern 的行里的第 1 组；文件读不了、没有这样的行是 None。写在某个 [表]
    里的不算：这里读的几个键 Codex 都只认顶层的。不引 tomllib，3.9 也能跑。"""
    try:
        text = CODEX_CONFIG.read_text()
    except OSError:
        return None
    for line in text.splitlines():
        s = line.strip()
        if s.startswith("["):
            break
        m = re.match(pattern, s)
        if m:
            return m.group(1)
    return None


def codex_sandbox_mode() -> Optional[str]:
    return codex_top_value(r"""sandbox_mode\s*=\s*["']([^"']+)["']""")


def codex_doc_limit() -> Optional[int]:
    """config.toml 顶层的 project_doc_max_bytes，没设是 None。只认十进制整数：TOML 允许数字里带下划线（131_072）、行尾跟
    # 注释；别的写法（十六进制等）按没设算。"""
    raw = codex_top_value(CODEX_DOC_LIMIT_KEY + r"\s*=\s*\+?(\d[\d_]*)\s*(?:#.*)?$")
    return int(raw.replace("_", "")) if raw else None


def codex_doc_limit_suggest(size: int) -> int:
    """size 字节的 AGENTS.md 建议把上限设成多少：从 CODEX_DOC_LIMIT_SUGGEST 起，不到 size 的 1.5 倍就翻倍（规则还会再长）。"""
    value = CODEX_DOC_LIMIT_SUGGEST
    while value * 2 < size * 3:
        value *= 2
    return value


def agents_md_bytes(ctx: Ctx) -> tuple:
    """(装完之后主工作台 AGENTS.md 的字节数, 磁盘上现在的字节数)，量不了的那个是 None。Codex 的上限按字节算，所以量 UTF-8
    字节数。装完之后的：把当前渲染出的路由区块放进现有内容里再量，全新安装（文件还没有）、旧区块要被换掉时量到的都是装完的
    大小。区块渲染不了、放不进去时（"主工作台路由区块"那一项报失败、不动文件）就是磁盘上现在的。"""
    path = ctx.workspace_path / "AGENTS.md"
    now = path.stat().st_size if path.is_file() else None
    try:
        block = render_block(ctx.workspace, str(ctx.workspace_path))
        merged, _ = merge_block(path.read_text() if now is not None else "", block)
    except (OSError, BlockError):
        return now, now
    return len(merged.encode()), now


def plan_codex_herdr_skill(ctx: Ctx, claude_skill_planned: bool) -> Step:
    """已有就不动；没有时，有 ~/.claude/skills/herdr 就软链过去（和 Claude Code 共用一份），否则用 herdr --skill 写一份。"""
    key, label, dest = "codex-herdr-skill", "Codex 的 herdr 技能", CODEX_HERDR_SKILL
    if dest.exists():
        how = f"软链 → {disp(os.readlink(dest))}" if dest.is_symlink() else "实体目录"
        return Step(key, label, disp(dest), f"已有（{how}，不覆盖）")
    state = "坏软链" if dest.is_symlink() else "不存在"
    backup = backup_target(dest) if dest.is_symlink() else None
    claude_dir = CLAUDE_HERDR_SKILL.parent

    def run() -> str:
        if (claude_dir / "SKILL.md").is_file():
            make_link(dest, claude_dir)
            ctx.created.append(str(dest))
            return f"软链 → {disp(claude_dir)}"
        msg = write_herdr_skill(ctx, dest / "SKILL.md")
        ctx.created.append(str(dest))
        return msg

    if (claude_dir / "SKILL.md").is_file() or claude_skill_planned:
        action = f"软链 → {disp(claude_dir)}" + ("（Claude Code 那一项会先生成它）" if claude_skill_planned else "")
    elif herdr_bin():
        action = "用 herdr --skill 的输出写 SKILL.md"
    elif ctx.herdr_planned:
        action = "装好 herdr 后，用 herdr --skill 的输出写 SKILL.md"
    else:
        return Step(key, label, disp(dest), state, action=f"要用 herdr --skill 生成：但 herdr 没装，装好后重跑 {rerun()}",
                    level="fail")
    return Step(key, label, disp(dest), state, action=action, run=run, level="fail", fs=dest, backup=backup)


def plan_codex_sandbox(ctx: Ctx) -> Step:
    key, label = "codex-sandbox", "Codex 默认沙箱"
    mode = codex_sandbox_mode()
    if mode == "danger-full-access":
        return Step(key, label, disp(CODEX_CONFIG), "sandbox_mode = danger-full-access")
    state = f"sandbox_mode = {mode}" if mode else "没设 sandbox_mode（默认不是 danger-full-access）"
    return Step(key, label, disp(CODEX_CONFIG), state, action="只提示，不自动改", level="warn",
                note="主会话和编排者要连 herdr 的 unix socket、写 ~/.drover 和 ~/.herdr、git 联网，workspace-write 沙箱下"
                     f"连不上 herdr（Operation not permitted）。用 {START_SHORT} 开的 Codex 主会话、orch-start 起的编排者都自带 "
                     f"-s danger-full-access，不受影响；不经 {START_SHORT}、自己敲 codex 开主会话的才要自己带：敲 "
                     "codex --no-daemon -s danger-full-access，或者把 config.toml 顶层设成 sandbox_mode = \"danger-full-access\""
                     "（照样带 --no-daemon：不带的 codex 连共享后台服务，命令不在 Herdr 的窗格里跑，drover 认不出它是哪个窗口）。")


def codex_doc_limit_note(size: int, limit: int) -> str:
    """AGENTS.md（size 字节）比 Codex 的读取上限（limit）大时的提示：后果和修法。"""
    key = CODEX_DOC_LIMIT_KEY
    lost = (f"Codex 只读主工作台 AGENTS.md 的前 {limit} 字节，后面的直接丢掉（drover 的规则读不全），只在启动时出一行英文警告，"
            "Codex 主会话会照着不全的规则干活" if limit else
            f"{key} 设成 0 时 Codex 一个字节都不读主工作台的 AGENTS.md、也不出警告，Codex 主会话读不到 drover 的规则")
    return (f"{lost}。修法：在 {disp(CODEX_CONFIG)} 顶层（第一个 [表] 之前）加一行 {key} = {codex_doc_limit_suggest(size)}"
            "（已经有这一行的就是改大），新开的 Codex 会话生效。只用 Claude Code 当主会话的不受影响。")


def plan_codex_doc_limit(ctx: Ctx) -> Step:
    """装完之后的主工作台 AGENTS.md 比 Codex 的读取上限大时只提示：config.toml 是用户自己的 Codex 配置，和沙箱那一项一样
    不替他改。没有主工作台（只有 --check 会遇到）、区块渲染不了又没有文件时量不了，那由"主工作台路由区块"那一项报。"""
    key, label, path = "codex-doc-limit", "Codex 规则读取上限", disp(CODEX_CONFIG)
    size, now = agents_md_bytes(ctx) if ctx.workspace else (None, None)
    if size is None:
        return Step(key, label, path, "量不了主工作台的 AGENTS.md（见\"主工作台路由区块\"那一项）")
    configured = codex_doc_limit()
    limit = CODEX_DOC_LIMIT_DEFAULT if configured is None else configured
    origin = f"没设 {CODEX_DOC_LIMIT_KEY}，默认值" if configured is None else f"{CODEX_DOC_LIMIT_KEY} = {configured}"
    basis = "" if size == now else "（按放好最新路由区块之后算）"
    state = f"主工作台 AGENTS.md {size} 字节{basis}，Codex 读取上限 {limit} 字节（{origin}）"
    if size <= limit:
        return Step(key, label, path, state)
    return Step(key, label, path, state, action="只提示，不自动改", level="warn", note=codex_doc_limit_note(size, limit))


# ---------------------------------------------------------------- 计划项：飞书 oncall（内置的 herdr-oncall 插件）


def version_tuple(value) -> tuple:
    return tuple(int(x) for x in re.findall(r"\d+", str(value or ""))[:3]) or (0,)


def node_candidates() -> list:
    """找 node 的地方（和插件的 bin/run-node.sh 大致一样，只看不会跑别的程序的那几处）：PATH、插件缓存的 node 路径、nvm。"""
    found = []
    which = shutil.which("node")
    if which:
        found.append(which)
    state_home = Path(os.environ.get("XDG_STATE_HOME") or HOME / ".local" / "state")
    try:
        cached = (state_home / "herdr-oncall" / "node-path").read_text().strip()
    except OSError:
        cached = ""
    if cached:
        found.append(cached)
    nvm = sorted((NVM_DIR / "versions" / "node").glob("*/bin/node"), key=lambda p: version_tuple(p.parent.parent.name))
    found += [str(p) for p in reversed(nvm)]
    return found


def node_info(ctx: Ctx) -> tuple:
    """(node 路径, 版本号)；找不到时 (None, None)。结果缓存在 ctx 里。"""
    if ctx.node is not None:
        return ctx.node
    ctx.node = (None, None)
    for exe in node_candidates():
        if not os.access(exe, os.X_OK):
            continue
        try:
            res = subprocess.run([exe, "--version"], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=15)
        except (OSError, subprocess.SubprocessError):
            continue
        if res.returncode == 0 and res.stdout.strip():
            ctx.node = (exe, res.stdout.strip().lstrip("v"))
            break
    return ctx.node


def node_problem(ctx: Ctx) -> Optional[str]:
    """插件跑不了的原因（没有 Node 或低于 18）；能跑时 None。"""
    exe, version = node_info(ctx)
    if not exe:
        return f"没找到 Node（插件要 Node {ONCALL_NODE_MIN}+，收飞书回复要 {ONCALL_NODE_REPLIES}+）"
    if version_tuple(version)[0] < ONCALL_NODE_MIN:
        return f"Node {version} 太旧（插件要 {ONCALL_NODE_MIN}+，收飞书回复要 {ONCALL_NODE_REPLIES}+）"
    return None


def node_install_cmd() -> str:
    """没有 Node 时的安装命令：~/.nvm 里还没有 nvm 就先跑 nvm 的官方脚本（PROFILE=/dev/null），再 nvm install 22。"""
    custom = os.environ.get(NODE_INSTALLER_ENV)
    if custom:
        return custom
    return NVM_USE_CMD if (NVM_DIR / "nvm.sh").is_file() else f"{NVM_INSTALL_CMD} && {NVM_USE_CMD}"


def install_node(ctx: Ctx) -> str:
    """用 nvm 装 Node 22 到 ~/.nvm。NVM_DIR 定成 ~/.nvm、去掉 XDG_CONFIG_HOME：设了它 nvm 会装到 $XDG_CONFIG_HOME/nvm（nvm
    install.sh 第 36 行），node_candidates 只找 ~/.nvm，插件的 run-node.sh 只找 ~/.nvm 和 ~/.config/nvm（第 58 行）。
    装不上照现在的规则：这一项失败，插件那一项按 Node 判断。"""
    fresh = not (NVM_DIR / "nvm.sh").is_file()
    tail = run_dep(ctx, node_install_cmd(), {"NVM_DIR": str(NVM_DIR), "XDG_CONFIG_HOME": None})
    ctx.node = None  # 之前"没找到 Node"的结果作废
    exe, version = node_info(ctx)
    problem = node_problem(ctx)
    if problem:
        raise RuntimeError(f"安装命令跑完了，但{problem}：{tail[:300]}")
    ctx.deps_installed["nvm" if fresh else "node"] = exe
    return f"装好了：Node {version}（{disp(exe)}）"


def plan_oncall_node(ctx: Ctx) -> Step:
    """接飞书时插件要的 Node。一个 node 都没有时和 herdr 共用一次同意，用 nvm 装；本机有 node 但版本低时只提示
    （插件先用 PATH 上的 node，nvm 装的用不上，见 NVM_INSTALL_CMD 上面的注释）。--check 只查。"""
    key, label = "oncall-node", "Node（飞书 oncall 插件要用）"
    if not ctx.oncall:
        return Step(key, label, "node", f"{ONCALL_OFF}，不检查")
    exe, version = node_info(ctx)
    problem = node_problem(ctx)
    if problem:
        step = Step(key, label, disp(exe) if exe else "node", problem, action=f"只提示：{NODE_INSTALL_HINT}，再重跑 {rerun()}",
                    level="fail", note=f"{problem}：插件跑不了。{NODE_INSTALL_HINT}；{ONCALL_SKIP_HINT}")
        if exe or ctx.checking:
            return step
        blocker = script_blocker(NODE_INSTALLER_ENV)
        if blocker:
            step.action = f"只提示：{blocker}；{NODE_INSTALL_HINT}"
            return step
        step.path = disp(NVM_DIR)
        step = plan_dep(ctx, step, f"Node {NODE_INSTALL_VERSION}（nvm）", node_install_cmd(), f"{disp(NVM_DIR)}（nvm 和 Node 都在里面）",
                        "不改 shell 配置（PROFILE=/dev/null；飞书插件自己会去 ~/.nvm 找 Node）", lambda: install_node(ctx))
        ctx.node_planned = step.run is not None
        return step
    if version_tuple(version)[0] < ONCALL_NODE_REPLIES:
        return Step(key, label, disp(exe), f"Node {version}", level="warn",
                    note=f"Node {version} 能推送，但收不到飞书里的回复（要 {ONCALL_NODE_REPLIES}+）：{NODE_INSTALL_HINT}")
    return Step(key, label, disp(exe), f"Node {version}")


def oncall_plugins(ctx: Ctx) -> Optional[list]:
    """herdr plugin list --json 的插件列表（一次查全部：本插件和旧 id 都从这里看）。查不了时 None，原因在 ctx.oncall_list_error。"""
    if ctx.oncall_plugins is not None or ctx.oncall_list_error is not None:
        return ctx.oncall_plugins
    try:
        res = run_herdr(["plugin", "list", "--json"])
    except (RuntimeError, OSError, subprocess.SubprocessError) as exc:
        ctx.oncall_list_error = str(exc)
        return None
    if res.returncode != 0:
        ctx.oncall_list_error = (f"herdr plugin list 退出码 {res.returncode}：{(res.stderr or res.stdout).strip()[:200]}"
                                 f"（herdr 没在运行时，装完后先在终端里运行 {START_CMD} 把它开起来，再重跑 {rerun()}）")
        return None
    try:
        data = json.loads(res.stdout)
        plugins = (data.get("result") or data).get("plugins")
    except (ValueError, AttributeError):
        plugins = None
    if not isinstance(plugins, list):
        ctx.oncall_list_error = "herdr plugin list --json 的输出里没有 plugins 列表"
        return None
    ctx.oncall_plugins = [p for p in plugins if isinstance(p, dict)]
    return ctx.oncall_plugins


def oncall_plugin(ctx: Ctx) -> Optional[dict]:
    return next((p for p in oncall_plugins(ctx) or [] if p.get("plugin_id") == ONCALL_PLUGIN_ID), None)


def forget_plugins(ctx: Ctx) -> None:
    ctx.oncall_plugins, ctx.oncall_list_error = None, None


def oncall_choice(ctx: Ctx) -> Optional[bool]:
    """本机对飞书 oncall 的选择：这次传的 --oncall / --no-oncall，否则 config.json 的 oncall 键（"本机的选择"，和 profile
    一样卸载重装都保留）；都没有（或写的 null）是 None。"""
    value = {**(ctx.config_existing or {}), **ctx.config_update}.get("oncall")
    return None if value is None else bool(value)


def oncall_enabled(ctx: Ctx) -> bool:
    """接不接飞书 oncall。选装（以前不传参数就装，没用飞书的也被装上插件）：按 oncall_choice；没选过时，已经接上的照旧接
    （drover update 重跑 install 只带 --mode / --host，不能把它停掉）：安装记录里有 oncall（drover 装过插件或写过
    drover.env），或者 herdr 里装着插件（查不了算没装）。都不是就不接，新装默认不装。插件配置目录里的 .env 不看：
    插件没装时要知道目录得调会建目录的 config-dir，插件装着时上一条已经算接了。"""
    choice = oncall_choice(ctx)
    if choice is not None:
        return choice
    return bool(ctx.state.get("oncall")) or oncall_plugin(ctx) is not None


def plugin_env() -> dict:
    """跑插件脚本的环境。插件找 herdr 是 HERDR_BIN_PATH、没有才按名字找（herdr-oncall 的 src/lib/paths.mjs）；只有自带那份
    herdr 的机器上按名字找不到，所以环境里没有 HERDR_BIN_PATH 时带上 drover 找到的那一份。"""
    exe = None if os.environ.get("HERDR_BIN_PATH") else herdr_bin()
    return {**os.environ, **({"HERDR_BIN_PATH": exe} if exe else {})}


def run_oncall_node(plugin: dict, *args: str) -> str:
    root = plugin["plugin_root"]
    res = subprocess.run(["/bin/bash", str(Path(root) / "bin" / "run-node.sh"), *args], cwd=root,
                         env={**plugin_env(), "HERDR_PLUGIN_ROOT": root}, stdin=subprocess.DEVNULL,
                         capture_output=True, text=True, timeout=30, check=True)
    return res.stdout


def oncall_status(plugin: dict) -> dict:
    """直接读这份插件的 status，不认领会话。旧版没有脚本和有脚本但执行失败要区分。"""
    root = plugin.get("plugin_root") or ""
    if not root or not (Path(root) / ONCALL_STATUS_SCRIPT).is_file():
        return {}
    try:
        lines = run_oncall_node(plugin, ONCALL_STATUS_SCRIPT).strip().splitlines()
        data = json.loads(lines[-1]) if lines else {}
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        return {"error": f"插件 status 执行失败：{exc}"}
    if not isinstance(data, dict) or not data.get("ok"):
        return {"error": "插件 status 没返回有效状态"}
    return data


def herdr_plugin_cmd(*args: str) -> str:
    return "herdr " + shlex.join(["plugin", *args])


def oncall_install_args(repo: str = ONCALL_REPO) -> list:
    return ["install", repo, "--ref", ONCALL_REF, "--yes"]


def oncall_update_args(source: dict) -> list:
    """update 沿用安装时的 ref。和插件的 src/lib/update.mjs 一样，旧 ref 用原仓库和子目录切到 stable。"""
    if source.get("requested_ref") == ONCALL_REF:
        return ["update", ONCALL_PLUGIN_ID, "--yes"]
    repo = "/".join(filter(None, (source.get("owner"), source.get("repo"), source.get("subdir"))))
    return oncall_install_args(repo or ONCALL_REPO)


def run_plugin_cmd(args: list) -> None:
    try:
        res = run_herdr(["plugin", *args], timeout=ONCALL_INSTALL_TIMEOUT)
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"{herdr_plugin_cmd(*args)} 超过 {ONCALL_INSTALL_TIMEOUT} 秒没跑完；{ONCALL_SKIP_HINT}")
    if res.returncode != 0:
        out = "；".join(line.strip() for line in (res.stdout + "\n" + res.stderr).strip().splitlines()[-3:] if line.strip())
        raise RuntimeError(f"{herdr_plugin_cmd(*args)} 退出码 {res.returncode}：{out[:300]}。"
                           f"常见原因：访问不了 GitHub、herdr 没在运行、没有 Node；{ONCALL_SKIP_HINT}")


def installed_oncall(ctx: Ctx) -> dict:
    """命令成功也可能原样保留旧版。重读 herdr 实际选用的版本和目录。"""
    forget_plugins(ctx)
    plugin = oncall_plugin(ctx)
    if not plugin:
        raise RuntimeError(ctx.oncall_list_error or f"herdr plugin list 里找不到 {ONCALL_PLUGIN_ID}")
    if plugin.get("enabled") is not True:
        raise RuntimeError("装完插件仍被禁用或无法确认启用状态")
    source = plugin.get("source") or {}
    if source.get("kind") != "github" or source.get("requested_ref") != ONCALL_REF:
        raise RuntimeError(f"装完插件后未能确认来源是 GitHub 的 {ONCALL_REF} 分支")
    version = plugin.get("version")
    if version_tuple(version) < version_tuple(ONCALL_MIN_VERSION):
        raise RuntimeError(f"装完插件版本仍是 {version}，需要 {ONCALL_MIN_VERSION} 或更高。请重跑 drover update")
    return plugin


def install_oncall(ctx: Ctx) -> str:
    run_plugin_cmd(oncall_install_args())
    ctx.oncall_installed_now = True
    plugin = installed_oncall(ctx)
    return f"已装 {plugin['version']}（{ONCALL_REF}）"


def updated_oncall_status(plugin: dict) -> dict:
    status = oncall_status(plugin)
    if status.get("error"):
        raise RuntimeError(status["error"])
    if status.get("version") != plugin["version"]:
        raise RuntimeError(f"插件列表报 {plugin['version']}，status 报 {status.get('version') or '未知'}，无法核实接收程序")
    if not status.get("enabled") or not status.get("owner") or not status.get("poller"):
        raise RuntimeError("插件未开启或 status 无法核实接收程序和会话归属")
    return status


def poller_ready(status: dict, old_pid: Optional[int]) -> bool:
    """status 的 version 是磁盘上的版本。接收程序还要看 PID 换过、活着、绑在归属会话上。"""
    owner, poller = status["owner"], status["poller"]
    if not owner["socket_path"]:
        if old_pid or poller["alive"]:
            raise RuntimeError("接收程序没有归属会话，请在使用 oncall 的 herdr 会话里确认归属后重跑 drover update")
        return True  # 等插件第一次在会话里运行
    if poller["pid"] not in (None, 0, old_pid) and poller["alive"] and poller["bound_to_owner"]:
        return True
    if owner.get("current_session") is not True:
        raise RuntimeError(f"接收程序尚未换新，未切换归属。请在归属的 herdr 会话（{owner['socket_path']}）"
                           "里重跑 drover update")
    return False


def only_running_herdr(socket_path: str) -> bool:
    """只排除明确停掉的会话。和插件 socketPath 一样，解析 socket 所在目录的软链。"""
    try:
        res = run_herdr(["session", "list", "--json"])
        if res.returncode:
            return False
        data = json.loads(res.stdout)
        sessions = (data.get("result") or data).get("sessions")
        if not isinstance(sessions, list):
            return False
        running = [s for s in sessions if s.get("running") is not False]
        if len(running) != 1 or running[0].get("running") is not True:
            return False
        path = Path(running[0]["socket_path"])
        return path.is_absolute() and str(path.parent.resolve() / path.name) == socket_path
    except (RuntimeError, OSError, subprocess.SubprocessError, ValueError, AttributeError, KeyError, TypeError):
        return False


def has_drover_main(status: dict) -> bool:
    """插件在当前 herdr 里按配置的名字查主会话。用户可在 .env 里改名字，只有 drover 算。"""
    return ((status.get("roles") or {}).get("main_agent_name") == "drover"
            and (status.get("main_agent") or {}).get("found") is True)


def claim_legacy_poller(ctx: Ctx, plugin: dict, status: dict) -> None:
    """旧版没记归属。只在当前是唯一运行的 herdr 或它有 drover 主会话时，按插件首次事件认领。"""
    poller = status["poller"]
    socket = (status.get("session") or {}).get("socket_path")
    if (poller.get("alive") is not True or not poller.get("pid") or poller.get("socket_path", "") is not None
            or not socket or not (has_drover_main(status) or only_running_herdr(socket))):
        raise RuntimeError("接收程序没有归属会话，无法安全认领。请在有 drover 主会话的 herdr 里重跑 drover update")
    # 新版 status 第一次读到旧进程 PID。first 不覆盖并发认领，ensurePoller 在启动锁内复查绑定。
    ctx.oncall_old_pid = poller["pid"]
    run_oncall_node(plugin, "--input-type=module", "-e", """
import { herdrSocket, loadDotEnv, modeEnabled, ownership } from "./src/lib/index.mjs";
import { ensurePoller } from "./src/inbound/poller.mjs";
loadDotEnv();
if (modeEnabled() && herdrSocket().path === process.argv[1] && ownership({ claim: "first" }).mine) {
    ensurePoller();
}
""", socket)


def ensure_updated_poller(ctx: Ctx, plugin: dict) -> None:
    status = updated_oncall_status(plugin)
    if ctx.oncall_legacy_poller and status["owner"]["socket_path"] is None:
        claim_legacy_poller(ctx, plugin, status)
    elif poller_ready(status, ctx.oncall_old_pid):
        return  # 默认会话是所有者时，构建里的 seed.mjs 已经重启过
    else:
        # restartPoller 还会再查一次 ownership({ claim: "never" })。
        run_oncall_node(plugin, "--input-type=module", "-e",
                        'import { restartPoller } from "./src/inbound/poller.mjs"; restartPoller()')
    if not poller_ready(updated_oncall_status(plugin), ctx.oncall_old_pid):
        raise RuntimeError("接收程序未换新或未绑定归属会话，请重跑 drover update")


def verify_oncall_update(ctx: Ctx) -> str:
    plugin = installed_oncall(ctx)
    ensure_updated_poller(ctx, plugin)
    ctx.oncall_old_pid = None
    ctx.oncall_legacy_poller = False
    return f"已核实插件 {plugin['version']} 和接收程序状态"


def update_oncall(ctx: Ctx, args: list, status: dict) -> str:
    if status.get("error"):
        raise RuntimeError(status["error"])
    poller = status.get("poller") or {}
    ctx.oncall_old_pid = poller.get("pid") or 0
    ctx.oncall_legacy_poller = "owner" not in status and "pid" not in poller and poller.get("alive") is True
    run_plugin_cmd(args)
    return verify_oncall_update(ctx)


def ensure_oncall_plugin(ctx: Ctx) -> str:
    """herdr 是这次才装上的：重新查一次，没装就装（Node 不满足时报失败）。"""
    forget_plugins(ctx)
    if oncall_plugins(ctx) is None:
        raise RuntimeError(f"{ctx.oncall_list_error}；{ONCALL_SKIP_HINT}")
    plugin = oncall_plugin(ctx)
    if plugin:
        step = plan_installed_oncall(ctx, plugin)
        return step.run() if step.run else "；".join(filter(None, [step.state, step.note]))
    problem = node_problem(ctx)
    if problem:
        raise RuntimeError(f"没装插件：{problem}；{ONCALL_SKIP_HINT}")
    return install_oncall(ctx)


ONCALL_PLUGIN_STEP = ("oncall-plugin", "herdr-oncall（drover 内置的通知插件）", f"herdr 插件 {ONCALL_PLUGIN_ID}")


def plugin_waiting_node(ctx: Ctx, problem: str, install_text: str, legacy_note: str) -> Step:
    """插件没装、Node 也不满足：这次要用 nvm 装 Node 的，等它装完再装插件；否则这一项没法装。"""
    if ctx.node_planned:
        return Step(*ONCALL_PLUGIN_STEP, "没装", run=lambda: ensure_oncall_plugin(ctx), level="fail", note=legacy_note,
                    action=f"装好 Node 后执行 {install_text}（从 GitHub 装，之后插件每几个小时自己跟 stable 更新）")
    return Step(*ONCALL_PLUGIN_STEP, "没装", action=f"没法装：{problem}", level="fail",
                note=f"飞书 oncall 没装：{problem}。{NODE_INSTALL_HINT}，再重跑 {rerun()}；{ONCALL_SKIP_HINT}")


def plan_oncall_plugin(ctx: Ctx) -> Step:
    """没装就从 GitHub 装（跟 stable），装过的按来源、开关和版本决定。"""
    key, label, path = ONCALL_PLUGIN_STEP
    if not ctx.oncall:
        return Step(key, label, path, ONCALL_OFF)
    install_text = herdr_plugin_cmd(*oncall_install_args())
    if ctx.herdr_planned and not herdr_bin():
        return Step(key, label, path, "herdr 还没装", level="fail", run=lambda: ensure_oncall_plugin(ctx),
                    action=f"装好 herdr 后检查插件，没装就执行 {install_text}")
    plugins = oncall_plugins(ctx)
    if plugins is None:
        return Step(key, label, path, f"查不了：{ctx.oncall_list_error}",
                    action=f"装好 herdr、装完后用 {START_CMD} 把它开起来，再重跑 {rerun()}",
                    level="fail", note=f"查不了插件：{ctx.oncall_list_error}。{ONCALL_SKIP_HINT}")
    legacy = [p.get("plugin_id") for p in plugins if p.get("plugin_id") in ONCALL_LEGACY_IDS]
    legacy_note = (f"还装着旧的插件 id（{'、'.join(legacy)}）：新插件装好后会自己解除它们；没解除的话 herdr plugin uninstall "
                   f"{legacy[0]}" if legacy else "")
    plugin = oncall_plugin(ctx)
    if plugin is None:
        problem = node_problem(ctx)
        if problem:
            return plugin_waiting_node(ctx, problem, install_text, legacy_note)
        return Step(key, label, path, "没装", run=lambda: install_oncall(ctx), level="fail", note=legacy_note,
                    action=f"执行 {install_text}（从 GitHub 装，之后插件每几个小时自己跟 stable 更新）")
    return plan_installed_oncall(ctx, plugin, legacy_note)


def plan_installed_oncall(ctx: Ctx, plugin: dict, legacy_note: str = "") -> Step:
    version = plugin.get("version")
    kind = (plugin.get("source") or {}).get("kind") or "未知来源"
    root = plugin.get("plugin_root") or ""
    desc = f"已装 {version}（{'本地链接 ' + disp(root) if kind == 'local' else kind}）"
    if plugin.get("enabled") is False:
        return Step(*ONCALL_PLUGIN_STEP, desc + "，在 herdr 里被禁用了", action="不替你打开（也不更新）", level="warn",
                    note="；".join(filter(None, [f"插件被禁用了，飞书和桌面面板都不会响；要用就 herdr plugin enable "
                                                f"{ONCALL_PLUGIN_ID}，再重跑 {rerun()}", legacy_note])))
    status = oncall_status(plugin)
    if status.get("enabled") is False:
        return Step(*ONCALL_PLUGIN_STEP, desc, action="不替你打开（也不更新）", level="warn",
                    note="；".join(filter(None, ["插件自己的开关关着（不推送、不收飞书消息）：要用就 ~/.drover/bin/drover oncall on",
                                               legacy_note])))
    return plan_oncall_version(ctx, plugin, desc, status, legacy_note)


def plan_oncall_version(ctx: Ctx, plugin: dict, desc: str, status: dict, legacy_note: str) -> Step:
    source = plugin.get("source") or {}
    kind = source.get("kind")
    if version_tuple(plugin.get("version")) < version_tuple(ONCALL_MIN_VERSION):
        desc += f"，低于 {ONCALL_MIN_VERSION}"
        if kind != "github":
            hint = f"到 {disp(plugin.get('plugin_root') or '')} 里 git pull" if kind == "local" else "请核实安装来源"
            return Step(*ONCALL_PLUGIN_STEP, desc, action="不动（只更新 GitHub 安装）", level="warn",
                        note="；".join(filter(None, [f"旧版可能把看板自动提醒误当成用户对 Codex 提问的答复，{hint}", legacy_note])))
        args = oncall_update_args(source)
        return Step(*ONCALL_PLUGIN_STEP, desc, level="warn", note=legacy_note, action=f"执行 {herdr_plugin_cmd(*args)}",
                    run=lambda: update_oncall(ctx, args, status))
    if kind == "github" and ctx.oncall_old_pid is not None:
        return Step(*ONCALL_PLUGIN_STEP, desc, level="warn", note=legacy_note, action="核实上次升级后接收程序是否已换新",
                    run=lambda: verify_oncall_update(ctx))
    return Step(*ONCALL_PLUGIN_STEP, desc, level="warn" if legacy_note else "ok", note=legacy_note)


def oncall_config_dir() -> Path:
    """插件配置目录（herdr plugin config-dir 的输出）。这条命令会建目录：只在插件已经装着时调。"""
    res = run_herdr(["plugin", "config-dir", ONCALL_PLUGIN_ID])
    folder = res.stdout.strip() if res.returncode == 0 else ""
    if not folder:
        raise RuntimeError(f"herdr plugin config-dir {ONCALL_PLUGIN_ID} 退出码 {res.returncode}："
                           f"{(res.stderr or res.stdout).strip()[:200]}")
    return Path(folder)


def write_oncall_env(ctx: Ctx, path: Optional[Path] = None) -> str:
    """整份写 drover.env（先写临时文件再改名）。同目录的 .env（用户的飞书配对、密钥）不读不写。"""
    if path is None:
        forget_plugins(ctx)
        if oncall_plugin(ctx) is None:
            raise RuntimeError("插件没装上，drover.env 没写（见上一项）")
        path = oncall_config_dir() / ONCALL_ENV_NAME
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp-{TS}")
    tmp.write_text(ONCALL_ENV_TEXT)
    os.replace(tmp, path)
    ctx.oncall_env_path = str(path)
    return f"写了 {disp(path)}"


def plan_oncall_env(ctx: Ctx, plugin_step: Step) -> Step:
    """插件配置目录里的 drover.env：drover 的那几项配置（主会话名、编排者前缀、升级阈值、不引用的消息送主会话、
    主会话的回答只推飞书提问的回答和以【转达】开头的转达）。
    插件还没装（包括这次才装）时不调 config-dir（它会建目录），路径先写成 <插件配置目录>/drover.env。"""
    key, label = "oncall-env", "drover.env（drover 给插件的配置）"
    placeholder = f"<插件配置目录>/{ONCALL_ENV_NAME}"
    if not ctx.oncall:
        return Step(key, label, placeholder, "不接飞书，不写")
    plugin = oncall_plugin(ctx) if not (ctx.herdr_planned and not herdr_bin()) else None
    if plugin is None:
        if plugin_step.run is not None:
            return Step(key, label, placeholder, "插件还没装", run=lambda: write_oncall_env(ctx), level="fail",
                        action=f"插件装好后写入（路径：herdr plugin config-dir {ONCALL_PLUGIN_ID} 的输出下）")
        return Step(key, label, placeholder, "插件没装，写不了", action=f"插件装好后重跑 {rerun()}", level="fail")
    try:
        path = oncall_config_dir() / ONCALL_ENV_NAME
    except (RuntimeError, OSError, subprocess.SubprocessError) as exc:
        return Step(key, label, placeholder, f"查不到插件配置目录：{exc}", action="不动", level="fail")
    ctx.oncall_env_path = str(path)
    try:
        current = path.read_text() if path.exists() else None
    except OSError as exc:
        return Step(key, label, disp(path), f"读不了：{exc}", action="不动", level="fail")
    if current == ONCALL_ENV_TEXT:
        return Step(key, label, disp(path), "已是这版 drover 要写的内容")
    if current is None:
        return Step(key, label, disp(path), "不存在", action="写入（整份，同目录的 .env 不碰）",
                    run=lambda: write_oncall_env(ctx, path), level="fail")
    return Step(key, label, disp(path), "和这版 drover 要写的不同", action="整份覆盖（drover.env 归 drover 管；同目录的 .env 不碰）",
                run=lambda: write_oncall_env(ctx, path), level="warn")


# ---------------------------------------------------------------- 计划项：验收工具（crapper、dryer）


def quality_tools_enabled(config: Optional[dict]) -> bool:
    """装不装验收工具：DROVER_QUALITY_TOOLS=0 / false / off，或 config.json 的 quality_tools 是 false 时不装（默认装）。"""
    if os.environ.get(QUALITY_SWITCH_ENV, "").strip().lower() in ("0", "false", "off", "no"):
        return False
    return (config or {}).get("quality_tools") is not False


def quality_tools_spec() -> dict:
    """{工具名: (clone 地址, 钉的提交)}；自测时由 DROVER_QUALITY_TOOLS_SOURCE 换成本地仓库。"""
    raw = os.environ.get(QUALITY_TOOLS_ENV)
    return {name: tuple(v) for name, v in json.loads(raw).items()} if raw else QUALITY_TOOLS


ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")  # 终端的颜色、光标控制码
ERROR_TAIL_LINES, ERROR_TAIL_CHARS = 12, 1200


def error_tail(text: str) -> str:
    """失败的命令输出里给人看的那一段：去掉终端控制码和空行，留最后 12 行、总共不超过 1200 字（多了从前面丢），丢了的在开头
    写明还有几行。以前只留最后 3 行、300 字：Debian 那条"没有 ensurepip"的报错有 7 行，说"apt install python3-venv"的那行
    在中间，被截掉了；herdr 官方脚本的报错末尾带颜色码，占掉一行。不整段输出：pip、编译的报错可以有几百行。"""
    lines = [line.strip() for line in ANSI_RE.sub("", text).splitlines() if line.strip()]
    kept = lines[-ERROR_TAIL_LINES:]
    while len(kept) > 1 and len("；".join(kept)) > ERROR_TAIL_CHARS:
        kept = kept[1:]
    dropped = len(lines) - len(kept)
    return (f"（前面还有 {dropped} 行没列出）" if dropped else "") + "；".join(kept)[-ERROR_TAIL_CHARS:]


def tool_cmd(cmd: list, what: str, env: Optional[dict] = None, timeout: float = TOOLS_TIMEOUT) -> str:
    """装工具、装外部依赖的一步：成功返回输出；失败、超时、跑不起来都抛 RuntimeError（带输出的末尾，见 error_tail）。env 里
    值是 None 的键从环境里去掉。"""
    full = {k: v for k, v in {**os.environ, "GIT_TERMINAL_PROMPT": "0", **(env or {})}.items() if v is not None}
    try:
        res = subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                             timeout=timeout, env=full)
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"{what} 超过 {timeout} 秒没跑完")
    except OSError as exc:
        raise RuntimeError(f"{what} 跑不起来：{exc}")
    if res.returncode != 0:
        raise RuntimeError(f"{what} 退出码 {res.returncode}：{error_tail(res.stdout)}")
    return res.stdout


def python_probe(exe: str, code: str) -> Optional[str]:
    """用这个 python 跑一小段代码：退出码 0 返回它的输出；跑不起来、超时、退出码不是 0 返回 None。"""
    try:
        res = subprocess.run([exe, "-c", code], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.SubprocessError):
        return None
    return res.stdout if res.returncode == 0 else None


def python_version(exe: str) -> Optional[tuple]:
    out = python_probe(exe, "import sys; print('%d.%d' % sys.version_info[:2])") or ""
    m = re.fullmatch(r"(\d+)\.(\d+)", out.strip())
    return (int(m.group(1)), int(m.group(2))) if m else None


def venv_ok(exe: str) -> bool:
    """这个 python 建不建得了带 pip 的 venv：标准库里 venv、ensurepip 两个模块都在才行。Debian / Ubuntu 把它们拆进
    python3-venv 包，没装时 python3 -m venv 建到一半报 "ensurepip is not available" 退出码 1。只 import、不真建。"""
    return python_probe(exe, "import ensurepip, venv") is not None


def uv_bin() -> Optional[str]:
    """drover 自己装的那份 uv 优先，再找 PATH。"""
    return str(TOOLS_UV) if os.access(str(TOOLS_UV), os.X_OK) else shutil.which("uv")


def uv_python_env() -> dict:
    return {"UV_PYTHON_INSTALL_DIR": str(TOOLS_PYTHON_DIR)}


def tools_python_candidates() -> list:
    """候选的 python，按优先顺序：PATH 上的 python3.14…python3.11、python3，再问 uv（uv python find，它也找 drover 装进
    ~/.drover/tools/python 的那份）。同一个文件（软链指过去的）只留第一个名字。"""
    found = [shutil.which(name) for name in TOOLS_PYTHON_NAMES]
    uv = uv_bin()
    if uv:
        with contextlib.suppress(RuntimeError):
            found.append(tool_cmd([uv, "python", "find", ">=3.11"], "uv python find", env=uv_python_env(),
                                  timeout=30).strip())
    by_file: dict = {}
    for exe in filter(None, found):
        by_file.setdefault(os.path.realpath(exe), exe)
    return list(by_file.values())


def find_tools_python() -> tuple:
    """(选中的, 跳过的)。选中的：第一个 3.11+ 而且建得了 venv 的候选，(路径, (主, 次))，没有是 None。跳过的：版本够但建不了
    venv 的那些路径（venv_ok），计划里要写出是哪个、为什么不用。"""
    skipped: list = []
    for exe in tools_python_candidates():
        ver = python_version(exe)
        if not ver or ver < TOOLS_PYTHON_MIN:
            continue
        if venv_ok(exe):
            return (exe, ver), skipped
        skipped.append(exe)
    return None, skipped


def uv_install_cmd() -> str:
    return os.environ.get(UV_INSTALLER_ENV) or UV_INSTALL_CMD


def install_tools_python(ctx: Ctx) -> str:
    """本机没有能用的 3.11+：没有 uv 先装 drover 私有的一份，再 uv python install 进 drover 的目录。失败只记警告。"""
    try:
        uv = uv_bin()
        if not uv:
            tool_cmd(["sh", "-c", uv_install_cmd()], f"装 uv（{uv_install_cmd()}）",
                     env={"UV_INSTALL_DIR": str(TOOLS_UV.parent), "UV_NO_MODIFY_PATH": "1"})
            uv = uv_bin()
            if not uv:
                raise RuntimeError(f"uv 的安装脚本跑完了，但 {disp(TOOLS_UV)} 不在")
        tool_cmd([uv, "python", "install", TOOLS_PYTHON_VERSION, "--install-dir", str(TOOLS_PYTHON_DIR), "--no-bin"],
                 f"uv python install {TOOLS_PYTHON_VERSION}", env=uv_python_env())
        found, _ = find_tools_python()
        if not found:
            raise RuntimeError(f"uv python install 跑完了，但还是找不到能建 venv 的 3.11+ python（{disp(TOOLS_PYTHON_DIR)}）")
    except RuntimeError as exc:
        raise StepWarning(f"{exc}。也可以{TOOLS_PYTHON_MANUAL}；{TOOLS_MANUAL}")
    ctx.tools_python = found[0]
    return f"Python {found[1][0]}.{found[1][1]}：{disp(found[0])}"


def tool_head(d: Path) -> str:
    with contextlib.suppress(RuntimeError):
        return tool_cmd(["git", "-C", str(d), "rev-parse", "HEAD"], "git rev-parse", timeout=30).strip()
    return ""


def has_commit(d: Path, pin: str) -> bool:
    with contextlib.suppress(RuntimeError):
        return tool_cmd(["git", "-C", str(d), "cat-file", "-t", pin], "git cat-file", timeout=30).strip() == "commit"
    return False


def tool_state(name: str, pin: str) -> tuple:
    """(现状, 能不能用)：目录在、HEAD 是钉的提交、.venv 里装着工具本身和锁的依赖版本才算能用。只读 .venv 里的包元数据，
    不分析、不联网（计划阶段、--check 都走这里）；以前不锁版本装坏的（依赖拉到了不兼容的新版）在这里判为要重装。"""
    d = TOOLS_DIR / name
    if not d.exists():
        return "没装", False
    head = tool_head(d)
    if head != pin:
        return f"版本不对（{head[:12] or '不是 git 仓库'}，要 {pin[:12]}）", False
    try:
        out = tool_cmd([str(d / ".venv" / "bin" / "python"), "-I", "-c", VENV_VERSIONS_PROBE, name, *QUALITY_TOOLS_DEPS],
                       f"读 {name} .venv 里装着的版本", timeout=60)
        wrong = venv_mismatch(name, json.loads(out))
    except (RuntimeError, ValueError) as exc:
        return f".venv 用不了（{exc}）", False
    if wrong:
        return f"依赖版本不对（{'；'.join(wrong)}）", False
    return f"已装 {pin[:12]}", True


def venv_mismatch(name: str, have: dict) -> list:
    """.venv 里装着的（VENV_VERSIONS_PROBE 的输出）和该有的差在哪：工具本身没装进去、依赖不是锁的版本，一条一句。"""
    wrong = [] if have.get(name) else [f"{name} 没装进 .venv"]
    return wrong + [f"{dep} 是 {have.get(dep) or '没装'}，要 {want}" for dep, want in QUALITY_TOOLS_DEPS.items()
                    if have.get(dep) != want]


def locked_reqs() -> list:
    return [f"{dep}=={want}" for dep, want in QUALITY_TOOLS_DEPS.items()]


def probe_crapper(py: str, sample: Path) -> str:
    out = tool_cmd([py, "-I", "-c", CRAPPER_PROBE, str(sample)], "crapper 分析样例代码", env=grammars_env())
    found = json.loads(out)
    if not any(complexity > 1 for _, complexity in found):
        raise RuntimeError(f"crapper 分析样例代码没数出带分支的函数：{out.strip()}")
    return "、".join(f"{fn} 圈复杂度 {complexity}" for fn, complexity in found)


def probe_dryer(py: str, sample: Path) -> str:
    """dryer 的命令行（同 bin/drover 的 duplicates_check：--root 放结果的目录，扫描路径给绝对路径），读它写的 dry.edn。"""
    tool_cmd([py, "-m", "dryer", "--root", str(sample.parent), str(sample)], "dryer 分析样例代码", env=grammars_env())
    edn = sample.parent / ".metrics" / "dry.edn"
    pairs = (edn.read_text(errors="replace") if edn.is_file() else "").count("{:score ")
    if not pairs:
        raise RuntimeError("dryer 分析样例代码没找出那对故意写的重复（.metrics/dry.edn 里没有候选）")
    return f"找出 {pairs} 对重复"


TOOL_PROBES = {"crapper": probe_crapper, "dryer": probe_dryer}


def grammars_env() -> dict:
    return {"TREE_SITTER_LANGUAGE_PACK_CACHE_DIR": str(TOOLS_GRAMMARS)}


def probe_tool(name: str, py: str) -> str:
    """装完的自检：照 drover 的调用方式真分析 TOOL_PROBE_SOURCE（写进临时目录），返回分析结果；分析不了抛 RuntimeError。"""
    with tempfile.TemporaryDirectory(prefix="drover-tool-probe-") as tmp:
        sample = Path(tmp) / "sample.py"
        sample.write_text(TOOL_PROBE_SOURCE, encoding="utf-8")
        return TOOL_PROBES[name](py, sample)


def ensure_tool(ctx: Ctx, name: str, url: str, pin: str) -> str:
    """clone（或 fetch）→ 切到钉的提交 → 用 3.11+ 的 python 重建 .venv → pip install --no-deps -e 工具和锁的依赖、pip check →
    真分析一段样例（probe_tool）。哪一步失败都删掉半截的 .venv（工具的入口脚本只看 .venv/bin/python 在不在，留着就一直坏），
    只记警告。"""
    d, venv = TOOLS_DIR / name, TOOLS_DIR / name / ".venv"
    py = str(venv / "bin" / "python")
    try:
        if not ctx.tools_python:
            raise RuntimeError("没有 Python 3.11+（见上一项）")
        if not (d / ".git").exists():
            shutil.rmtree(d, ignore_errors=True)
            tool_cmd(["git", "clone", "--quiet", url, str(d)], f"git clone {url}")
        if not has_commit(d, pin):
            tool_cmd(["git", "-C", str(d), "fetch", "--quiet", "origin"], "git fetch")
        tool_cmd(["git", "-C", str(d), "checkout", "--quiet", "--detach", pin], f"git checkout {pin[:12]}")
        shutil.rmtree(venv, ignore_errors=True)
        tool_cmd([ctx.tools_python, "-m", "venv", str(venv)], f"{ctx.tools_python} -m venv")
        tool_cmd([py, "-m", "pip", "install", "--quiet", "--no-deps", "-e", str(d), *locked_reqs()], "pip install -e")
        tool_cmd([py, "-m", "pip", "check"], "pip check")
        found = probe_tool(name, py)
    except (RuntimeError, ValueError) as exc:
        if GRAMMAR_DOWNLOAD_ERROR in str(exc):
            raise StepWarning(f"{name} 装好了 {pin[:12]}（依赖是锁的版本），但装完自检时 tree-sitter 语法包没从 GitHub 下下来，"
                              f"这次没能真分析：{exc}。.venv 留着，验收第一次分析时会再下")
        shutil.rmtree(venv, ignore_errors=True)
        raise StepWarning(f"{name} 没装上：{exc}；{TOOLS_MANUAL}")
    return f"装好了 {pin[:12]}，分析样例：{found}"


def tools_python_missing(skipped: list) -> tuple:
    """没有能用的 python 时计划里的现状：(连 uv、curl 也没有时, 可以走 uv 时)。skipped：版本够但建不了 venv 的那些路径，
    有的话写出是哪个、为什么不用它。"""
    if not skipped:
        return "没找到 3.11+，也没有 uv、curl", "没找到 3.11+（PATH 上的版本不够，uv 也没找到）"
    more = f" 等 {len(skipped)} 个" if len(skipped) > 1 else " "
    why = f"{disp(skipped[0])}{more}的版本够，但没有 ensurepip、建不了 venv（Debian / Ubuntu 上是没装 python3-venv 这个包）"
    return f"没找到能建 venv 的 3.11+（{why}），也没有 uv、curl", f"没找到能建 venv 的 3.11+（{why}；uv 也没找到）"


def plan_tools_python(ctx: Ctx, needed: bool) -> Step:
    """验收工具用的 Python 3.11+。needed：有工具要（重）装。"""
    key, label = "tools-python", "验收工具用的 Python 3.11+"
    if not ctx.quality_tools:
        return Step(key, label, "python3.11+", QUALITY_OFF)
    if not needed:
        return Step(key, label, "python3.11+", "用不着（两个工具都装好了）")
    found, skipped = find_tools_python()
    if found:
        ctx.tools_python = found[0]
        return Step(key, label, disp(found[0]), f"Python {found[1][0]}.{found[1][1]}")
    stuck, via_uv = tools_python_missing(skipped)
    uv = uv_bin()
    if not uv and not os.environ.get(UV_INSTALLER_ENV) and not shutil.which("curl"):
        return Step(key, label, disp(TOOLS_PYTHON_DIR), stuck, level="warn",
                    action="只提示", note=f"验收工具要 Python 3.11+：{TOOLS_PYTHON_MANUAL}；{TOOLS_MANUAL}")
    first = "" if uv else (f"先装 uv：{uv_install_cmd()}（UV_INSTALL_DIR={disp(TOOLS_UV.parent)}、UV_NO_MODIFY_PATH=1："
                           "drover 私有的一份，不改 shell 配置，不用 sudo），再 ")
    return Step(key, label, disp(TOOLS_PYTHON_DIR), via_uv,
                action=f"{first}uv python install {TOOLS_PYTHON_VERSION} --install-dir {disp(TOOLS_PYTHON_DIR)} --no-bin"
                       "（只装进 drover 的目录，不改 PATH）；装不上只记警告",
                run=lambda: install_tools_python(ctx), level="warn")


def plan_quality_tools(ctx: Ctx) -> list:
    """验收工具：先 Python 3.11+，再每个工具一项。装不上都只记警告；--check 里缺了只算提示。"""
    if not ctx.quality_tools:
        return [plan_tools_python(ctx, False)] + [Step(f"tool-{name}", f"验收工具 {name}", disp(TOOLS_DIR / name), QUALITY_OFF)
                                                  for name in quality_tools_spec()]
    tools = []
    for name, (url, pin) in quality_tools_spec().items():
        state, ok = tool_state(name, pin)
        d = TOOLS_DIR / name
        step = Step(f"tool-{name}", f"验收工具 {name}", disp(d), state)
        if not ok:
            step.action = (f"{'' if d.exists() else f'clone {url}，'}切到 {pin[:12]}，用 Python 3.11+ 重建 .venv、"
                           f"按锁的版本 pip install --no-deps -e（{' '.join(locked_reqs())}）、pip check，"
                           f"真分析一段样例代码（第一次会下载语法包到 {disp(TOOLS_GRAMMARS)}）；装不上只记警告")
            step.run, step.level = (lambda n=name, u=url, p=pin: ensure_tool(ctx, n, u, p)), "warn"
        tools.append(step)
    return [plan_tools_python(ctx, any(s.run for s in tools))] + tools


def unplan_tools() -> Step:
    """卸载：~/.drover/tools 里验收工具那一套（两个工具、它们用的 Python / uv、语法包）是 drover 的，删。自带的 herdr
    （HERDR_HOME）在的话留着它（unplan_tools_keeping_herdr）。"""
    key, label = "quality-tools", "验收工具（crapper、dryer）"
    what = "两个工具、它们用的 Python / uv、语法包"
    if not TOOLS_DIR.exists():
        return Step(key, label, disp(TOOLS_DIR), "不存在")
    if os.path.lexists(HERDR_HOME):
        return unplan_tools_keeping_herdr(key, label, what)
    return Step(key, label, disp(TOOLS_DIR), "在", action=f"删除整个目录（{what}）", run=lambda: shutil.rmtree(TOOLS_DIR))


def unplan_tools_keeping_herdr(key: str, label: str, what: str) -> Step:
    """~/.drover/tools 里有自带的 herdr：只删别的。herdr 留着——删了会断掉正在跑的会话，和 drover 替你装的 herdr 不删是同一个
    规矩，手动删法由 deps_kept 列出来。没用过的那份（bundled_herdr_used 为假）照样留着，只是不说会断掉会话。"""
    why = "：删了会断掉正在跑的会话" if bundled_herdr_used() else ""
    kept = f"自带的 herdr（{disp(HERDR_HOME)}）留着{why}，手动删法见下面\"没删的工具\""
    others = [p for p in TOOLS_DIR.iterdir() if p != HERDR_HOME]
    if not others:
        return Step(key, label, disp(TOOLS_DIR), "只有自带的 herdr", action=f"不动：{kept}")

    def run() -> None:
        for p in others:
            remove_path(p)
    return Step(key, label, disp(TOOLS_DIR), "在", action=f"删除里面除 herdr 以外的（{what}）；{kept}", run=run)


# ---------------------------------------------------------------- 装完当场引导配对飞书（只在交互终端里）


def drover_cli(*args: str, timeout: int = 120) -> dict:
    """跑这份包里的 bin/drover（和刚装好的是同一份代码），读它输出的 JSON。"""
    try:
        res = subprocess.run([sys.executable, str(PKG_ROOT / "bin" / "drover"), *args], stdin=subprocess.DEVNULL,
                             capture_output=True, text=True, timeout=timeout)
        data = json.loads(res.stdout)
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        return {"ok": False, "error": f"drover {' '.join(args)} 没给出结果：{exc}"}
    return data if isinstance(data, dict) else {"ok": False, "error": f"drover {' '.join(args)} 的输出不是 JSON 对象"}


def feishu_state() -> Optional[str]:
    """飞书配没配（drover oncall status）：paired / unpaired。插件没装、版本不够、在 herdr 里被禁用、
    查不了时 None（不引导，汇总里照常提示 drover oncall pair）。"""
    out = drover_cli("oncall", "status")
    plugin = (out.get("drover") or {}).get("plugin") or {}
    if not out.get("ok") or not plugin.get("version_ok") or plugin.get("herdr_enabled") is False:
        return None
    paired = (((out.get("plugin_status") or {}).get("channels") or {}).get("feishu") or {}).get("paired")
    return "paired" if paired is True else "unpaired" if paired is False else None


def should_check_feishu(ctx: Ctx, args: argparse.Namespace, steps: list) -> bool:
    """当场引导配对的前提：交互终端（stdin、stdout 都是终端，不是 --json）、正式安装（不是 dry-run）、接飞书、
    插件这一项没失败。agent 帮装（非交互）时不问，配对由 docs/agent-install.md 第 7 步做。"""
    if args.json or ctx.dry_run or not ctx.oncall or not interactive(args):
        return False
    st = next((s for s in steps if s.key == "oncall-plugin"), None)
    return st is not None and not st.result.startswith(("失败", "没法处理"))


def draw_qr(link: str) -> None:
    """终端里画二维码：有 qrencode 就用它，没有就只给链接（不新增依赖）。"""
    exe = shutil.which("qrencode")
    if exe:
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            subprocess.run([exe, "-t", "UTF8", link], timeout=15)


def wait_until_paired(seconds: float) -> bool:
    deadline = time.time() + seconds
    while True:
        if feishu_state() == "paired":
            return True
        if time.time() >= deadline:
            return False
        time.sleep(min(PAIR_POLL, max(0.1, deadline - time.time())))


def offer_pairing() -> None:
    """装完、飞书还没配对：问一句，默认是。发起配对 → 打印链接（能画就画二维码）→ 等扫码确认 → 发一条测试消息。"""
    print()
    print("飞书 oncall：配好以后，离开电脑时主会话需要你（等你确认、编排者要你拍板或做完了）会推到飞书，"
          "你在飞书里直接发消息就是在跟主会话说话。")
    try:
        yes = confirm("现在用飞书扫码配对吗？[Y/n] ")
    except KeyboardInterrupt:
        print()
        yes = False
    if not yes:
        print(f"先不配。之后想配：{PAIR_CMD}")
        return
    print("发起配对，等插件给出配对链接（可能要二三十秒）……", flush=True)
    out = drover_cli("oncall", "pair")  # 等插件这次的动作跑完再读链接（bin/drover 里最多等 45 秒）
    if not out.get("ok"):
        print(f"没发起配对：{out.get('error')}。之后可以跑 {PAIR_CMD} 重来")
        return
    if out.get("already_paired"):
        print("飞书已配对。")
        return
    link = out.get("link")
    if link:
        print("Mac 桌面也会弹出二维码；没弹的话，用手机飞书扫下面的二维码，或者在手机飞书里打开这个链接：")
        print(f"  {link}", flush=True)
        draw_qr(link)
    else:
        print(f"Mac 桌面会弹出二维码，用手机飞书扫一下。没读到配对链接：{out.get('hint')}")
    print(f"等你在飞书里扫码、点确认（最多 {max(1, int(PAIR_WAIT // 60))} 分钟，Ctrl-C 跳过）……", flush=True)
    try:
        paired = wait_until_paired(PAIR_WAIT)
    except KeyboardInterrupt:
        print()
        print(f"跳过了等待。扫完后跑 ~/.drover/bin/drover oncall status 确认已配对，再 ~/.drover/bin/drover oncall test "
              f"发一条试试；没扫就重跑 {PAIR_CMD}")
        return
    if not paired:
        print(f"没等到配对（二维码可能过期了）。之后跑 {PAIR_CMD} 重来。")
        return
    test = drover_cli("oncall", "test")
    if test.get("ok"):
        print("飞书配对好了，刚发了一条测试消息，飞书里应该收到了。")
    else:
        print(f"飞书配对好了，但测试消息没发出去：{test.get('error')}。之后可以跑 ~/.drover/bin/drover oncall test")


# ---------------------------------------------------------------- 计划项：路由区块、安装记录


def plan_routing(ctx: Ctx) -> Step:
    key, label = "routing", "主工作台路由区块"
    path = ctx.workspace_path / "AGENTS.md"
    try:
        block = render_block(ctx.workspace, str(ctx.workspace_path))
    except (OSError, BlockError) as exc:
        return Step(key, label, disp(path), f"渲染 flow/routing.md 失败：{exc}", action="不动", level="fail")
    if not path.exists():
        def create() -> None:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(block + "\n")
            ctx.created.append(str(path))
        note = "" if ctx.workspace_path.is_dir() else f"主工作台目录 {disp(ctx.workspace_path)} 还不存在，会一起新建"
        return Step(key, label, disp(path), "不存在", action="新建，只含 drover 路由区块", run=create, level="fail",
                    note=note)
    text = path.read_text()
    try:
        new, how = merge_block(text, block)
    except BlockError as exc:
        return Step(key, label, disp(path), str(exc), action="不动", level="fail")
    if new == text:
        return Step(key, label, disp(path), "区块已是最新")
    if how == "replace":
        return Step(key, label, disp(path), "有区块，和 flow/routing.md 当前的渲染结果不同",
                    action="整段替换区块（区块外内容不动）", run=lambda: put_block(path, block), level="warn")
    return Step(key, label, disp(path), "存在，没有 drover 区块标记", action="在末尾追加区块（原有内容不动）",
                run=lambda: put_block(path, block), level="fail", fs=path, backup=backup_target(path), backup_how="copy",
                note="已有内容可能和路由规则重复，请检查：通用规则删掉、只留个人内容（install 不去猜哪段是通用规则）")


def put_block(path: Path, block: str) -> None:
    """执行这一步时重读 AGENTS.md 再放区块，不用计划时读到的内容：中间隔着装 / 更新飞书插件（最长 ONCALL_INSTALL_TIMEOUT 秒），
    这段时间里区块外的改动（比如主会话按用户的话改"本机补充"）不能被盖掉。改 settings.json 的几项同样执行时重读。"""
    new, _ = merge_block(path.read_text(), block)
    path.write_text(new)


def oncall_record(ctx: Ctx) -> dict:
    """卸载只撤 drover 装的插件和写的 drover.env。插件已换版、接收程序还没核实的，下次接着核实。"""
    old = ctx.state.get("oncall") or {}
    oncall = {"installed_by_drover": bool(old.get("installed_by_drover") or ctx.oncall_installed_now),
              "env": ctx.oncall_env_path or old.get("env")}
    if ctx.oncall_old_pid is not None:
        oncall["old_poller_pid"] = ctx.oncall_old_pid
        if ctx.oncall_legacy_poller:
            oncall["legacy_poller"] = True
    elif not oncall["installed_by_drover"] and not oncall["env"]:
        return {}
    return {"oncall": oncall}


def merged_state(ctx: Ctx, installed_commit: Optional[str]) -> dict:
    """新的安装记录 = 上次的记录 + 这次的宿主、模式、新建文件、加的（和换掉的）规则和 hook、备份。installed_commit 是这次装好的
    提交（drover 自己的各项都装好了才有，见 installed_now），没有就留着上次的。"""
    old = ctx.state
    created = list(old.get("created") or [])
    created += [p for p in ctx.created if p not in created]
    workspaces = list(old.get("workspaces") or [])
    if ctx.workspace not in workspaces:
        workspaces.append(ctx.workspace)
    data = {
        "source": str(PKG_ROOT),
        "mode": ctx.mode,
        "hosts": recorded_hosts(ctx),
        "workspaces": workspaces,
        "created": created,
        "added_rules": merge_recorded(old.get("added_rules"), ctx.dropped_rules, ctx.added_rules),
        "added_hooks": merge_recorded(old.get("added_hooks"), ctx.dropped_hooks, ctx.added_hooks),
        "backups": list(old.get("backups") or []) + [str(p) for p in ctx.backups],
    }
    data.update(oncall_record(ctx))
    data.update(deps_record(ctx, old))
    commit = installed_commit or old.get("installed_commit")
    if commit:
        data["installed_commit"] = commit
    return data


def merge_recorded(old: Optional[dict], dropped: dict, added: dict) -> dict:
    """安装记录里"settings 文件 → drover 加的规则 / hook"的表：上次的，去掉这次换掉的，加上这次加的（不重复），空的去掉。"""
    out = {k: list(v) for k, v in (old or {}).items()}
    for path, gone in dropped.items():
        out[path] = [x for x in out.get(path, []) if x not in gone]
    for path, new in added.items():
        out[path] = out.get(path, []) + [x for x in new if x not in out.get(path, [])]
    return {k: v for k, v in out.items() if v}


def deps_record(ctx: Ctx, old: dict) -> dict:
    """安装记录里 drover 往 ~/.drover 以外做过的事：替你装过的依赖（herdr、claude / codex、nvm / Node；--uninstall 不删，
    只列出来和手动删法）、往哪个 shell 启动文件加过 PATH 那一段、codex 函数那一段（--uninstall 只删这两段）。没有就不写这些键。"""
    out = {}
    deps = {**(old.get("deps_installed") or {}), **ctx.deps_installed}
    if deps:
        out["deps_installed"] = deps
    for name in ("path_block", "codex_block"):
        where = getattr(ctx, name) or old.get(name)
        if where:
            out[name] = where
    return out


def installed_now(steps: list) -> Optional[str]:
    """steps（drover 自己的各项）都装好了就返回包所在仓库的 HEAD（记进安装记录的 installed_commit），有一项没做成返回 None。
    没做成：没法处理的（计划时就是 fail、没有 run），执行时失败的；只记警告的不算。计划时（结果还没有）和执行完都能用。
    bin/drover 的自动更新拿 installed_commit 和 clone 的 HEAD 比，不一样就重跑 install：以前只看"这次有没有快进"，快进以后
    install 失败（或进程被杀），下一次检查看到没有新提交就不再装，AGENTS.md 的区块、hook 一直停在旧版。"""
    failed = any((s.run is None and s.level == "fail") or s.result.startswith("失败") for s in steps)
    return None if failed else pkg_commit()


def plan_state(ctx: Ctx, prior: list) -> Step:
    """安装记录放在 drover 自己的各项（prior）的最后：run 时它们已经执行完，ctx 里有这次新建的文件和加的规则，也知道它们都
    装好没有（installed_now）。后面只剩验收工具，它们不进记录。"""
    def run() -> None:
        data = merged_state(ctx, installed_now(prior))
        data["updated_at"] = datetime.datetime.now().isoformat(timespec="seconds")
        write_json(STATE_FILE, data)
    return Step("state", "安装记录", disp(STATE_FILE), "已有" if STATE_FILE.exists() else "不存在",
                action="写入（宿主、模式、新建的文件、加的规则和 hook、备份、装好的提交；--uninstall 按它撤）", run=run)


def plan_chain() -> Step:
    """只在 --check 里：从 ~/.drover/bin/drover 一路解析下去，确认 bin/drover 算出的 PKG_ROOT 是一份完整的包。"""
    key, label = "chain", "drover 链路"
    if not BIN_LINK.exists():
        return Step(key, label, disp(BIN_LINK), "解析不到脚本", action=f"重跑 {rerun()}", level="fail")
    real = BIN_LINK.resolve()
    root = real.parent.parent
    if not os.access(str(real), os.X_OK):
        return Step(key, label, disp(BIN_LINK), f"{real} 没有执行权限", action=f"chmod +x 或重跑 {rerun()}", level="fail")
    if not (root / "flow" / "dispatch.md").is_file():
        return Step(key, label, disp(BIN_LINK), f"PKG_ROOT={root} 下没有 flow/dispatch.md", action=f"重跑 {rerun()}",
                    level="fail")
    return Step(key, label, disp(BIN_LINK), f"→ {real}；PKG_ROOT={root}，flow/dispatch.md 在")


# ---------------------------------------------------------------- 组装计划、执行、输出


def plan_no_workspace(key: str, label: str, name: str) -> Step:
    """--check 时没有主工作台（config.json 里没有 workspace）：主工作台里的文件查不了，算没装对。"""
    return Step(key, label, f"<主工作台>/{name}", "没有配置主工作台（config.json 里没有 workspace），查不了",
                action=f"运行 {rerun('--workspace <目录>')}指定主工作台", level="fail")


def plan_workspace_location(ctx: Ctx) -> Step:
    """只在 --check 里：主工作台是家目录（或它的上级目录）时只提示，不算没装对（以前装的照样能用；install 会拒绝）。"""
    key, label = "workspace", "主工作台位置"
    problem = home_problem(ctx.workspace)
    if problem:
        return Step(key, label, ctx.workspace, "是家目录（或它的上级目录）", level="warn",
                    note=problem + f"换一个目录：运行 {rerun('--workspace <目录>')}。")
    return Step(key, label, ctx.workspace, "不是家目录")


def build_plan(ctx: Ctx) -> list:
    # 外部依赖放最前面，按这个顺序：（命令所在的目录不在 PATH 里时）把它加进 shell 配置 → herdr → 选定宿主缺的命令行 → 接飞书时的
    # Node；再 drover 自己的各项，最后一项是安装记录；验收工具（uv / Python 3.11+ → crapper、dryer）放在整个计划的最后。缺 herdr /
    # Node 时先装（或问你），后面用到它们的项等它装完再跑。--check 不列 PATH、herdr 和宿主命令行（在"依赖"那一栏里）。
    steps = [] if ctx.checking else plan_deps(ctx)
    steps.append(plan_oncall_node(ctx))
    has_ws = bool(ctx.workspace)
    steps += [
        plan_pkg(ctx),
        plan_link(ctx, "bin", "drover CLI 入口", BIN_LINK, BIN_TARGET, PKG_ROOT / "bin" / "drover"),
        plan_config(ctx),
        plan_profile(ctx),
    ]
    if ctx.checking and has_ws:
        steps.append(plan_workspace_location(ctx))
    if "claude" in ctx.hosts:
        steps += [
            plan_link(ctx, "claude-command", "Claude Code 的 /drover 命令", CLAUDE_COMMAND,
                      INSTALL_ROOT / "flow" / "dispatch.md", PKG_ROOT / "flow" / "dispatch.md"),
            plan_claude_herdr_skill(ctx),
            plan_rules(ctx, "claude-settings", "Claude Code 全局权限规则", CLAUDE_SETTINGS, CLAUDE_GLOBAL_RULES,
                       tuple(CLAUDE_GLOBAL_RETIRED)),
            plan_hook(ctx, CD_GIT_HOOK),
            plan_hook(ctx, SESSION_HOOK),
            plan_hook(ctx, PROMPT_HOOK),
            plan_rules(ctx, "workspace-settings", "主工作台权限规则",
                       ctx.workspace_path / ".claude" / "settings.local.json", CLAUDE_WORKSPACE_RULES) if has_ws else
            plan_no_workspace("workspace-settings", "主工作台权限规则", ".claude/settings.local.json"),
            plan_claude_md(ctx) if has_ws else plan_no_workspace("claude-md", "主工作台 CLAUDE.md 引用 AGENTS.md",
                                                                  "CLAUDE.md"),
            plan_integration(ctx, "claude"),
        ]
    if "codex" in ctx.hosts:
        claude_planned = any(s.key == "claude-herdr-skill" and s.run for s in steps)
        steps += [
            plan_link(ctx, "codex-skill", "Codex 的 drover 技能", CODEX_DROVER_SKILL,
                      INSTALL_ROOT / "codex" / "skills" / "drover", PKG_ROOT / "codex" / "skills" / "drover"),
            plan_codex_herdr_skill(ctx, claude_planned),
            plan_integration(ctx, "codex"),
            plan_codex_sandbox(ctx),
            plan_codex_doc_limit(ctx),
            plan_codex_shell(ctx),
        ]
    # 飞书 oncall（宿主无关）：插件失败只记这一项失败，其余照装（和没装 herdr 时一样）。
    plugin_step = plan_oncall_plugin(ctx)
    steps += [plugin_step, plan_oncall_env(ctx, plugin_step)]
    steps.append(plan_routing(ctx) if has_ws else plan_no_workspace("routing", "主工作台路由区块", "AGENTS.md"))
    share_backups(steps)
    if ctx.checking:
        steps.append(plan_chain())
    else:
        state_step = plan_state(ctx, list(steps))
        old = {k: v for k, v in ctx.state.items() if k != "updated_at"}
        # 别的项都不用做时也要看 installed_commit：旧记录没有它、或者上次没装好，这次都装好了就得补记
        if not any(s.run for s in steps) and merged_state(ctx, installed_now(steps)) == old:
            state_step.state, state_step.action, state_step.run = "已是最新", "无需改动", None
        steps.append(state_step)
    # 验收工具（宿主无关）最慢、装不上也只是警告（StepWarning，不影响退出码），放最后，被打断时（drover update 给 install 的时限
    # 到了）drover 自己的各项已经装好。排在安装记录后面：它们不进记录（--uninstall 按目录删，见 unplan_tools），前面也没有哪一项
    # 用它们的结果（ctx.tools_python 只有它们自己读），被打断时记录已经写好。
    return steps + plan_quality_tools(ctx)


def do_backup(ctx: Ctx, st: Step) -> None:
    st.backup.parent.mkdir(parents=True, exist_ok=True)
    if st.backup_how == "copy":
        shutil.copy2(str(st.fs), str(st.backup))
    else:
        shutil.move(str(st.fs), str(st.backup))
    ctx.backups.append(st.backup)


def run_step(ctx: Ctx, st: Step) -> bool:
    """执行一项（先备份）：成功、只记警告都返回 True，失败返回 False。一项失败不影响后面的项，最后整体报失败。"""
    try:
        if st.backup:
            do_backup(ctx, st)
        msg = st.run()
        st.result = "完成" + (f"：{msg}" if isinstance(msg, str) and msg else "")
    except StepWarning as exc:  # 没做成、只记警告：不算失败，原因和手动补法进提示（--json 的 notes、update 都读它）
        st.result, st.level = "警告：没做成，不影响安装（原因和手动补法见提示）", "warn"
        st.note = "；".join(filter(None, [st.note, str(exc)]))
    except Exception as exc:
        st.result = f"失败：{exc}"
        st.note = "；".join(filter(None, [st.note, getattr(exc, "hint", "")]))  # StepFailed 带的"怎么办"
        return False
    return True


def execute(ctx: Ctx, steps: list, quiet: bool) -> bool:
    ok = True
    for i, st in enumerate(steps, 1):
        if st.run is None:
            st.result = "没法处理" if st.level == "fail" else "跳过"
            ok = ok and st.level != "fail"
        elif ctx.dry_run:
            st.result = "（dry-run，没执行）"
        else:
            ok = run_step(ctx, st) and ok
        if not quiet:
            print_step(i, len(steps), st, show_result=not ctx.dry_run)
    return ok


def print_step(i: int, n: int, st: Step, show_result: bool = True, verdict: Optional[str] = None) -> None:
    width = len(str(n))
    head = f"[{i:>{width}}/{n}]" if verdict is None else f"[{verdict}]"
    pad = " " * (len(head) + 1)
    print(f"{head} {st.label}  {st.path}")
    print(f"{pad}现状：{st.state}")
    if verdict is None or st.run is not None:
        print(f"{pad}{'动作' if verdict is None else '要做'}：{st.action}")
    if verdict is None:
        print(f"{pad}备份：{disp(st.backup) if st.backup else '不备份'}")
    if show_result and st.result:
        print(f"{pad}结果：{st.result}")
    if st.note:
        print(f"{pad}提示：{st.note}")


def print_header(title: str, ctx: Ctx, host_why: str) -> None:
    print(f"{title}（{ctx.mode} 模式，宿主：{' + '.join(ctx.hosts)}）")
    print(f"  包：{PKG_ROOT}")
    print(f"  主工作台：{ctx.workspace or '没配置'}    仓库目录：{', '.join(ctx.repo_dirs) or '没配置'}    "
          f"团队 profile：{ctx.profile or '没配置'}    飞书 oncall：{'接' if ctx.oncall else '不接（要接加 --oncall）'}")
    print(f"  宿主：{host_why}")
    if ctx.dry_run and not ctx.checking:
        print("  这是 dry-run：只打印计划，不写任何文件，不安装 herdr / claude / codex / Node，不执行 herdr integration install、"
              "herdr plugin install / update。")
    print()


def outcome_counts(steps: list) -> str:
    """汇总行末尾：失败几项、只记警告几项（都没有是空串）。"""
    failed = sum(1 for s in steps if s.result.startswith(("失败", "没法处理")))
    warned = sum(1 for s in steps if s.result.startswith("警告"))
    return (f"，失败 {failed} 项" if failed else "") + (f"，只记警告 {warned} 项" if warned else "")


def summarize(ctx: Ctx, steps: list, ok: bool) -> None:
    changed = [s for s in steps if s.run is not None]
    backups = [s.backup for s in steps if s.run is not None and s.backup]
    notes = [f"{s.label}：{s.note}" for s in steps if s.note]
    print()
    verb = "将改动" if ctx.dry_run else "改动"
    print(f"汇总：{verb} {len(changed)} 项（其中 {len(backups)} 项先备份），无需改动 {len(steps) - len(changed)} 项"
          + outcome_counts(steps))
    for b in backups:
        print(f"  备份：{disp(b)}")
    for n in notes:
        print(f"  提示：{n}")
    if ctx.dry_run:
        print("没有写任何文件。确认后去掉 --dry-run 再跑一次。")
    elif ok:
        for line in next_steps(ctx):
            print(line)
    else:
        print("有失败项，按上面的结果处理后重跑（重跑是幂等的：装对的项会跳过，不会重复备份）。")


def recorded_hosts(ctx: Ctx) -> list:
    """安装记录里的宿主：以前装过的加上这次的，按 HOSTS 的顺序。只有一个时启动命令直接起它；两个都有、又没带 --kind 时
    启动命令先问起哪个，不替用户选。"""
    return [h for h in HOSTS if h in set(ctx.state.get("hosts") or []) | set(ctx.hosts)]


def manual_path(dirs: list) -> str:
    fix = "、".join(path_export(d) for d in dirs)
    return f"把 {fix} 写进 ~/.zshrc（bash 用 ~/.bashrc）"


def herdr_shown(ctx: Ctx) -> str:
    """给用户照着敲的 herdr 怎么写：一般按名字。用的是自带的那份、它的目录既不在这个终端的 PATH 上、也不在 drover 加进 shell
    配置的那一段里时，按名字敲不到，写完整路径。"""
    d = HERDR_LINK.parent
    by_name = not bundled_in_use() or not off_path([d]) or d in ctx.path_dirs
    return "herdr" if by_name else disp(HERDR_LINK)


def start_blockers(ctx: Ctx) -> list:
    """herdr、选定宿主的命令行装好了、但所在目录不在这个终端 PATH 上的那些目录：启动命令按名字调用它们，在这个终端里起不来。"""
    found = [herdr_off_path(), *[host_cli_off_path(h) for h in ctx.hosts]]
    return off_path([exe.parent for exe in found if exe])


def path_added(ctx: Ctx, pending: list) -> str:
    return f"drover 把 {'、'.join(disp(d) for d in pending)} 加进了 {disp(ctx.path_block or shell_rc() or '')}"


def start_lines(ctx: Ctx) -> list:
    """"下一步"第 1 条：在哪个终端里敲哪条启动命令，按这个终端的 PATH 和 drover 加进 shell 配置的目录（ctx.path_dirs，这次
    加的或早就加过的；它们在这个终端里还没生效）定：
    - herdr / 宿主命令行所在的目录不在这个终端的 PATH 上（start_blockers）。drover 加进了 shell 配置的，开一个新终端再敲；
      没人管的，先自己加 PATH（~/.drover/bin 一起加）再开新终端。
    - 都找得到：就在这个终端里敲。~/.drover/bin 不在 PATH 上时给完整路径，再说以后怎么直接敲短的。"""
    pending = off_path(ctx.path_dirs)
    blocked = start_blockers(ctx)
    todo = [d for d in off_path([*blocked, BIN_DIR]) if d not in pending]  # 不在 PATH 上、shell 配置里也没有：得你自己加
    if set(blocked) & set(todo):
        return [f"  1. 开主会话：先{manual_path(todo)}、开一个新终端（drover 按名字调用 herdr、claude / codex，不在 PATH 里会报"
                f"找不到），再运行 {START_SHORT}"]
    cmd = START_CMD if todo else START_SHORT
    own_todo = [f"     想直接敲 {START_SHORT}：{manual_path(todo)}，开一个新终端"] if todo else []
    if blocked:
        return [f"  1. 开主会话：开一个新终端（让 PATH 生效：{path_added(ctx, pending)}），运行 {cmd}", *own_todo]
    if BIN_DIR not in pending:
        return [f"  1. 开主会话：在终端里运行 {cmd}", *own_todo]
    return [f"  1. 开主会话：在终端里运行 {START_CMD}（这个终端的 PATH 还没生效，先用完整路径；{path_added(ctx, pending)}，"
            f"新开的终端里直接敲 {START_SHORT}）"]


def desktop_lines() -> list:
    """"下一步"第 1 条下面：机器上有桌面版 Herdr 时提醒开的是哪一个（没有就没有这一行）。"""
    note = desktop_note(True)
    return [f"     注意：{note}"] if note else []


def start_does_line(ctx: Ctx) -> str:
    """"下一步"第 1 条下面：启动命令替你做什么（以前这几步要自己做：运行 herdr、过它的欢迎框和设置框、cd、启动 claude、选
    信任框）。起哪个宿主：安装记录里只有一个就起它；两个都有时启动命令先问、选了才起（提问的措辞是它的，这里只写"照提示
    选"），写出不想被问时怎么带 --kind。"""
    hosts = recorded_hosts(ctx)
    sandbox = "它替你带上 -s danger-full-access"
    if len(hosts) > 1:
        started = (f"问你这次主会话起 Claude Code 还是 Codex（照提示选，选了才起；不想被问就敲 {START_SHORT} --kind claude 或 "
                   f"{START_SHORT} --kind codex）、在主工作台 {ctx.workspace} 起好你选的那个（选 Codex 时{sandbox}）")
    else:
        started = f"在主工作台 {ctx.workspace} 起好 {hosts[0]} 主会话" + (f"（{sandbox}）" if hosts == ["codex"] else "")
    return (f"     它会把 Herdr 开起来、{started}、替你批掉"
            "\"是否信任这个文件夹\"的框，再把这个终端接进 Herdr、停在主会话上；主会话已经开着就直接接进去"
            + ("，不问" if len(hosts) > 1 else ""))


def next_steps(ctx: Ctx) -> list:
    """装好之后怎么开始用（新手照着做得下来）：敲一条启动命令就坐在主会话里。启动命令省不掉、要你自己做的几步也写上：第一次
    登录、MCP 之类它不认的弹窗、怎么离开、下次怎么回来。只写现象和怎么做，不照抄界面上的字——它们随版本变。"""
    lines = ["下一步（开始用 drover）：", *start_lines(ctx), *desktop_lines(), start_does_line(ctx)]
    login = {"claude": "claude 第一次启动按浏览器提示登录",
             "codex": "Codex 先 codex login（浏览器登录）再敲启动命令"}
    lines.append(f"  2. 要你自己做的：{'；'.join(login[h] for h in recorded_hosts(ctx))}。MCP 之类的其他弹窗 drover 不认，"
                 "接进去之后自己点掉（以后起编排者才不会卡在这里）")
    lines.append(f"  3. 离开时按 ctrl+b 再按 q：agent 接着跑，下次回来还是敲 {START_SHORT}（不在 PATH 上就敲完整路径）；"
                 f"{herdr_shown(ctx)} server stop 才是全部停掉")
    lines.append(f"  4. {RERUN_CMD} --check 检查安装状态和依赖")
    if ctx.oncall and ctx.feishu == "paired":
        lines.append("  5. 飞书已配对：离开电脑时主会话需要你会推到飞书（~/.drover/bin/drover oncall test 可以发一条试试）")
    elif ctx.oncall and ctx.feishu != "unpaired":  # unpaired：汇总之后当场问要不要配对
        lines.append(f"  5. 想离开电脑也能收到主会话的消息、在飞书里跟它说话：{PAIR_CMD} 扫码配对飞书"
                     "（Mac 桌面会弹二维码，没弹就用它给的链接），再 ~/.drover/bin/drover oncall test 发一条试试"
                     "（不配也行，macOS 上桌面面板照样提醒）")
    elif not ctx.oncall and oncall_choice(ctx) is None:  # 没选过（--no-oncall 过的不再提）
        lines.append("  5. 飞书 oncall 没装（选装）：想离开电脑时在飞书里收主会话的提问、给它下命令，运行 "
                     f"{rerun('--oncall')}（要 Node {ONCALL_NODE_MIN}+，见 docs/oncall.md）")
    return lines


def emit_json(command: str, ctx: Optional[Ctx], steps: list, ok: bool, **extra) -> None:
    out = {"ok": ok, "command": command}
    if ctx is not None:
        out.update({"mode": ctx.mode, "hosts": ctx.hosts, "workspace": ctx.workspace, "repo_dirs": ctx.repo_dirs,
                    "profile": ctx.profile, "oncall": ctx.oncall})
    out["steps"] = [s.as_dict() for s in steps]
    out.update(extra)
    print(json.dumps(out, ensure_ascii=False, indent=2))


def deps_mode_of(args: argparse.Namespace) -> str:
    """缺外部依赖（herdr、选定宿主的命令行、接飞书时的 Node）时：--install-deps 直接装；交互终端（stdin、stdout 都是终端，
    且不是 --json）一句 [Y/n] 问完；否则只给命令（drover update 重跑 install 就是这样）。"""
    if getattr(args, "install_deps", False):
        return "yes"
    return "ask" if interactive(args) else "no"


def make_ctx(args: argparse.Namespace, hosts: list, mode: str, checking: bool = False) -> Ctx:
    workspace, repo_dirs, update, existing, err = resolve_config(args)
    if checking and existing is not None:
        update = {}  # --check 只看现状，不拿参数去比 config.json
    ctx = Ctx(hosts=hosts, mode=mode, workspace=workspace, repo_dirs=repo_dirs, config_update=update,
              config_existing=existing, config_error=err, profile=effective_profile(existing, update),
              dry_run=args.dry_run or checking, checking=checking, state=load_state(),
              deps_mode="no" if checking else deps_mode_of(args))
    ctx.oncall = oncall_enabled(ctx)
    oncall = ctx.state.get("oncall") or {}
    ctx.oncall_old_pid = oncall.get("old_poller_pid")
    ctx.oncall_legacy_poller = oncall.get("legacy_poller") is True
    ctx.quality_tools = quality_tools_enabled(existing)
    return ctx


def agent_install_hint() -> str:
    return "；".join(f"{v['name']}：{v['cmd']}（或 {v['alt']}，见 {v['docs']}）" for v in AGENT_INSTALL.values())


def pick_hosts(args: argparse.Namespace) -> tuple[list, str]:
    hosts = parse_hosts(args.host)
    if hosts:
        return hosts, f"--host {args.host}"
    found, why = detect_hosts()
    if not found:
        raise InstallError("没检测到 Claude Code 或 Codex（PATH 里没有 claude / codex 命令，也没有 ~/.claude、~/.codex）。"
                           "用 --host claude|codex|both 说你要用哪个：install 会把它一起装上（交互终端里先问你一句，"
                           f"或者加 --install-deps）。也可以先自己装，官方安装命令——{agent_install_hint()}")
    return found, f"自动判断（{why}）"


def pick_mode(asked: Optional[str], default: str) -> str:
    """这次用哪种模式（asked 是 --mode）。发布包（包根有 RELEASE.json）固定 release：不传和传 --mode release 是一回事；
    git clone 用 link 或 copy，不传时是 default。--mode 和这份包的形态对不上是参数错误（退出码 2）。"""
    packaged = is_release_pkg(PKG_ROOT)
    if asked and (asked == "release") != packaged:
        raise InstallError(
            f"--mode {asked} 用不了：这是发布包（包根有 {RELEASE_FILE}），固定用 release 模式，去掉 --mode 重跑" if packaged else
            f"--mode release 用不了：这是 git clone（包根没有 {RELEASE_FILE}），用 link（默认）或 copy；"
            "release 模式是发布包里的 install.py 用的")
    return "release" if packaged else asked or default


def check_package(mode: str) -> None:
    """包完整才装：几个入口文件都在；发布包的清单读得出 commit（装着的是哪个提交只能从它来）。"""
    for need in [PKG_ROOT / "bin" / "drover", PKG_ROOT / "flow" / "dispatch.md", ROUTING_TEMPLATE,
                 PKG_ROOT / "codex" / "skills" / "drover" / "SKILL.md", PKG_ROOT / HOOK_SCRIPT_REL]:
        if not need.is_file():
            raise InstallError(f"包不完整：缺 {need}")
    if mode == "release" and not release_commit():
        raise InstallError(f"包不完整：{PKG_ROOT / RELEASE_FILE} 读不了，或者里面没有 commit")


def cmd_install(args: argparse.Namespace) -> int:
    hosts, why = pick_hosts(args)
    mode = pick_mode(args.mode, "link")
    check_package(mode)
    check_profile_arg(args)
    ensure_workspace(args)
    check_workspace(args)
    ctx = make_ctx(args, hosts, mode)
    steps = build_plan(ctx)
    if not args.json:
        print_header("drover install" + (" --dry-run" if ctx.dry_run else ""), ctx, why)
    ask_deps(ctx)
    ok = execute(ctx, steps, quiet=args.json)
    if args.json:
        emit_json("dry-run" if ctx.dry_run else "install", ctx, steps, ok,
                  backups=[disp(s.backup) for s in steps if s.run is not None and s.backup],
                  notes=[f"{s.label}：{s.note}" for s in steps if s.note],
                  deps_mode=ctx.deps_mode, herdr_installed=ctx.herdr_installed, deps_installed=ctx.deps_installed,
                  next_steps=next_steps(ctx) if ok and not ctx.dry_run else [])
    else:
        if should_check_feishu(ctx, args, steps):
            ctx.feishu = feishu_state()
        summarize(ctx, steps, ok)
        if ctx.feishu == "unpaired":
            offer_pairing()
    return 0 if ok else 1


# ---------------------------------------------------------------- --check


def herdr_dep(official: str) -> tuple:
    """--check 依赖栏 herdr 那一行的 (路径, 装法)。自己装的（own_herdr）在 PATH 上：就是它。只在官方安装目录里、不在 PATH 上：
    照旧算缺，装法说 PATH。没有自己装的：自带的那份能用就是它（软链）；用不了时，发布包说它哪里不对、重跑 install 会处理，
    git 形态给官方装法。"""
    own = own_herdr()
    if own:
        return (str(own.path), None) if own.on_path else (None, path_note(own.path.parent))
    bundled = bundled_herdr()
    if bundled or not is_release_pkg(PKG_ROOT):
        return (str(bundled), None) if bundled else (None, official)
    blocker = bundled_blocker()
    if blocker:
        # 发布包不走官方安装脚本（plan_bundled_herdr），--install-deps 替你装那半句在这里不成立：只给官方命令，同 plan_bundled_herdr
        return None, f"{blocker}。自己装一份命令行版：{HERDR_INSTALL_CMD}（或 {HERDR_BREW_CMD}）"
    pin = herdr_pin()
    wrong = PIN_PROBLEM.get(pin_state(pin), f"在、校验值对得上，但软链 {disp(HERDR_LINK)} 不在")
    return None, (f"drover 自带的 herdr {pin.version}（{disp(pin.path)}）{wrong}：重跑 install（{RERUN_CMD}，或 "
                  "~/.drover/bin/drover update）会处理——对不上的挪到旁边、重新取一份，软链不在就建")


def check_deps(hosts: list) -> list:
    """依赖一览。缺的给出官方装法：herdr、选定宿主缺的命令行，重跑 install 加 --install-deps 会替你装；git、python3 要管理员
    权限或弹系统框，只给命令。claude / codex 照旧至少有一个才算齐，选定的宿主缺了在那一行的装法里写出来。herdr 那一行见
    herdr_dep。"""
    hints = {"herdr": f"{HERDR_INSTALL_CMD}（或 {HERDR_BREW_CMD}；运行 {rerun('--install-deps')}会替你装）",
             "git": GIT_HINT.get(platform.system(), "用系统的包管理器装 git"),
             "python3": "xcode-select --install、brew install python，或 https://www.python.org/downloads/"}
    rows = []
    for t in REQUIRED_TOOLS:
        path, hint = herdr_dep(hints[t]) if t == "herdr" else (shutil.which(t), None)
        rows.append({"name": t, "required": True, "path": path, "hint": hint or (None if path else hints[t]), "note": None})
    # 机器上有桌面版 Herdr 时在 herdr 那一行下面说明（note：每行都有这个键，没有要说的是 None）
    rows[REQUIRED_TOOLS.index("herdr")]["note"] = desktop_note(bool(herdr_bin())) or None
    agents = [f"{t}（{shutil.which(t)}）" for t in HOSTS if shutil.which(t)]
    rows.append({"name": "claude / codex（至少一个）", "required": True, "path": "，".join(agents) or None,
                 "hint": host_cli_hint(hosts, agents), "note": None})
    rows += [{"name": t, "required": False, "path": shutil.which(t), "hint": None, "note": None} for t in OPTIONAL_TOOLS]
    return rows


def print_deps(deps: list) -> None:
    """--check 的"依赖"一栏：每样一行，缺的下面给装法，有要说明的再给一行提示。"""
    print("依赖：")
    for d in deps:
        mark = "✓" if d["path"] else ("✗" if d["required"] else "-")
        kind = "必需" if d["required"] else "可选"
        print(f"  [{mark}] {d['name']}（{kind}）：{d['path'] or '没找到'}")
        if d["hint"]:
            print(f"      装法：{d['hint']}")
        if d["note"]:
            print(f"      提示：{d['note']}")
    print()


def host_cli_hint(hosts: list, agents: list) -> Optional[str]:
    """--check 里 claude / codex 那一行的装法：选定的宿主缺了逐个写出来；都不缺、但一个宿主命令都没有时列两个的官方命令。"""
    missing = [host_missing_hint(h) for h in hosts if not shutil.which(h)]
    return "；".join(missing) or (None if agents else agent_install_hint())


def host_missing_hint(host: str) -> str:
    """选定的宿主命令行不在 PATH 上：装了只是目录不在 PATH 里的说 PATH，没装的给官方命令。"""
    off, info = host_cli_off_path(host), AGENT_INSTALL[host]
    return (path_note(off.parent, host) if off else
            f"选定的宿主 {host} 没装：{info['cmd']}（或 {info['alt']}；运行 {rerun('--install-deps')}会替你装）")


def verdict_of(st: Step) -> str:
    if st.level == "fail":
        return "fail"
    if st.level == "warn" or st.run is not None:
        return "warn"
    return "ok"


def cmd_check(args: argparse.Namespace) -> int:
    state = load_state()
    hosts = parse_hosts(args.host) or [h for h in HOSTS if h in (state.get("hosts") or [])]
    why = f"--host {args.host}" if args.host else f"安装记录 {disp(STATE_FILE)}"
    if not hosts:
        hosts, why = pick_hosts(args)
    mode = pick_mode(args.mode, state.get("mode") or ("copy" if (INSTALL_ROOT / COPY_MARKER).is_file() else "link"))
    ctx = make_ctx(args, hosts, mode, checking=True)
    steps = build_plan(ctx)
    deps = check_deps(hosts)
    marks = {"ok": "✓", "warn": "!", "fail": "✗"}
    verdicts = [verdict_of(s) for s in steps]
    deps_ok = all(d["path"] for d in deps if d["required"])
    ok = deps_ok and "fail" not in verdicts
    if args.json:
        emit_json("check", ctx, steps, ok, verdicts=verdicts, deps=deps)
        return 0 if ok else 1
    print_header("drover install --check", ctx, why)
    print_deps(deps)
    print("安装状态：")
    for st, v in zip(steps, verdicts):
        print_step(0, 0, st, show_result=False, verdict=marks[v])
    bad = [s.label for s, v in zip(steps, verdicts) if v == "fail"]
    missing = [d["name"] for d in deps if d["required"] and not d["path"]]
    print()
    if ok:
        warn = [s.label for s, v in zip(steps, verdicts) if v == "warn"]
        print("结果：安装完整" + (f"；有提示：{'、'.join(warn)}" if warn else "") + "。")
    else:
        parts = ([f"缺必需依赖：{'、'.join(missing)}"] if missing else []) + ([f"没装对：{'、'.join(bad)}"] if bad else [])
        print("结果：" + "；".join(parts) + f"。按上面每项的「要做」处理，或重跑 {rerun()}。")
    return 0 if ok else 1


# ---------------------------------------------------------------- --uninstall


def drover_link(p: Path, state: dict) -> bool:
    """p 是不是指向 drover 的软链（指向安装位置、当前包、安装记录里的源，或者指向的就是一份 drover 包）。"""
    if not p.is_symlink():
        return False
    roots = {INSTALL_ROOT, PKG_ROOT}
    if state.get("source"):
        roots.add(Path(state["source"]))
    pointed = link_points_to(p)
    if any(pointed == r or r in pointed.parents for r in roots):
        return True
    if p.exists():
        real = p.resolve()
        resolved = {r.resolve() for r in roots if r.exists()}
        return any(real == r or r in real.parents for r in resolved) or is_drover_pkg(real)
    return False


def unplan_link(key: str, label: str, path: Path, state: dict) -> Step:
    if not (path.exists() or path.is_symlink()):
        return Step(key, label, disp(path), "不存在")
    if drover_link(path, state):
        return Step(key, label, disp(path), f"软链 → {disp(os.readlink(path))}", action="删除软链", run=path.unlink)
    return Step(key, label, disp(path), "不是指向 drover 的软链", action="不动（不是 install 装的）", level="warn")


def unplan_bin(state: dict) -> Step:
    """CLI 入口：删软链；~/.drover/bin 删完是空目录时一并删掉（里面还有别的文件就留着）。"""
    st = unplan_link("bin", "drover CLI 入口", BIN_LINK, state)
    if st.run is None:
        return st

    def run() -> None:
        BIN_LINK.unlink()
        parent = BIN_LINK.parent
        if parent.is_dir() and not os.listdir(parent):
            parent.rmdir()
    st.action, st.run = f"删除软链（{disp(BIN_LINK.parent)} 空了就一并删）", run
    return st


def unplan_created(key: str, label: str, path: Path, state: dict) -> Step:
    """install 新建的文件 / 软链 / 目录（安装记录里有）才删；原来就有的不动。"""
    if not (path.exists() or path.is_symlink()):
        return Step(key, label, disp(path), "不存在")
    if str(path) not in (state.get("created") or []):
        return Step(key, label, disp(path), "原来就有（不是 install 新建的）", action="不动")
    if path.is_dir() and not path.is_symlink():
        if sorted(os.listdir(path)) != ["SKILL.md"]:
            return Step(key, label, disp(path), "install 新建的目录，但里面多了别的文件", action="不动", level="warn")
        return Step(key, label, disp(path), "install 新建的目录", action="删除", run=lambda: shutil.rmtree(path))

    def run() -> None:
        path.unlink()
        parent = path.parent
        if path.name == "SKILL.md" and parent.is_dir() and not os.listdir(parent):
            parent.rmdir()
    return Step(key, label, disp(path), "install 新建的", action="删除", run=run)


def unplan_rules(key: str, label: str, path: Path, state: dict) -> Step:
    recorded = (state.get("added_rules") or {}).get(str(path), [])
    data, err = read_json(path)
    if data is None:
        return Step(key, label, disp(path), err or "不存在", action="不动", level="warn" if err else "ok")
    allow = (data.get("permissions") or {}).get("allow") if isinstance(data.get("permissions"), dict) else None
    present = [r for r in recorded if isinstance(allow, list) and r in allow]
    if not present:
        state_text = "安装记录里没有 install 加过的规则（原来就有的不删）" if not recorded else "install 加的规则已经不在"
        return Step(key, label, disp(path), state_text)
    created = str(path) in (state.get("created") or [])

    def run() -> str:
        cur, cur_err = read_json(path)
        if cur_err or cur is None:
            raise RuntimeError(cur_err or "文件不见了")
        cur_allow = cur["permissions"]["allow"]
        cur["permissions"]["allow"] = [r for r in cur_allow if r not in present]
        if created and only_skeleton(cur):
            path.unlink()
            return "删完规则后文件是空的（install 新建的），一并删除"
        write_json(path, cur)
        return f"删了 {len(present)} 条"

    return Step(key, label, disp(path), f"install 加过 {len(present)} 条", action="删掉这几条：" + "、".join(present),
                run=run, fs=path, backup=None if created else backup_target(path), backup_how="copy")


def only_skeleton(data: dict) -> bool:
    """撤完之后只剩空架子（空的 permissions.allow、空的 hooks）：install 新建的 settings 文件可以整个删掉。"""
    rest = dict(data)
    if rest.get("permissions") == {"allow": []}:
        rest.pop("permissions")
    if rest.get("hooks") == {}:
        rest.pop("hooks")
    return rest == {}


def hook_commands_in(path: Path, events: Optional[list] = None) -> set:
    """settings 文件里 hooks.<event>（events 为 None 时所有事件）下的全部命令。"""
    data, _ = read_json(path)
    hooks = (data or {}).get("hooks")
    if not isinstance(hooks, dict):
        return set()
    have = set()
    for event, groups in hooks.items():
        if events is None or event in events:
            have |= {h.get("command") for _, h in iter_hooks(groups if isinstance(groups, list) else [])}
    return have


def present_hooks(path: Path, commands: list) -> list:
    """commands 里还在 path 的 hooks（任何事件）里的那些。"""
    have = hook_commands_in(path)
    return [c for c in commands if c in have]


def unplan_hook(state: dict, spec: HookSpec) -> Step:
    """只撤安装记录里 install 加的那一项 hook（原来就有的、别的 hook 不动）；这个事件、hooks 撤空了就去掉，
    不留空结构；文件是 install 新建的、撤完只剩空架子时整个删掉。"""
    key, label, path = spec.key, spec.label, CLAUDE_SETTINGS
    recorded = recorded_hooks(state, path)
    data, err = read_json(path)
    if data is None:
        return Step(key, label, disp(path), err or "不存在", action="不动", level="warn" if err else "ok")
    groups, err = event_groups(data, spec.event)
    if err:
        return Step(key, label, disp(path), err, action="不动", level="warn")
    have = hook_commands_in(path, [spec.event])
    present = [c for c in recorded if c in have]
    if not present:
        state_text = "安装记录里没有 install 加过的 hook（原来就有的不删）" if not recorded else "install 加的 hook 已经不在"
        return Step(key, label, disp(path), state_text)
    created = str(path) in (state.get("created") or [])

    def run() -> str:
        cur, cur_err = read_json(path)
        if cur_err or cur is None:
            raise RuntimeError(cur_err or "文件不见了")
        cur_groups, cur_err = event_groups(cur, spec.event)
        if cur_err:
            raise RuntimeError(cur_err)
        if spec.event not in cur.get("hooks", {}):
            return "已经不在了，不用删"
        removed = 0
        kept_groups = []
        for g in cur_groups:
            if isinstance(g, dict) and isinstance(g.get("hooks"), list):
                kept = [h for h in g["hooks"] if not (isinstance(h, dict) and h.get("command") in present)]
                removed += len(g["hooks"]) - len(kept)
                if not kept and g["hooks"]:
                    continue  # 组里只有 drover 这一项：整组去掉
                g["hooks"] = kept
            kept_groups.append(g)
        if kept_groups:
            cur["hooks"][spec.event] = kept_groups
        else:
            cur["hooks"].pop(spec.event, None)
            if not cur["hooks"]:
                cur.pop("hooks")
        if created and only_skeleton(cur):
            path.unlink()
            return "删完 hook 后文件是空的（install 新建的），一并删除"
        write_json(path, cur)
        return f"删了 {removed} 项"

    return Step(key, label, disp(path), f"install 加过这一项（{spec.where()}）",
                action="删掉这一项：" + "、".join(present), run=run, fs=path,
                backup=None if created else backup_target(path), backup_how="copy")


def unplan_routing(ws: Path, state: dict) -> Step:
    key, label, path = "routing", "主工作台路由区块", ws / "AGENTS.md"
    if not path.exists():
        return Step(key, label, disp(path), "不存在")
    text = path.read_text()
    try:
        new = strip_block(text)
    except BlockError as exc:
        return Step(key, label, disp(path), str(exc), action="不动", level="fail")
    if new == text:
        return Step(key, label, disp(path), "没有 drover 区块")
    if not new.strip() and str(path) in (state.get("created") or []):
        return Step(key, label, disp(path), "有区块；文件是 install 新建的", action="删除区块后文件为空，一并删除",
                    run=path.unlink)
    return Step(key, label, disp(path), "有区块", action="删除区块（区块外内容不动）", run=lambda: path.write_text(new))


def unplan_claude_md(ws: Path, state: dict) -> Step:
    key, label, path = "claude-md", "主工作台 CLAUDE.md", ws / "CLAUDE.md"
    if not path.exists():
        return Step(key, label, disp(path), "不存在")
    if str(path) in (state.get("created") or []) and path.read_text().strip() == CLAUDE_MD_LINE:
        return Step(key, label, disp(path), f"install 新建的，只有 {CLAUDE_MD_LINE}", action="删除", run=path.unlink)
    return Step(key, label, disp(path), "原来就有或改过", action="不动（@AGENTS.md 这行留着无害）")


def pkg_target_fate(link: Path) -> str:
    """卸载删 ~/.drover/pkg 这个软链时，它指向的目录会怎样（写进那一项的动作里，说的要和实际做的一样）：落在 unplan_releases
    整个删的目录里的（发布包解在 ~/.drover/releases/<版本>/）随那一项一起删，那一项紧跟在这一项后面；别处的（git clone、解在
    别处的发布包）不动。那两个目录本身是软链时那一项只删软链，指向的东西不算在里面。"""
    real = Path(os.path.realpath(link))
    for d in RELEASE_DIRS:
        inside = Path(os.path.realpath(d))
        if d.is_dir() and not d.is_symlink() and (real == inside or inside in real.parents):
            return f"指向的目录在 {disp(d)} 里，随下一项整个删"
    return "指向的目录不动"


def unplan_pkg(state: dict) -> Step:
    key, label, path = "pkg", "包目录", INSTALL_ROOT
    if not (path.exists() or path.is_symlink()):
        return Step(key, label, disp(path), "不存在")
    if path.is_symlink():
        if drover_link(path, state):
            return Step(key, label, disp(path), f"软链 → {disp(os.readlink(path))}",
                        action=f"删除软链（{pkg_target_fate(path)}）", run=path.unlink)
        return Step(key, label, disp(path), "软链指向的不是 drover", action="不动", level="warn")
    if (path / COPY_MARKER).is_file() and path.resolve() != PKG_ROOT:
        return Step(key, label, disp(path), "drover 复制的副本（copy 安装）", action="删除副本",
                    run=lambda: shutil.rmtree(path))
    if (path / COPY_MARKER).is_file():
        return Step(key, label, disp(path), "就是当前运行的这份副本", action="不动：从 clone 运行 --uninstall，或手动删除",
                    level="warn")
    return Step(key, label, disp(path), "实体目录，不是 drover 复制的", action="不动", level="warn")


def unplan_releases() -> Step:
    """卸载：解开的各版发布包（~/.drover/releases）和下到一半的文件（~/.drover/downloads）。这两个目录只有 drover 往里写，
    整个删；不看现在是哪种模式，改回 git 形态后留下的也删。发布包装的机器上没有 clone，卸载就是从包里跑的，正在运行的这一份
    也在里面，照删：脚本已经整个读进内存，这一项排在删 ~/.drover/pkg 软链之后，后面只剩删安装记录。"""
    key, label = "releases", "发布包目录"
    path = "、".join(disp(d) for d in RELEASE_DIRS)
    found = [d for d in RELEASE_DIRS if d.exists() or d.is_symlink()]
    if not found:
        return Step(key, label, path, "不存在")

    def how(d: Path) -> str:  # 说的和 remove_path 做的一样：软链只删软链，目录整个删
        return f"删除软链 {disp(d)}（指向的目录不动）" if d.is_symlink() else f"删除整个目录 {disp(d)}"

    def run() -> None:
        for d in found:
            remove_path(d)
    return Step(key, label, path, "在：" + "、".join(disp(d) for d in found),
                action="；".join(how(d) for d in found) + "（解开的各版发布包、下到一半的文件）", run=run)


def unplan_oncall_env(ctx: Ctx, state: dict) -> Step:
    """删 drover.env：路径取安装记录；没有记录时，插件装着才去问 config-dir（它会建目录）。同目录的 .env 不碰。"""
    key, label = "oncall-env", "drover.env（drover 给插件的配置）"
    recorded = (state.get("oncall") or {}).get("env")
    path = Path(recorded) if recorded else None
    if path is None and oncall_plugin(ctx):
        with contextlib.suppress(RuntimeError, OSError, subprocess.SubprocessError):
            path = oncall_config_dir() / ONCALL_ENV_NAME
    if path is None or not path.exists():
        return Step(key, label, disp(path) if path else f"<插件配置目录>/{ONCALL_ENV_NAME}", "不存在")
    return Step(key, label, disp(path), "drover 写的", action="删除（同目录的 .env、飞书配对不碰）", run=path.unlink)


def unplan_oncall_plugin(ctx: Ctx, state: dict) -> Step:
    """插件本身：安装记录里记着是 drover 装的才卸；原来就有的（用户自己装的、本地链接的）不动。"""
    key, label = "oncall-plugin", "herdr-oncall（drover 内置的通知插件）"
    path = f"herdr 插件 {ONCALL_PLUGIN_ID}"
    ours = bool((state.get("oncall") or {}).get("installed_by_drover"))
    plugins = oncall_plugins(ctx)
    if plugins is None:
        if not ours:
            return Step(key, label, path, "安装记录里不是 drover 装的", action="不动")
        return Step(key, label, path, f"查不了：{ctx.oncall_list_error}", level="warn",
                    action=f"不动：herdr 能用后手动 herdr plugin uninstall {ONCALL_PLUGIN_ID}")
    plugin = oncall_plugin(ctx)
    if plugin is None:
        return Step(key, label, path, "没装")
    if not ours:
        return Step(key, label, path, f"已装 {plugin.get('version')}，原来就有（不是 drover 装的）", action="不动")

    def run() -> str:
        res = run_herdr(["plugin", "uninstall", ONCALL_PLUGIN_ID], timeout=ONCALL_INSTALL_TIMEOUT)
        if res.returncode != 0:
            raise RuntimeError(f"herdr plugin uninstall {ONCALL_PLUGIN_ID} 退出码 {res.returncode}："
                               f"{(res.stderr or res.stdout).strip()[:200]}")
        return "卸了（插件配置目录里的 .env、飞书配对 herdr 会留着，以后重装不用重新扫码）"

    return Step(key, label, path, f"已装 {plugin.get('version')}，是 drover 装的",
                action=f"执行 herdr plugin uninstall {ONCALL_PLUGIN_ID}", run=run)


def find_backups(state: dict, workspaces: list) -> list:
    dirs = [CLAUDE_HOME, CLAUDE_HOME / "commands", CLAUDE_HOME / "skills" / "herdr", STATE_HOME,
            STATE_HOME / "bin", BACKUP_DIR / "codex-skills", CODEX_SKILLS]
    for ws in workspaces:
        dirs += [ws, ws / ".claude"]
    for record in ("path_block", "codex_block"):
        if state.get(record):
            dirs.append(Path(state[record]).parent)
    found = {Path(p) for p in (state.get("backups") or []) if Path(p).exists() or Path(p).is_symlink()}
    for d in dirs:
        if d.is_dir():
            found.update(d.glob("*.bak-drover-*"))
    return sorted(found)


def pruned_state(state: dict, hosts: list) -> dict:
    """部分卸载后剩下的安装记录：只留还在的新建文件和还在的规则；撤了 codex 就去掉 codex 函数那一段的记录（这次删了）。"""
    out = dict(state)
    out["hosts"] = hosts
    if "codex" not in hosts:
        out.pop("codex_block", None)
    out["created"] = [p for p in state.get("created") or [] if Path(p).exists() or Path(p).is_symlink()]
    rules = {}
    for path, added in (state.get("added_rules") or {}).items():
        data, _ = read_json(Path(path))
        allow = ((data or {}).get("permissions") or {}).get("allow") or []
        kept = [r for r in added if r in allow]
        if kept:
            rules[path] = kept
    out["added_rules"] = rules
    hooks = {}
    for path, cmds in (state.get("added_hooks") or {}).items():
        kept = present_hooks(Path(path), cmds)
        if kept:
            hooks[path] = kept
    out["added_hooks"] = hooks
    out["updated_at"] = datetime.datetime.now().isoformat(timespec="seconds")
    return out


def dep_remove_hint(name: str, path: str) -> str:
    """drover 替你装过的一样外部依赖怎么手动删。"""
    if name == "herdr":
        return f"先 herdr server stop（会结束所有正在跑的会话），再 rm {disp(path)}"
    if name in AGENT_INSTALL:
        return AGENT_INSTALL[name]["remove"].format(dir=disp(Path(path).parent))
    if name == "nvm":
        return NODE_REMOVE
    # node：nvm 原来就有，drover 只往里装了一个 Node
    return f". ~/.nvm/nvm.sh && nvm uninstall {NODE_INSTALL_VERSION}（nvm 原来就有，只删 drover 装的这个 Node）"


def deps_kept(state: dict) -> list:
    """--uninstall 不删的工具（你也可能单独用它们；删 herdr 还会断掉正在跑的会话）：名字、路径、手动删法。drover 替你装过的
    外部依赖（安装记录里的），加上发布包自带的那份 herdr（unplan_tools 不删它；没用过的那份手动删法只有 rm 那一步）。"""
    out = [{"name": name, "path": disp(path), "remove": dep_remove_hint(name, path)}
           for name, path in (state.get("deps_installed") or {}).items()]
    if os.path.lexists(HERDR_HOME):
        stop = f"先 {disp(HERDR_LINK)} server stop（会结束所有正在跑的会话），再 " if bundled_herdr_used() else ""
        out.append({"name": "herdr（drover 自带的那份）", "path": disp(HERDR_HOME),
                    "remove": f"{stop}rm -rf {disp(HERDR_HOME)}"})
    return out


def kept_deps_why(state: dict) -> str:
    """"没删的工具"那一行括号里的原因。"删 herdr 还会断掉正在跑的会话"只在列出来的 herdr 可能正跑着会话时才说：drover 替你
    装的那份，或者用过的自带那份（bundled_herdr_used）。"""
    stops = "herdr" in (state.get("deps_installed") or {}) or bundled_herdr_used()
    return "你也可能单独用它们" + ("；删 herdr 还会断掉正在跑的会话" if stops else "")


def print_kept_deps(state: dict, kept_deps: list, dry_run: bool) -> None:
    """卸载的文字输出里：drover 替你装过、没删的那几样和手动删法；PATH 那一段按记录删了（或 dry-run 里会删）也提一句。"""
    if not kept_deps:
        return
    print(f"drover 替你装过、没删的工具（{kept_deps_why(state)}）。不要了就手动删：")
    for d in kept_deps:
        print(f"  {d['name']}（{d['path']}）：{d['remove']}")
    if state.get("path_block"):
        print(f"  （drover 加进 shell 配置的 PATH 那一段{'会删掉' if dry_run else '已经删了'}：还要在新终端里直接用它们，"
              "就自己把目录加回 PATH）")


def unplan_rc_block(state: dict, record: str, key: str, label: str, marks: tuple) -> Step:
    """shell 配置里 drover 加的一段（record 是安装记录里的键：path_block、codex_block）：按安装记录只删这一段，其余内容不动
    （改之前备份）；文件是 install 新建的、删完只剩空的就整个删掉。删的时候按那一刻的内容算：PATH 和 codex 两段在同一个文件里
    时先后删，后删的那一项看到的是前一项删完的内容。"""
    recorded = state.get(record)
    if not recorded:
        return Step(key, label, "shell 配置", "安装记录里没有（drover 没加过）")
    path = Path(recorded)
    try:
        text = path.read_text() if path.is_file() else ""
    except OSError as exc:
        return Step(key, label, disp(path), f"读不了：{exc}", action="不动", level="warn")
    if strip_rc_block(text, marks) == text:
        return Step(key, label, disp(path), "没有 drover 加的那一段")
    created = str(path) in (state.get("created") or [])

    def run() -> str:
        new = strip_rc_block(path.read_text(), marks)
        if created and not new.strip():
            path.unlink()
            return "删完是空的（文件是 install 新建的），一并删除"
        path.write_text(new)
        return ""
    gone = created and not strip_rc_block(text, marks).strip()  # 现在就能看出删完是空的：不用备份
    return Step(key, label, disp(path), "有 drover 加的那一段" + ("；文件是 install 新建的" if created else ""),
                action="删掉这一段（其余内容不动；文件是 install 新建的、删完是空的就一并删除）", run=run,
                fs=None if gone else path, backup=None if gone else backup_target(path), backup_how="copy")


def cmd_uninstall(args: argparse.Namespace) -> int:
    state = load_state()
    installed = [h for h in HOSTS if h in (state.get("hosts") or [])] or list(HOSTS)
    remove = parse_hosts(args.host) or list(installed)
    remaining = [h for h in installed if h not in remove]
    workspace, repo_dirs, _, existing, err = resolve_config(args)
    workspaces = []
    # 没有配置主工作台时只看安装记录里的（不去猜哪个目录是主工作台）
    for w in list(state.get("workspaces") or []) + ([workspace] if workspace else []):
        if expand(w) not in workspaces:
            workspaces.append(expand(w))
    ctx = Ctx(hosts=remove, mode=state.get("mode") or "link", workspace=workspace, repo_dirs=repo_dirs,
              config_update={}, config_existing=existing, config_error=err, dry_run=args.dry_run, state=state)

    steps = []
    kept_deps = []  # drover 替你装过、卸载不删的外部依赖：只在整个卸载时列出来
    if "claude" in remove:
        steps.append(unplan_link("claude-command", "Claude Code 的 /drover 命令", CLAUDE_COMMAND, state))
        codex_uses_it = ("codex" in remaining and CODEX_HERDR_SKILL.is_symlink()
                         and link_points_to(CODEX_HERDR_SKILL) == CLAUDE_HERDR_SKILL.parent)
        if codex_uses_it:
            steps.append(Step("claude-herdr-skill", "Claude Code 的 herdr 技能", disp(CLAUDE_HERDR_SKILL),
                              "Codex 的 herdr 技能软链到它", action="保留"))
        else:
            steps.append(unplan_created("claude-herdr-skill", "Claude Code 的 herdr 技能", CLAUDE_HERDR_SKILL, state))
        steps.append(unplan_rules("claude-settings", "Claude Code 全局权限规则", CLAUDE_SETTINGS, state))
        steps.append(unplan_hook(state, CD_GIT_HOOK))
        steps.append(unplan_hook(state, SESSION_HOOK))
        steps.append(unplan_hook(state, PROMPT_HOOK))
        for ws in workspaces:
            steps.append(unplan_rules("workspace-settings", "主工作台权限规则", ws / ".claude" / "settings.local.json",
                                      state))
            steps.append(unplan_claude_md(ws, state))
    if "codex" in remove:
        steps.append(unplan_link("codex-skill", "Codex 的 drover 技能", CODEX_DROVER_SKILL, state))
        steps.append(unplan_created("codex-herdr-skill", "Codex 的 herdr 技能", CODEX_HERDR_SKILL, state))
        steps.append(unplan_rc_block(state, "codex_block", "codex-shell", "drover 加进 shell 配置的 codex 函数", CODEX_MARKS))
    if not remaining:
        kept_deps = deps_kept(state)
        steps += [unplan_routing(ws, state) for ws in workspaces]
        steps += [unplan_oncall_env(ctx, state), unplan_oncall_plugin(ctx, state)]
        steps.append(unplan_rc_block(state, "path_block", "shell-path", "drover 加进 shell 配置的 PATH", PATH_MARKS))
        steps.append(unplan_tools())
        steps.append(unplan_bin(state))
        steps.append(unplan_pkg(state))
        steps.append(unplan_releases())
        steps.append(Step("config", "本机配置", disp(CONFIG_FILE), "存在" if CONFIG_FILE.exists() else "不存在",
                          action="保留（重装时沿用；不要了可以手动删）"))
        if STATE_FILE.exists():
            steps.append(Step("state", "安装记录", disp(STATE_FILE), "存在", action="删除", run=STATE_FILE.unlink))
    elif STATE_FILE.exists():
        steps.append(Step("state", "安装记录", disp(STATE_FILE), f"装着 {' + '.join(installed)}",
                          action=f"改成只记 {' + '.join(remaining)}（共用的包、CLI 入口、路由区块留给它）",
                          run=lambda: write_json(STATE_FILE, pruned_state(state, remaining))))

    if not args.json:
        print(f"drover install --uninstall{' --dry-run' if args.dry_run else ''}（撤掉：{' + '.join(remove)}）")
        print(f"  安装记录：{disp(STATE_FILE) if state else '没有（按默认位置找 drover 的软链和区块）'}")
        if args.dry_run:
            print("  这是 dry-run：只打印计划，不删任何东西。")
        print()
    share_backups(steps)
    ok = execute(ctx, steps, quiet=args.json)
    backups = find_backups(state, workspaces)
    kept = [disp(CONFIG_FILE), f"任务记录 {disp(STATE_HOME)}/<slug>/", "worktree ~/.herdr/worktrees/",
            "herdr 的 agent 状态 hook（herdr integration）", "herdr-oncall 插件的 .env（飞书配对）",
            f"飞书发来的图片 {disp(STATE_HOME)}/oncall-images/"]
    if args.json:
        emit_json("uninstall-dry-run" if args.dry_run else "uninstall", ctx, steps, ok,
                  backups=[disp(b) for b in backups], kept=kept, kept_deps=kept_deps)
        return 0 if ok else 1
    print()
    print("保留不动：" + "、".join(kept))
    print_kept_deps(state, kept_deps, args.dry_run)
    if backups:
        print("备份（不自动还原；要还原就自己挪回原名）：")
        for b in backups:
            print(f"  {disp(b)}")
    print("没有删任何东西（dry-run）。" if args.dry_run else ("卸载完成。" if ok else "有失败项，见上面的结果。"))
    return 0 if ok else 1


# ---------------------------------------------------------------- 命令行

USAGE = ("python3 install.py [--host claude|codex|both] [--mode link|copy|release] [--workspace DIR] [--repo-dir DIR]... "
         "[--profile NAME|DIR] [--oncall|--no-oncall] [--install-deps] [--dry-run] [--check] [--uninstall] [--json]")

EPILOG = f"""\
一键安装，两种形态（入口都是 install.sh：先检查 macOS / Linux 和 git、python3（3.9+），缺了就给出官方安装命令并停下；
  都在就把参数原样交给 install.py）：
  发布包（不用 clone）  curl -fsSL https://github.com/fulanto/drover/releases/latest/download/install.sh | sh -s -- [同样的参数]
                       下最新的发布包、对校验值，解到 ~/.drover/releases/<版本>/，把钉住版本的 herdr 放到
                       ~/.drover/tools/herdr/<版本>/herdr，再跑包里的 install.py（固定 release 模式）。不用自己装 herdr。
  git clone            clone 之后在包根目录跑 ./install.sh [同样的参数]（开发 drover、跟 main 的用它；link / copy 模式）。

主工作台（--workspace）：你平时放各个仓库、开主会话的目录，没有默认值，也不给建议值。首次安装（config.json 里还没有
  workspace）不传 --workspace 时：交互终端里问一句（空输入再问；Ctrl-D 退出码 2，Ctrl-C 退出码 130，都是什么都不装）；
  非交互（agent 的 shell、管道、CI、--json）不问，退出码 2，提示里给出 --workspace 的写法（--json 时输出带 error）。
  已有 config.json 的 workspace 照旧沿用、不问；--check、--uninstall 不问。--repo-dir 默认就是 workspace。
  不能是家目录或它的上级目录（含 /；按解析后的真实路径比，~、相对路径、末尾斜杠、软链都算）：Claude Code 会从当前目录
  往上找 CLAUDE.md、Codex 会加载 AGENTS.md，设在这里 drover 的路由规则会进到家目录下的所有会话，
  <workspace>/.claude/settings.local.json 也会落进 ~/.claude/。--workspace、已有 config.json 是这样时安装和 --dry-run
  都拒绝（退出码 2，什么都不写），交互输入这样的目录时说明原因再问；--check 只提示（!）；--uninstall 照常撤。

系统：这一版完整支持 macOS；Linux 能装，但没有实测；Windows 暂不支持（原生 Windows 上 drover 起不来：用到了只有 Unix 才有的
  文件锁和终端控制），想先试的可以在 WSL2 的 Ubuntu 里按 Linux 的方式装（未实测）。

缺依赖时（一次装齐）：往 ~/.drover 以外装的几样——herdr（只在从 git clone 装、link / copy 方式时；用发布包装的 herdr 跟着
  包走，见下面 herdr 那一条，不用 --install-deps）、选定宿主缺的那个命令行（claude / codex）、接飞书（--oncall）时没有的
  Node——共用一次同意：交互终端里正式安装前一句 [Y/n] 问完（列出这次要装的几样，直接回车算同意；答 n 只给命令）；
  加 --install-deps 不问直接装；非交互（agent 的 shell、管道、CI、--json，drover update 重跑 install 也是）不装、只给命令。
  都是官方安装脚本、都装在家目录、都不用 sudo；dry-run 里每一样写清要跑的命令、装到哪、改不改 shell 配置。
  顺序：这几样和 PATH 放在计划最前面（PATH → herdr → claude / codex → Node），再 drover 自己的各项（最后一项是安装记录）；
  验收工具（见下文"安装布局"末尾）放在整个计划的最后：最慢、装不上也只是警告，放最后，被打断时 drover 自己的各项已经装好。
  测试或内网镜像可以用环境变量换掉安装命令：DROVER_HERDR_INSTALLER、DROVER_CLAUDE_INSTALLER、DROVER_CODEX_INSTALLER、
  DROVER_NODE_INSTALLER（照样交给 sh -c 执行）。
  PATH                 装依赖的目录（~/.local/bin，或 $HERDR_INSTALL_DIR、$CODEX_INSTALL_DIR）不在 PATH 里、这次要往里装东西或者
                       里面已经有 herdr / claude / codex 时，计划的第一项：在同一次同意里往 shell 启动文件末尾加一段带
                       "# >>> drover PATH >>>" 标记的块（目录已在 PATH 里就不加，source 两次不叠加；改之前备份；dry-run 写清
                       文件和这几行），装完开一个新终端，herdr 和 herdr pane 里的 claude / codex 都能按名字找到。写哪个文件：
                       zsh 是 $ZDOTDIR/.zshrc（默认 ~/.zshrc，login 和非 login 的交互 shell 都读）；bash 在 macOS 上是
                       ~/.bash_profile（或已有的 ~/.bash_login、~/.profile：终端 App 和 herdr 的 pane 在 macOS 上都起 login
                       shell），Linux 上是 ~/.bashrc（两边都是非 login 的交互 shell）；别的 shell 只提示。同一次运行里后面的安装
                       命令 PATH 里也带上这些目录，Codex 的安装脚本就不再往 profile 加它自己那段。--uninstall 只删这一段。
                       没同意、非交互（含 drover update）不加，只提示。
                       drover 自己的入口目录 ~/.drover/bin 不在 PATH 里时也加进同一段（同一次同意），新开的终端里就能直接敲
                       {START_SHORT}。只缺它时不算提示：完整路径 {START_CMD} 照样能用，非交互重跑（drover update）的
                       退出码不变、也不多出提示，--check 不查它，"下一步"里给完整路径和自己加 PATH 的写法。
                       用发布包自带的那份 herdr 时，它的软链所在的 ~/.drover/tools/herdr/bin 也进同一段，同样只缺它不算提示，
                       而且写成加在 PATH 末尾（export PATH="$PATH:…"，别的目录是加在最前）：以后自己装了 herdr，按名字敲到
                       的是自己那份。没加时"下一步"里的 herdr 写完整路径 ~/.drover/tools/herdr/bin/herdr。
                       交互终端里这次要问的只有 shell 配置（这一段、下一条的 codex 函数；没有要装的）时，问的是"现在加吗"：
                       每一处写明往哪个文件加什么、加了以后怎样、不加会怎样
  codex 函数           选了 codex 宿主时，同一次同意里往同一个 shell 启动文件末尾加一段带 "{CODEX_BLOCK_BEGIN}" 标记的 codex
                       函数：只在 Herdr 的窗口里（HERDR_ENV=1）、只对打开对话界面的用法（codex、codex "提示词"、只带选项的、
                       codex resume / fork / agents）在最前面加 --no-daemon，已带 --no-daemon 或 --remote 的不加；Herdr 外面、
                       codex exec、login 这类原样；你自己定义了 codex 函数的以你的为准。不加的话 Herdr 窗口里手敲的 codex 连
                       Codex 的共享后台服务，drover 认不出它在哪个窗口、当不了主会话。改之前备份；内容旧了和没有一样；没同意、
                       非交互（含 drover update）不加，只提示；已装的机器补加：{RERUN_CMD} --host codex，同意，开新终端。
                       --uninstall（含 --host codex）只删这一段。fish 这类 shell 只提示自己敲 codex --no-daemon
  herdr                drover 用的是命令行版 herdr（官网叫 Herdr TUI，命令 herdr），不是桌面版（Herdr app）：两个互不相通，
                       装了桌面版机器上也没有 herdr 命令。认出机器上有桌面版（或只有它的内核 herdr-core）时，计划里这一项的
                       现状、"下一步"、--check 的依赖栏会说明，不动桌面版：从 git clone 装时照旧另装命令行版（官方脚本，见
                       下面），用发布包装的用包自带的那份。
                       用哪一份（和 drover CLI 同一个顺序）：PATH 上的 → 官方安装目录里的 → drover 自带的那份（软链
                       ~/.drover/tools/herdr/bin/herdr）。自己装了 herdr 的机器用自己那份，自带的放着不用、不核对。
                       发布包、机器上没有自己的 herdr：用包自带的，不跑官方脚本、不用问。入口脚本已经把钉的版本放在
                       ~/.drover/tools/herdr/<版本>/herdr，这一项只核对（RELEASE.json 里这个系统的 sha256），对得上就建软链
                       bin/herdr → ../<版本>/herdr（软链已经指向别的版本、那个文件还在就不动，换版本由 {START_SHORT} 在起
                       Herdr 后台之前做）。不在或对不上（比如手工跑过 herdr update）：把它挪到旁边
                       （herdr.bak-drover-<时间>，不删），回头调包里的 install.sh --fetch --version <这一版> 重新取，取回来
                       再核对；还不对、取不回来算这一项失败（退出码 1），提示里写怎么办。--check 只看不取：不在或对不上时
                       依赖栏 herdr 那一行算缺，装法写重跑 {RERUN_CMD}。RELEASE.json 里没有这个系统的校验值：这一项失败，
                       不回落到官方脚本。
                       git clone、没有 herdr：上面那个软链在就用它（只认不核对）；都没有才走官方脚本——
                       官方脚本 curl -fsSL https://herdr.dev/install.sh | sh：装到 ~/.local/bin（或 $HERDR_INSTALL_DIR），
                       脚本本身不改 shell 配置（PATH 见上一条）。装完在同一次运行里接着生成 herdr 技能、装状态 hook。
                       必需项：没装上（或没让装）算这一项失败，其余照装，退出码 1。安装命令失败时这一项的提示里写怎么办
                       （常见是网络慢：脚本限 120 秒下完约 30 MB）：同样的参数重跑一次，只补没装上的；或者先自己
                       brew install herdr 再重跑
  claude / codex       只装 --host 选的、又没装的那个。Claude Code：curl -fsSL https://claude.ai/install.sh | bash（启动器
                       ~/.local/bin/claude，脚本本身不改 shell 配置）；Codex：curl -fsSL https://chatgpt.com/codex/install.sh | sh
                       （~/.local/bin/codex；脚本进程的 PATH 里没有 ~/.local/bin 时它会往 shell 配置末尾追加一段带标记的 PATH，
                       关不掉——drover 先加了 PATH 时它看到已在 PATH 里就不加；带 CODEX_NON_INTERACTIVE=1，不在终端里问要不要
                       马上启动）。
                       装不上只提示，drover 的入口照样装，退出码不变。登录要你自己来：claude 第一次运行时按浏览器提示登录，
                       codex 先 codex login。两个都没检测到、又没传 --host 时退出码 2（提示用 --host 说要哪个）。
  Node                 只在接飞书、本机一个 node 都没有时：nvm 官方脚本（v0.40.8，PROFILE=/dev/null 不改 shell 配置）装到
                       ~/.nvm，再 nvm install 22。本机有 node 但低于 18 时只提示升级（插件先用 PATH 上的 node，nvm 装的用不上）。
                       没装上照现在的规则：Node 这一项和插件那一项失败，其余照装，退出码 1
  git / python3        install.sh 检查并给出装法后停下（要管理员权限或弹系统框，不替你装）；--check 也会列出来。
  装完之后：敲一条命令开主会话，"下一步"里有编号步骤（在终端里运行 {START_CMD}，~/.drover/bin 在 PATH 上的终端里
  直接敲 {START_SHORT}——是在终端里敲这条命令，不是打开桌面应用。它把 Herdr 开起来、在主工作台起好 claude / codex 主会话
  （两个都装了时先问你起哪个、选了才起，不想被问带 --kind claude 或 --kind codex）、批掉信任框、把终端接进去；主会话已经
  开着就直接接进去。要你自己做的：第一次登录（claude 按浏览器提示，codex 先 codex login）、MCP 之类它不认的弹窗、
  ctrl+b q 离开、下次回来敲同一条命令）。

安装布局（link / copy / release 只有第一项不同）：
  ~/.drover/pkg                          包根目录。link：软链到这份 clone；copy：复制一份（排除 .git、__pycache__ 等）；
                                         release：软链到这份发布包（install.sh 解在 ~/.drover/releases/<版本>/）
  ~/.drover/bin/drover                   drover CLI，软链到 ~/.drover/pkg/bin/drover
  ~/.drover/config.json                  workspace、repo_dirs、profile、oncall（--oncall 记 true、--no-oncall 记 false）。首次安装时写入（workspace 见上文）；已有时
                                         不覆盖，除非显式传 --workspace / --repo-dir / --profile / --oncall / --no-oncall（只改传了的那个键，
                                         改之前备份）
  ~/.drover/drover-install.json          安装记录（装了哪些宿主、新建的文件、加的规则和 hook、备份、drover 替你装过的外部依赖、
                                         往哪个 shell 启动文件加过 PATH、codex 函数，都装好时的提交 installed_commit；--uninstall 按它撤）
  ~/.drover/<slug>/                      每个任务一个目录（drover CLI 写，install 不碰）；baselines/、locks/ 同理
  Claude Code（--host 含 claude）：
    ~/.claude/commands/drover.md         软链到 ~/.drover/pkg/flow/dispatch.md（/drover 命令）
    ~/.claude/skills/herdr/SKILL.md      没有时用 herdr --skill 的输出写一份
    ~/.claude/settings.json              permissions.allow 追加 drover heavy（只放行它：这里对所有会话生效，含 worker；
                                         ~ 和完整路径两种写法各一条；以前加的整个 drover CLI 换掉）、~/.drover 和
                                         ~/.herdr/worktrees 读写、herdr agent / pane / worktree / workspace list / tab list / status；
                                         hooks.PreToolUse 加一项 cd+git 拦截 hook（matcher Bash，跑装好的包里的
                                         ~/.drover/pkg/hooks/cd_git_guard.py，timeout 5 秒）：拒绝同一条里有 cd 又有 git
                                         的命令（不分先后），提示改成 git -C <目录> …。这种命令会触发 Claude Code 内置的强制确认
                                         （没法加白名单、每次都要人批），子代理最爱这么写。已有的其他 hook 原样保留；
                                         hooks.SessionStart 加一项主会话登记 hook（不设 matcher，跑
                                         ~/.drover/pkg/bin/drover main-register --hook，timeout 15 秒）：把主会话在
                                         herdr 里改名为 drover（飞书 oncall 按这个名字认主会话；/clear、退出重开会被
                                         herdr 清掉，所以每次会话开始都登记），不是主会话的直接跳过；
                                         hooks.UserPromptSubmit 加一项主会话读新规则 hook（不设 matcher，跑
                                         ~/.drover/pkg/bin/drover rules --hook，timeout 10 秒）：自动更新改了 AGENTS.md
                                         里的 drover 规则时，把改动跟着用户的下一条消息送进主会话（不用 /clear）；
                                         主会话的追踪（watch --main）没在跑时送一句提醒让它先挂上；不是主会话时什么都
                                         不输出，是主会话、规则没变、追踪挂着时也不输出
    <workspace>/.claude/settings.local.json  追加整个 drover CLI（同样两种写法；主会话、编排者在主工作台里起）、Skill(drover)、
                                             Skill(herdr)、Bash(herdr workspace *)、Bash(herdr tab *)
    <workspace>/CLAUDE.md                含一行 @AGENTS.md（没有就新建 / 追加）
    herdr integration install claude     claude 的状态 hook 不是 current 时执行
  Codex（--host 含 codex；设了 CODEX_HOME 时用它代替 ~/.codex）：
    ~/.codex/skills/drover               软链到 ~/.drover/pkg/codex/skills/drover（$drover 技能）
    ~/.codex/skills/herdr                没有时：有 ~/.claude/skills/herdr 就软链过去，否则用 herdr --skill 写一份
    herdr integration install codex      codex 的状态 hook 不是 current 时执行
    ~/.codex/config.toml                 sandbox_mode 不是 danger-full-access 时只提示，不改；装完之后的主工作台 AGENTS.md 比
                                         Codex 的读取上限（顶层的 project_doc_max_bytes，没设是 32768 字节）大时也只提示、
                                         不改：Codex 把超出的规则直接丢掉，提示里写着文件多大、上限多少、该加哪一行
    shell 启动文件末尾的 codex 函数      同意了才加（见上面"codex 函数"那一条）
                                         （Codex 不装主会话登记 hook 和读新规则 hook：codex 的 SessionStart 第一条消息时
                                         才跑，新 hook 还要手动信任；Codex 主会话按路由规则在
                                         第一条消息时跑 drover main-register，每条消息看 board --json 的 drover 字段）
  两边共用：
    <workspace>/AGENTS.md                <!-- drover:routing:begin --> … <!-- drover:routing:end --> 区块，由
                                         flow/routing.md 渲染。已有区块就整段替换，区块外内容不动；文件不存在就新建；
                                         有内容但没有标记时追加到末尾，并提示检查重复
  飞书 oncall（drover 内置的 herdr-oncall 插件，选装：--oncall 装并记进 config.json，--no-oncall 不装（已装的插件不卸）；
  都没传过时，已经接上的照旧（安装记录里有 oncall、或者 herdr 里装着插件：drover update 照旧保留、照旧更新），其余不装）：
    Node                                 一个 node 都没有：用 nvm 装 Node 22 到 ~/.nvm（见上文"缺依赖时"）；低于 18 插件跑不了
                                         （算失败，只提示升级），18～21 收不到飞书回复（提示）
    herdr plugin com.codreamer.herdr.oncall
                                         没装时执行 {herdr_plugin_cmd(*oncall_install_args())}。
                                         GitHub 旧版（低于 {ONCALL_MIN_VERSION}）跟 stable 的执行 herdr plugin update {ONCALL_PLUGIN_ID} --yes，
                                         其余重新装到 stable。装后重查版本，升级时还核实接收程序，只在归属会话补重启。
                                         本地链接、在 herdr 里被禁用、插件自己的开关关着的都只提示，不更新
    <插件配置目录>/drover.env            herdr plugin config-dir 给的目录；整份覆盖（主会话名、编排者前缀、升级阈值、
                                         不引用的飞书消息送主会话、主会话只推飞书提问的回答和以【转达】开头的转达）。
                                         同目录的 .env（飞书配对、密钥）不读不写
    插件这一项失败（访问不了 GitHub、没有 Node、herdr 没在运行）只记这一项失败，其余照装，退出码 1
    在交互终端里装、接了飞书、插件装好且版本够、飞书还没配对时：装完问一句"现在用飞书扫码配对吗？[Y/n]"（默认是）：发起配对，
    打印配对链接（有 qrencode 就在终端里画二维码；Mac 桌面也会弹二维码），等你扫码确认（最多 5 分钟，Ctrl-C 跳过），
    配上后发一条测试消息。已经配对过的只说一句"飞书已配对"。非交互（agent 帮装、管道、--json）不问，只在"下一步"里
    提示 ~/.drover/bin/drover oncall pair；没接飞书、也没选过的，"下一步"里提示可以加 --oncall
  ~/.claude/commands/、~/.codex/skills/ 下别的命令和技能（包括你自己写的）install 和 --uninstall 都不碰，也不备份。
  发布包自带的 herdr（只在发布包形态、机器上没有自己的 herdr 时用，见上文"缺依赖时"的 herdr）：
    ~/.drover/tools/herdr/<版本>/herdr   钉住版本的 herdr 程序，入口脚本放的；install 只核对
    ~/.drover/tools/herdr/bin/herdr      正在用的那一份：相对软链 → ../<版本>/herdr
  验收工具（默认装；config.json 写 "quality_tools": false 或环境变量 DROVER_QUALITY_TOOLS=0 就不装、验收也不跑）：
    ~/.drover/tools/crapper、dryer       Robert C. Martin 的 crapper（圈复杂度）、dryer（重复代码），0BSD，钉提交：git clone 后切到
                                         钉的提交，用 Python 3.11+ 建 .venv，pip install --no-deps -e 工具和锁了版本的依赖
                                         （{' '.join(locked_reqs())}）、pip check，再照 drover 的
                                         调用方式真分析一段样例代码（分析不了算没装上）。条目验收跑 crapper，集成检查
                                         （accept --integration）跑 dryer。每个约 18MB；tree-sitter 语法包放
                                         ~/.drover/tools/grammars（装完的那次分析先下好 Python 的，别的语言第一次分析时再下）。
                                         计划阶段（含 --check）只读 .venv 里装着的版本，不联网：和锁的不一样（以前不锁版本时
                                         装坏的）就判为要重装，drover update、重跑 install 时按锁的版本重装
    Python 3.11+                         先找 PATH 上的 python3.14…python3.11、python3，再 uv python find；要版本够、还要建得了
                                         venv（Debian / Ubuntu 没装 python3-venv 的 python3 建不了，跳过它）。都没有就
                                         uv python install 3.12 --install-dir ~/.drover/tools/python --no-bin（不改 PATH）；
                                         连 uv 也没有就用钉了版本（{UV_VERSION}）的官方脚本装一份到 ~/.drover/tools/bin
                                         （UV_NO_MODIFY_PATH=1，不改 shell 配置）
    多大、多久                           本机有 3.11+：两个工具各约 18MB，加上装完自检时下好的语法包约 26MB，全新环境实测
                                         ~/.drover/tools 共 63MB、34 秒。本机没有 3.11+：再加 drover 自己的 Python 和 uv，
                                         全新环境实测共 179MB、71 秒（都是 macOS arm64 上测的，含 pip、uv、语法包的下载，随网速变）
    装不上（没网、没 Python、pip 失败、装完分析不了）只记警告：删掉半截的 .venv，install 退出码不变，验收时报"测不了"；
    ~/.drover/bin/drover update 或重跑 {rerun()}会按钉的版本补装（依赖按锁的版本）。装完自检时只是语法包从 GitHub 下不来
    （DownloadError）不算装坏：.venv 留着、只记警告，验收第一次分析时再下。
    这几项排在计划的最后（安装记录之后，它们不进安装记录；--uninstall 把 ~/.drover/tools 里这几样都删掉）。

--host 不给时自动判断：PATH 里有 claude 命令、或 ~/.claude 存在 → claude；PATH 里有 codex 命令、或 $CODEX_HOME
  （默认 ~/.codex）存在 → codex；都满足就都装。--check 不给 --host 时按安装记录里的宿主查。
--mode link / copy 是从 git clone 装时的方式（用发布包装的固定是 release，见下）。默认 link：~/.drover/pkg 软链到 clone，
  clone 留在本地；copy 复制一份副本，给不想保留 clone 的人。更新用 ~/.drover/bin/drover update：config.json 写了
  "update_channel": "main" 的拉 clone 的上游（只快进，clone 得还在）再重跑 install；没写的是默认的 release 通道，可能把安装
  换成发布包。
  release 是发布包（包根有 RELEASE.json，没有 .git）里的 install.py 固定用的，不用传：~/.drover/pkg 软链到这份包，换版本就是
  把软链换个指向（原子替换，不备份；原来指向的 clone、旧版本目录不动），安装记录的 installed_commit 取 RELEASE.json 的 commit。
  发布包里传 link / copy、git clone 里传 release 都是参数错误（退出码 2）。从 git clone 装、~/.drover/pkg 原来指向发布包时
  （改回 git 形态）也是直接换、不备份，~/.drover/releases 留着，这一项的提示里说它可以删。
--profile 团队 profile（团队规则、编码规范、各仓库的 playbook，见包里的 profiles/README.md）：写名字用包里的
  profiles/<名>/，写路径（带 / 或以 ~ 开头）用那个目录；解析不到目录时直接报错、不写。--profile none 去掉这个键。
  不传时不动已有的 profile。个人覆盖目录（config 的 playbook_dirs）没有参数，手动编辑 config.json。

备份：原位置是实体文件 / 目录（或指向别处的软链）、内容和要装的不同时，先备份成 <原名>.bak-drover-<YYYYmmdd-HHMMSS>
  再换；内容相同的直接换成软链；已经装对的跳过（重跑幂等，不产生新备份）。改 settings、CLAUDE.md、往 AGENTS.md
  追加区块之前先复制一份备份（同一个文件一次运行只备份一份）；替换已有区块不备份（区块归 drover 管）。
  例外：~/.codex/skills 下的备份放到 ~/.drover/backups/codex-skills/（Codex 会递归扫描 skills 目录，
  放在原地会多出一个同名的 drover 技能）。

--dry-run：只打印每一项的路径、现状、要做什么、会不会备份；缺的外部依赖写清要跑的命令、装到哪、改不改 shell 配置、要不要 sudo。
  不写文件、不安装 herdr / claude / codex / Node、不执行 herdr integration install、
  herdr plugin install / update（会执行只读的 herdr integration status、herdr plugin list；插件没装时不调会建目录的
  herdr plugin config-dir）。可以和 --uninstall 一起用。
--check：检查每一项装没装对，以及依赖（必需 herdr、git、python3，claude / codex 至少一个，选定的宿主没装时写出装法；可选
  code-review-graph、uv、bun、pnpm）、herdr integration 状态、codex sandbox_mode、Codex 规则读取上限（主工作台 AGENTS.md 比
  config.toml 顶层的 project_doc_max_bytes 大，没设按 32768 字节算）、配置的 profile 能不能解析到目录（解析不到算没装对：
  团队规则会丢）、cd+git 拦截 hook、主会话登记 hook、读新规则 hook（没有、命令指向不对、脚本不在都算没装对）、飞书 oncall（接了的才查：没有
  Node、插件没装、drover.env 不在算没装对；Node 低于 22、插件版本低、被禁用、开关关着、drover.env 过期只提示；没接的不查、不算失败）、
  验收工具（没装、版本不对、.venv 坏了、没有 Python 3.11+ 只提示）、codex 函数（选了 codex 宿主却没加或是旧版只提示，
  提示里写后果和修法）。
  必需依赖缺失或有项没装对时退出码 1；
  没有 config.json（没装过）时主工作台里的几项报"查不了"、算没装对；
  路由区块过期、copy 副本过期、沙箱设置、AGENTS.md 超过 Codex 的读取上限、主工作台是家目录只算提示。drover update 结束时也跑一次，
  有提示项时那一行列出名字、说详情跑 --check。
--uninstall：删指向 drover 的软链（指向别处的不动）、copy 模式的副本、发布包的两个目录（~/.drover/releases、
  ~/.drover/downloads，整个删）、AGENTS.md 里的区块；install 新建的 herdr 技能、
  CLAUDE.md（内容没改过时）一并删；~/.drover/bin 删完是空目录时一并删；权限规则只删安装记录里 install 加的那几条，
  原来就有的不删；cd+git 拦截 hook、主会话登记 hook、读新规则 hook 也只删安装记录里的那一项（别的 hook 不动，PreToolUse、
  SessionStart、UserPromptSubmit、hooks 撤空了就去掉）。飞书 oncall：删 drover.env；插件只在安装记录里记着是 drover 装的才
  herdr plugin uninstall，原来就有的不动；插件的 .env（飞书配对）不删。验收工具：删 ~/.drover/tools 里除 herdr/ 以外的。
  发布包自带的 herdr（~/.drover/tools/herdr）留着：删了会断掉正在跑的会话，和 drover 替你装过的 herdr、claude / codex 一样
  列在"没删的工具"里，附手动删法（先 ~/.drover/tools/herdr/bin/herdr server stop，再 rm -rf ~/.drover/tools/herdr；一直用自己
  的 herdr、自带那份没用过——软链不在——时只有 rm 那一步，也不说会断掉会话）。
  主工作台按安装记录和 config.json 找，都没有时不碰任何主工作台。保留：~/.drover/config.json、
  任务记录 ~/.drover/<slug>/、worktree、herdr 的 agent 状态 hook。.bak-drover-* 备份不自动还原，只列出来。
  drover 替你装过的 herdr、claude / codex、nvm / Node 不删（你也可能单独用它们，删 herdr 还会断掉正在跑的会话），
  只列出来、给出手动删法（--json 时在 kept_deps 里）。drover 加进 shell 配置的 PATH 那一段按安装记录删掉（先备份，
  其余内容不动；文件是 install 新建的、删完是空的就整个删）；codex 函数那一段撤 codex 时就删（做法同上）。
  带 --host 时只撤那个宿主的项；另一个宿主还装着时，共用的包、CLI 入口、路由区块保留。
"""


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="install.py", usage=USAGE, epilog=EPILOG, formatter_class=argparse.RawDescriptionHelpFormatter,
        description="把 drover 装进 Claude Code 和 / 或 Codex：/drover 命令、$drover 技能、drover CLI。"
                    "只用 python3 标准库。")
    p.add_argument("--host", choices=["claude", "codex", "both"],
                   help="装到哪个宿主；不给时按本机装了什么自动判断（规则见下文）")
    p.add_argument("--mode", choices=["link", "copy", "release"],
                   help="git clone 里：link（默认）软链到这份 clone，copy 复制一份。发布包（包根有 RELEASE.json）里固定是 "
                        "release（软链到这份包），不用传")
    p.add_argument("--workspace", metavar="DIR",
                   help="主工作台目录（你平时放各个仓库、开主会话的目录；主会话和编排者的工作目录，也是可信仓库根目录）。"
                        "没有默认值，不能是家目录或它的上级目录：首次安装不传时，交互终端里会问你，非交互时退出码 2；"
                        "已有 config.json 时沿用")
    p.add_argument("--repo-dir", metavar="DIR", action="append", default=[],
                   help="按名字找仓库的目录，可重复，按顺序找。默认就是 workspace；已有 config.json 时沿用")
    p.add_argument("--profile", metavar="NAME|DIR",
                   help="团队 profile：名字用包里的 profiles/<名>/，路径用那个目录；none 去掉。不传时不动已有配置")
    p.add_argument("--install-deps", action="store_true",
                   help="缺的外部依赖（选定宿主的 claude / codex 命令、接飞书时的 Node；从 git clone 装时还有 herdr，用发布包"
                        "装的 herdr 跟着包走、不看这个参数）不问、直接用官方安装脚本装；只对安装有效。不带时交互终端里一句 [Y/n] "
                        "问完，非交互只给命令")
    oncall = p.add_mutually_exclusive_group()
    oncall.add_argument("--oncall", action="store_true",
                        help="接飞书 oncall（选装）：从 GitHub 装 herdr-oncall 插件（要 Node 18+）、写 drover.env，终端里装完引导扫码"
                             "配对。记在 config.json 里，以后不带参数重跑、drover update 都照旧")
    oncall.add_argument("--no-oncall", action="store_true",
                        help="不接飞书 oncall（不装 herdr-oncall 插件、不写 drover.env；已经装上的插件不卸）。记在 config.json 里，"
                             "以后不带参数重跑也不装")
    p.add_argument("--dry-run", action="store_true", help="只打印计划，不写任何东西")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true", help="检查安装状态和依赖；有问题时退出码 1")
    mode.add_argument("--uninstall", action="store_true", help="撤掉 install 装的东西（处理规则见下文）")
    p.add_argument("--json", action="store_true", help="输出一个 JSON 对象（给脚本和测试用），不打印文字")
    return p


def main(argv: Optional[list] = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.check:
            return cmd_check(args)
        if args.uninstall:
            return cmd_uninstall(args)
        return cmd_install(args)
    except InstallError as exc:
        if args.json:
            print(json.dumps({"ok": False, "error": str(exc), **exc.extra}, ensure_ascii=False))
        else:
            print(f"install.py：{exc}", file=sys.stderr)
        return exc.rc


if __name__ == "__main__":
    sys.exit(main())
