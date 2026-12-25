#!/usr/bin/env python3
"""install.py 的测试（标准库 unittest）：python3 tests/test_install.py

每个用例建一个临时目录当 HOME（主工作台也放在里面），用 subprocess 跑 install.py。PATH 最前面放一个假 herdr：
--skill 打印一段假 SKILL.md，integration status 打印可控的状态，integration install 只记日志、把状态改成 current。
绝不调用真 herdr（真 herdr 会连本机 server、往真实 HOME 写 hook），也不碰真实 HOME。
"""

from __future__ import annotations

import atexit
import hashlib
import json
import os
import platform
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

PKG = Path(__file__).resolve().parent.parent
INSTALL = PKG / "install.py"
INSTALL_SH = PKG / "install.sh"
ROUTING = PKG / "flow" / "routing.md"
INSTALLER_ENV = "DROVER_HERDR_INSTALLER"
UV_INSTALLER_ENV = "DROVER_UV_INSTALLER"
# 其余外部依赖（选定宿主的命令行、接飞书时的 Node）的安装命令：和 herdr 一样能用环境变量换掉。
DEP_INSTALLER_ENVS = {"claude": "DROVER_CLAUDE_INSTALLER", "codex": "DROVER_CODEX_INSTALLER", "node": "DROVER_NODE_INSTALLER"}
QUALITY_SOURCE_ENV = "DROVER_QUALITY_TOOLS_SOURCE"
QUALITY_SWITCH_ENV = "DROVER_QUALITY_TOOLS"
APP_DIRS_ENV = "DROVER_HERDR_APP_DIRS"  # install 认桌面版 Herdr 时代替 /Applications 的目录
HERDR_OFFICIAL = "curl -fsSL https://herdr.dev/install.sh | sh"
CLAUDE_OFFICIAL = "curl -fsSL https://claude.ai/install.sh | bash"
CODEX_OFFICIAL = "curl -fsSL https://chatgpt.com/codex/install.sh | sh"
# 开主会话的命令（install.py 的 START_CMD / START_SHORT）：完整路径在哪个终端里都能敲，短的要 ~/.drover/bin 在 PATH 上。
START_CMD = "~/.drover/bin/drover start"
START_SHORT = "drover start"
DROVER_BIN_EXPORT = 'export PATH="$HOME/.drover/bin:$PATH"'
# 交互终端里正式安装前的那一问，两种问法各自的话（互不出现在对方里）：有要装的问"装"；这次要问的只有 PATH 那一段问"加"。
DEPS_ASK = ("这次要往 ~/.drover 以外装这几样", "官方安装脚本，都装在你的家目录", "现在装吗？[Y/n]")
PATH_ONLY_ASK = ("这次不装东西，只有一处要改：往 ~/.zshrc 末尾加一段带 drover 标记的 PATH", "现在加吗？[Y/n]")
BEGIN = "<!-- drover:routing:begin -->"
END = "<!-- drover:routing:end -->"
FAKE_SKILL = "---\nname: herdr\ndescription: fake herdr skill for tests\n---\n\n# herdr（测试用的假技能）\n"
PLUGIN_ID = "com.codreamer.herdr.oncall"
ONCALL_INSTALL = "plugin install fulanto/herdr-oncall --ref stable --yes"
ONCALL_UPDATE = f"plugin update {PLUGIN_ID} --yes"
# contract.md 第 3 节：drover 写的 drover.env 一字不差就是这些。
DROVER_ENV = """\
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

FAKE_HERDR = '''#!{python}
import json
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
STATE = HERE / "herdr-state.json"
LOG = HERE / "herdr-calls.log"
PLUGIN = "com.codreamer.herdr.oncall"
PAIR_URL = "https://example.invalid/pair?user_code=TEST-0001"
args = sys.argv[1:]
with LOG.open("a") as f:
    f.write(" ".join(args) + "\\n")
state = json.loads(STATE.read_text())
plugins = state.setdefault("plugins", [])


def save():
    STATE.write_text(json.dumps(state))


def config_dir(plugin_id):
    return Path(os.environ["HOME"]) / ".config" / "herdr" / "plugins" / "config" / plugin_id


if args == ["--skill"]:
    sys.stdout.write({skill!r})
elif args[:2] == ["integration", "status"]:
    for name in ("pi", "claude", "codex", "letta (experimental)"):
        print(name + ": " + state.get(name, "not installed") + " (/fake/hooks/" + name + ".sh)")
elif args[:2] == ["integration", "install"] and len(args) == 3:
    state[args[2]] = "current (v99)"
    save()
    print("installed " + args[2] + " hook (fake)")
elif args == ["session", "list", "--json"]:
    print(json.dumps({"sessions": state.get("sessions")}))
elif args[:2] == ["plugin", "list"] and "--json" in args:
    if state.get("plugin_list_fail"):
        print(json.dumps({"error": {"code": "server_unavailable", "message": "fake: server not running"}}), file=sys.stderr)
        sys.exit(1)
    want = args[args.index("--plugin") + 1] if "--plugin" in args else None
    print(json.dumps({"id": "cli:plugin", "result": {"type": "plugin_list",
                      "plugins": [p for p in plugins if want is None or p.get("plugin_id") == want]}}))
elif args[:2] == ["plugin", "install"]:
    if state.get("plugin_install_fail"):
        print("fake: could not reach github.com", file=sys.stderr)
        sys.exit(1)
    appends = state.get("plugin_install_appends")  # [文件, 内容]：装插件这段时间里别人改了这个文件
    if appends:
        with open(appends[0], "a") as f:
            f.write(appends[1])
    plugins[:] = [p for p in plugins if p.get("plugin_id") != PLUGIN]
    owner, repo = args[2].split("/", 1)
    plugins.append({"plugin_id": PLUGIN, "version": state.get("install_version", "0.8.4"), "enabled": True,
                    "plugin_root": str(HERE / "plugin-root"),
                    "source": {"kind": "github", "owner": owner, "repo": repo, "requested_ref": args[args.index("--ref") + 1]}})
    config_dir(PLUGIN).mkdir(parents=True, exist_ok=True)
    save()
    print("installed " + PLUGIN + " (fake)")
elif args[:2] == ["plugin", "update"] and len(args) >= 3:
    if state.get("plugin_update_fail"):
        print("fake: update failed", file=sys.stderr)
        sys.exit(1)
    for p in plugins:
        if p.get("plugin_id") == args[2]:
            p["version"] = state.get("update_version", "0.8.4")
            p["plugin_root"] = str(HERE / "plugin-root")
            p["enabled"] = state.get("update_enabled", True)
    if state.get("build_pid"):
        state["pid"] = state["build_pid"]
    state["plugin_list_fail"] = state.get("fail_recheck", False)
    save()
    print("updated " + args[2] + " (fake)")
elif args[:2] == ["plugin", "uninstall"] and len(args) >= 3:
    state["plugins"] = [p for p in plugins if p.get("plugin_id") != args[2]]
    save()
    print("uninstalled " + args[2] + " (fake)")
elif args[:2] == ["plugin", "config-dir"] and len(args) == 3:
    config_dir(args[2]).mkdir(parents=True, exist_ok=True)  # 和真的 herdr 一样：会建目录
    print(config_dir(args[2]))
elif args[:3] == ["plugin", "action", "invoke"] and len(args) >= 4:
    action = args[3]
    if action == "pair-feishu":
        out = ("feishu: already paired · app cli_fake · open_id ou_fake-paired-secret\\n" if state.get("feishu_paired")
               else "scan with the Feishu app, expires in 10 min:\\nopen: " + PAIR_URL + "\\nwaiting for the scan\\n")
        if state.get("pair_succeeds"):
            state["feishu_paired"] = True  # 模拟用户扫码确认
    else:
        out = action + " (fake)\\n"
    now = int(time.time() * 1000)
    logs = state.setdefault("plugin_logs", [])
    logs.append({"log_id": "plugin-log-%d" % len(logs), "plugin_id": PLUGIN, "status": "succeeded", "exit_code": 0,
                 "action_id": action, "command": ["/bin/bash", "bin/run-node.sh", "src/actions/" + action + ".mjs"],
                 "started_unix_ms": now, "finished_unix_ms": now, "stdout": out, "stderr": "",
                 "_running": state.get("action_running_polls", 0)})
    save()
    print(json.dumps({"id": "cli:plugin", "result": {"type": "ok"}}))
elif args[:3] == ["plugin", "log", "list"]:
    # 和真的 herdr 一样：动作没跑完时条目是 status: running，没有 stdout / stderr / exit_code / finished_unix_ms
    limit = int(args[args.index("--limit") + 1]) if "--limit" in args else 50
    shown = []
    for entry in state.get("plugin_logs", [])[-limit:]:
        if entry.get("_running"):
            shown.append(dict({k: v for k, v in entry.items()
                               if k not in ("_running", "stdout", "stderr", "exit_code", "finished_unix_ms")},
                              status="running"))
            entry["_running"] -= 1
        else:
            shown.append({k: v for k, v in entry.items() if k != "_running"})
    save()
    print(json.dumps({"id": "cli:plugin", "result": {"type": "plugin_log_list", "logs": shown}}))
else:
    print("fake herdr: unsupported " + " ".join(args), file=sys.stderr)
    sys.exit(2)
'''

# 假 node：--version 打印同目录（软链进来的按真实位置）node-version.txt 里的版本（默认 v22.11.0）；测试"没有 Node"时整个删掉、
# PATH 里也去掉别的 node。
FAKE_NODE = '''#!{python}
from pathlib import Path
print((Path(__file__).resolve().parent / "node-version.txt").read_text(), end="")
'''
_shared_fakes: dict = {}  # 脚本内容 -> 这个进程里写好的那一份
_shared_dir = None  # 放这些脚本的进程级临时目录（Path），第一次用时建、进程退出时删


def place_fake(path: Path, body: str) -> None:
    """把内容是 body 的可执行脚本放到 path：每个进程只真正写一次，之后各用例的 path 是它的硬链接（链不上时复制）。
    macOS 上新写出来的可执行文件第一次执行要多花 0.07～0.3 秒（实测），每个用例都新写一份就每个用例都付一次；
    硬链接不改路径，假脚本按自己所在的目录找状态文件，各用例互不影响。和 selftest/selftest_fakes.py 的 place 同一个做法
    （两套测试互不导入）。用例要换内容时先 unlink 再写（直接写会改到同一个 inode）。"""
    global _shared_dir
    src = _shared_fakes.get(body)
    if src is None:
        if _shared_dir is None:
            _shared_dir = Path(tempfile.mkdtemp(prefix="drover-install-fakes-"))
            atexit.register(shutil.rmtree, _shared_dir, True)
        src = _shared_dir / f"fake-{len(_shared_fakes)}"
        src.write_text(body)
        src.chmod(0o755)
        _shared_fakes[body] = src
    try:
        os.link(src, path)
    except OSError:
        shutil.copy2(src, path)

# 整个 drover CLI 的放行只在主工作台（主会话、编排者在那里起）；全局（含 worker）只放行 heavy。旧版本把它加在全局。
# 两条各有 ~ 和完整路径两种写法（规则按命令原文的开头匹配），完整路径的随临时 HOME 变，见 InstallTestBase.setUp。
CLI_RULE = "Bash(~/.drover/bin/drover:*)"
HEAVY_RULE = "Bash(~/.drover/bin/drover heavy:*)"
# 改名前的名字：新装后不能出现在任何入口、规则、计划路径里（用户自己写的同名命令 / 技能除外，install 不碰它们）。
OLD_NAMES = [".herdr/dispatch", "commands/dispatch", "skills/dispatch", "Skill(dispatch)", "bin/dispatch"]


PKG_DIR_KEPT = "指向的目录不动"  # 卸载时"包目录"这一项：~/.drover/pkg 这个软链指向的目录（clone、解在别处的发布包）不删
# 提示里给的"重跑安装程序"：用发布包装的机器上没有 clone，当前目录里也没有 install.py、install.sh。重跑安装（不是 --check、
# --uninstall）、git clone 里也走得到的提示后面跟 COPY_NOTE：copy 方式装的不带 --mode copy 重跑会按 link 装、包目录那一项失败。
RERUN = "python3 ~/.drover/pkg/install.py"
COPY_NOTE = "（copy 方式装的再加 --mode copy）"


def dump_steps(out: dict) -> str:
    return json.dumps(out.get("steps"), ensure_ascii=False, indent=1)[:4000]


class InstallTestBase(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="drover-install-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home = self.tmp / "home"
        self.ws = self.home / "ws"
        self.ws.mkdir(parents=True)
        self.fakebin = self.tmp / "fakebin"
        self.fakebin.mkdir()
        place_fake(self.fakebin / "herdr",
                   FAKE_HERDR.replace("{python}", sys.executable).replace("{skill!r}", repr(FAKE_SKILL)))
        # 假 claude：--check 要求 claude / codex 至少有一个；不会被调用。
        place_fake(self.fakebin / "claude", "#!/bin/sh\nexit 0\n")
        # 假 node：飞书 oncall 插件要 Node；默认 22（收得到飞书回复）。不让测试用上机器上真实的 node。
        place_fake(self.fakebin / "node", FAKE_NODE.replace("{python}", sys.executable))
        self.set_node("v22.11.0")
        self.set_herdr(claude="not installed", codex="not installed")
        self.env = {k: v for k, v in os.environ.items()
                    if k not in ("CODEX_HOME", "CLAUDE_CONFIG_DIR", "HERDR_INSTALL_DIR", INSTALLER_ENV,
                                 "XDG_STATE_HOME", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "DROVER_STATE_DIR", QUALITY_SOURCE_ENV,
                                 UV_INSTALLER_ENV, "CODEX_INSTALL_DIR", "NVM_DIR", "ZDOTDIR", *DEP_INSTALLER_ENVS.values())}
        # SHELL 定成 zsh：install 按它选往哪个 shell 启动文件加 PATH（临时 HOME 下的 ~/.zshrc），不随跑测试的机器变。
        # ~/.drover/bin（drover 命令所在的目录）默认算已经在 PATH 上：不相干的用例不用每次过"要不要把它加进 PATH"。它不在
        # PATH 上的情形由 DroverBinPathTests 测；缺依赖的那几组（NoHerdrBase、ExternalDepsTests）的 PATH 是从真实环境另拼的，
        # 里面本来就没有它。
        self.env.update(HOME=str(self.home), PYTHONDONTWRITEBYTECODE="1", SHELL="/bin/zsh",
                        PATH=os.pathsep.join([str(self.fakebin), str(self.home / ".drover" / "bin"),
                                              os.environ.get("PATH", "")]))
        # 保险：默认把 herdr、uv、claude / codex、Node 的安装命令换成"禁止安装"，哪个用例意外触发安装都会记下来、用例报错，
        # 绝不联网。
        self.forbidden_log = self.tmp / "forbidden-installer.log"
        self.env[INSTALLER_ENV] = f"echo forbidden >> '{self.forbidden_log}'; exit 97"
        self.env[UV_INSTALLER_ENV] = f"echo forbidden-uv >> '{self.forbidden_log}'; exit 97"
        for name, var in DEP_INSTALLER_ENVS.items():
            self.env[var] = f"echo forbidden-{name} >> '{self.forbidden_log}'; exit 97"
        # 验收工具（crapper、dryer）默认不装：要从 GitHub clone、建 .venv。测它们的用例（QualityToolsTests）自己打开，
        # 工具源换成本地仓库、python 换成假的。
        self.env[QUALITY_SWITCH_ENV] = "0"
        # 认桌面版 Herdr 只看临时 HOME 和这个目录（代替 /Applications）：跑测试的机器上装没装桌面版都不影响结果。
        self.app_dir = self.tmp / "Applications"
        self.env[APP_DIRS_ENV] = str(self.app_dir)
        self.addCleanup(self.assert_no_forbidden_install)
        d = self.home / ".drover"
        self.state_home = d
        self.pkg_dir = d / "pkg"
        self.bin = d / "bin" / "drover"
        self.config = d / "config.json"
        self.state = d / "drover-install.json"
        self.claude = self.home / ".claude"
        self.command = self.claude / "commands" / "drover.md"
        self.claude_skill = self.claude / "skills" / "herdr" / "SKILL.md"
        self.settings = self.claude / "settings.json"
        self.ws_settings = self.ws / ".claude" / "settings.local.json"
        self.codex = self.home / ".codex"
        self.skill = self.codex / "skills" / "drover"
        self.agents = self.ws / "AGENTS.md"
        self.claude_md = self.ws / "CLAUDE.md"
        self.oncall_dir = self.home / ".config" / "herdr" / "plugins" / "config" / PLUGIN_ID
        self.drover_env = self.oncall_dir / "drover.env"
        self.heavy_full, self.cli_full = f"Bash({self.bin} heavy:*)", f"Bash({self.bin}:*)"
        self.global_rules = [
            HEAVY_RULE, self.heavy_full, "Read(~/.drover/**)", "Edit(~/.drover/**)",
            "Read(~/.herdr/worktrees/**)", "Edit(~/.herdr/worktrees/**)", "Bash(herdr agent:*)", "Bash(herdr pane:*)",
            "Bash(herdr worktree:*)", "Bash(herdr workspace list:*)", "Bash(herdr tab list:*)", "Bash(herdr status:*)",
        ]
        self.ws_rules = [CLI_RULE, self.cli_full, "Skill(drover)", "Skill(herdr)", "Bash(herdr workspace *)",
                         "Bash(herdr tab *)"]

    # ---- 工具

    def assert_no_forbidden_install(self) -> None:
        self.assertFalse(self.forbidden_log.exists(), "有用例意外执行了 herdr / uv / claude / codex / Node 的安装命令")

    def set_herdr(self, **states) -> None:
        """改假 herdr 的状态（合并进已有的状态：插件列表等不会被冲掉）。"""
        path = self.fakebin / "herdr-state.json"
        cur = json.loads(path.read_text()) if path.exists() else {}
        cur.update(states)
        path.write_text(json.dumps(cur))

    def herdr_state(self) -> dict:
        return json.loads((self.fakebin / "herdr-state.json").read_text())

    def set_node(self, version) -> None:
        (self.fakebin / "node-version.txt").write_text(version + "\n")

    def plugin_entry(self, version: str = "0.8.4", source: str = "github", enabled: bool = True,
                     ref: str = "stable") -> dict:
        origin = {"kind": source}
        if source == "github":
            origin.update(owner="fulanto", repo="herdr-oncall", requested_ref=ref)
        return {"plugin_id": PLUGIN_ID, "version": version, "enabled": enabled,
                "plugin_root": str(self.tmp / "plugin-root"), "source": origin}

    def set_plugin(self, **kw) -> None:
        """假 herdr 里"已经装着"插件（用户自己装的）：配置目录照真的一样已经在。"""
        self.set_herdr(plugins=[self.plugin_entry(**kw)])
        self.oncall_dir.mkdir(parents=True, exist_ok=True)

    def plugin_calls(self) -> list:
        return [c for c in self.herdr_calls() if c.startswith(("plugin install", "plugin update", "plugin uninstall"))]

    def herdr_calls(self) -> list:
        log = self.fakebin / "herdr-calls.log"
        return log.read_text().splitlines() if log.exists() else []

    def run_install(self, *args: str, rc: int = 0, env: dict = None, script: Path = INSTALL) -> subprocess.CompletedProcess:
        """script：跑哪一份 install.py，默认仓库里的（clone）；发布包的用例传假包里的那份。"""
        p = subprocess.run([sys.executable, str(script), *args], env=env or self.env, cwd=str(self.tmp),
                           stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=120)
        if rc is not None and p.returncode != rc:
            self.fail(f"{script} {' '.join(args)} 退出码 {p.returncode}（期望 {rc}）\nstdout:\n{p.stdout}\nstderr:\n{p.stderr}")
        return p

    def install_json(self, *args: str, rc: int = 0, env: dict = None, script: Path = INSTALL) -> dict:
        return json.loads(self.run_install(*args, "--json", rc=rc, env=env, script=script).stdout)

    def pty_run(self, argv: list, env: dict, answers: list) -> tuple:
        """在伪终端里跑（stdin / stdout 都是终端，走"问一句"的分支）。answers 是按顺序的 [(提问里的字节, 回答)]：
        看到提问就回答，下一问只在这之后的输出里找。回答是 str 时发一行；bytes 原样发（b"\\x04" 是 Ctrl-D）；
        信号（signal.SIGINT 当 Ctrl-C）直接发给子进程（它不以这个伪终端为控制终端，按 Ctrl-C 键不会产生信号）。
        返回 (退出码, 输出, 回答了几个)。"""
        import pty
        import select
        master, slave = pty.openpty()
        p = subprocess.Popen(argv, stdin=slave, stdout=slave, stderr=slave, env=env, cwd=str(self.tmp), close_fds=True)
        os.close(slave)
        out, pos, answered, deadline = b"", 0, 0, time.time() + 90
        while time.time() < deadline:
            ready, _, _ = select.select([master], [], [], 0.2)
            if ready:
                try:
                    chunk = os.read(master, 4096)
                except OSError:
                    break  # 子进程关掉了终端
                if not chunk:
                    break
                out += chunk
                if answered < len(answers) and answers[answered][0] in out[pos:]:
                    reply = answers[answered][1]
                    if isinstance(reply, str):
                        os.write(master, reply.encode() + b"\n")
                    elif isinstance(reply, bytes):
                        os.write(master, reply)
                    else:
                        time.sleep(0.5)  # 等子进程进到读输入那一步：信号早到了会被错过
                        p.send_signal(reply)
                    pos, answered = len(out), answered + 1
            elif p.poll() is not None:
                break
        else:
            p.kill()
            self.fail(f"在伪终端里没跑完：{out.decode(errors='replace')[-500:]}")
        rc = p.wait(timeout=30)
        os.close(master)
        return rc, out.decode(errors="replace"), answered

    def ws_args(self) -> list:
        return ["--workspace", str(self.ws)]

    @staticmethod
    def write(path: Path, text: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def write_json(self, path: Path, data: dict) -> None:
        self.write(path, json.dumps(data, indent=2, ensure_ascii=False) + "\n")

    @staticmethod
    def load(path: Path) -> dict:
        return json.loads(path.read_text())

    @staticmethod
    def backups(directory: Path, name: str) -> list:
        return sorted(directory.glob(f"{name}.bak-drover-*")) if directory.is_dir() else []

    def all_backups(self) -> list:
        return sorted(p for p in self.home.rglob("*.bak-drover-*"))

    def snapshot(self) -> dict:
        """临时 HOME 下每个路径的类型、内容哈希、软链指向和 mtime。"""
        snap = {}
        for dirpath, dirnames, filenames in os.walk(self.home):
            for name in dirnames + filenames:
                p = Path(dirpath) / name
                st = p.lstat()
                if p.is_symlink():
                    snap[str(p)] = ("link", os.readlink(p), st.st_mtime_ns)
                elif p.is_dir():
                    snap[str(p)] = ("dir",)
                else:
                    snap[str(p)] = ("file", hashlib.sha256(p.read_bytes()).hexdigest(), st.st_mtime_ns)
        return snap

    def snapshot_of(self, *roots: Path) -> dict:
        """snapshot() 里落在 roots（含它们自己）下面的那部分。"""
        prefixes = [str(r) for r in roots]
        return {k: v for k, v in self.snapshot().items()
                if any(k == p or k.startswith(p + os.sep) for p in prefixes)}

    def home_entries(self) -> list:
        """临时 HOME 下所有路径（不跟进软链目录）。"""
        out = []
        for dirpath, dirnames, filenames in os.walk(self.home):
            out += [Path(dirpath) / n for n in dirnames + filenames]
        return out

    def step(self, out: dict, key: str) -> dict:
        found = [s for s in out["steps"] if s["key"] == key]
        self.assertEqual(len(found), 1, f"计划里应该正好有一项 {key}：{out['steps']}")
        return found[0]

    def assert_link(self, link: Path, target: Path) -> None:
        self.assertTrue(link.is_symlink(), f"{link} 应该是软链")
        self.assertEqual(os.readlink(link), str(target))

    def hook_command(self) -> str:
        """drover 往 ~/.claude/settings.json 加的 cd+git 拦截 hook 命令：指向装好的包（~/.drover/pkg），不是 clone。"""
        return f"python3 -I {self.pkg_dir / 'hooks' / 'cd_git_guard.py'} || true"

    def hook_entry(self) -> dict:
        return {"type": "command", "command": self.hook_command(), "timeout": 5}

    def session_command(self) -> str:
        """主会话登记 hook（SessionStart）的命令：同样指向装好的包。"""
        return f"python3 -I {self.pkg_dir / 'bin' / 'drover'} main-register --hook || true"

    def session_entry(self) -> dict:
        return {"type": "command", "command": self.session_command(), "timeout": 15}

    def prompt_command(self) -> str:
        """主会话读新规则 hook（UserPromptSubmit）的命令：同样指向装好的包。"""
        return f"python3 -I {self.pkg_dir / 'bin' / 'drover'} rules --hook || true"

    def prompt_entry(self) -> dict:
        return {"type": "command", "command": self.prompt_command(), "timeout": 10}

    def expected_routing_body(self) -> str:
        """按 flow/routing.md 当前内容算出的区块正文：去掉开头的维护者注释，占位符换成这个用例的主工作台。
        不写死模板里的文字（模板会改），只验证区块标记和占位符渲染。"""
        text = re.sub(r"\A\s*<!--.*?-->\s*", "", ROUTING.read_text(), count=1, flags=re.S)
        text = re.sub(r"\{\{\s*workspace_abs\s*\}\}", str(self.ws), text)
        return re.sub(r"\{\{\s*workspace\s*\}\}", "~/ws", text).strip()

    def assert_block(self, text: str) -> None:
        self.assertEqual(text.count(BEGIN), 1)
        self.assertEqual(text.count(END), 1)
        block = text[text.index(BEGIN) + len(BEGIN):text.index(END)]
        self.assertIn(self.expected_routing_body(), block)
        self.assertNotIn("{{", block)


# ---------------------------------------------------------------- link 模式


class LinkInstallTests(InstallTestBase):
    def test_link_claude(self) -> None:
        self.write_json(self.settings, {"model": "opus", "permissions": {
            "allow": ["Bash(git:*)", "Read(~/.drover/**)"], "deny": ["Bash(rm:*)"]}, "hooks": {"Stop": []}})
        self.write_json(self.ws_settings, {"permissions": {"allow": ["Skill(code-review)"]},
                                           "enabledMcpjsonServers": ["code-review-graph"]})
        before_settings = self.settings.read_text()
        out = self.install_json("--host", "claude", "--mode", "link", *self.ws_args())
        self.assertTrue(out["ok"])
        self.assertEqual(out["hosts"], ["claude"])

        self.assert_link(self.pkg_dir, PKG)
        self.assert_link(self.bin, self.pkg_dir / "bin" / "drover")
        self.assertEqual(self.bin.resolve(), PKG / "bin" / "drover")
        self.assert_link(self.command, self.pkg_dir / "flow" / "dispatch.md")
        self.assertEqual(self.claude_skill.read_text(), FAKE_SKILL)
        self.assertEqual(self.load(self.config), {"workspace": "~/ws", "repo_dirs": ["~/ws"]})

        settings = self.load(self.settings)
        self.assertEqual(settings["model"], "opus")
        self.assertEqual(settings["hooks"]["Stop"], [])  # 已有的 hook 键原样保留，只多了 PreToolUse
        self.assertEqual(settings["hooks"]["PreToolUse"], [{"matcher": "Bash", "hooks": [self.hook_entry()]}])
        self.assertEqual(settings["permissions"]["deny"], ["Bash(rm:*)"])
        allow = settings["permissions"]["allow"]
        self.assertEqual(allow[:2], ["Bash(git:*)", "Read(~/.drover/**)"])  # 已有的不动、不重排
        for rule in self.global_rules:
            self.assertEqual(allow.count(rule), 1, rule)
        bak = self.backups(self.claude, "settings.json")
        self.assertEqual(len(bak), 1)
        self.assertEqual(bak[0].read_text(), before_settings)

        ws_settings = self.load(self.ws_settings)
        self.assertEqual(ws_settings["enabledMcpjsonServers"], ["code-review-graph"])
        self.assertEqual(ws_settings["permissions"]["allow"], ["Skill(code-review)", *self.ws_rules])
        self.assertEqual(len(self.backups(self.ws / ".claude", "settings.local.json")), 1)

        self.assertEqual(self.claude_md.read_text(), "@AGENTS.md\n")
        text = self.agents.read_text()
        self.assertTrue(text.startswith(BEGIN))  # 文件不存在 → 新建，只有区块
        self.assert_block(text)

        calls = self.herdr_calls()
        self.assertIn("integration install claude", calls)
        self.assertNotIn("integration install codex", calls)
        self.assertFalse(self.codex.exists())
        self.assertEqual(self.load(self.state)["hosts"], ["claude"])

    def test_link_codex_with_codex_home(self) -> None:
        codex_home = self.home / "custom-codex"
        self.write(codex_home / "config.toml", 'model = "x"\nsandbox_mode = "workspace-write"\n\n[tui]\nfoo = 1\n')
        env = dict(self.env, CODEX_HOME=str(codex_home))
        p = self.run_install("--host", "codex", *self.ws_args(), env=env)
        self.assertIn("danger-full-access", p.stdout)  # 沙箱只提示
        self.assertIn("sandbox_mode = workspace-write", p.stdout)
        # 提示说准谁要管：启动命令开的 Codex 主会话自带这个参数，自己敲 codex 开主会话的才要自己带（或改 config.toml）
        self.assertIn(f"用 {START_SHORT} 开的 Codex 主会话、orch-start 起的编排者都自带 -s danger-full-access", p.stdout)
        self.assertIn(f"不经 {START_SHORT}、自己敲 codex 开主会话的才要自己带", p.stdout)
        self.assertNotIn("要在 Codex 里跑主会话，把 config.toml", p.stdout)

        self.assert_link(codex_home / "skills" / "drover", self.pkg_dir / "codex" / "skills" / "drover")
        self.assertTrue((codex_home / "skills" / "drover" / "SKILL.md").is_file())
        herdr_skill = codex_home / "skills" / "herdr"
        self.assertFalse(herdr_skill.is_symlink())  # 没有 ~/.claude/skills/herdr → 用 herdr --skill 写一份
        self.assertEqual((herdr_skill / "SKILL.md").read_text(), FAKE_SKILL)
        self.assertFalse(self.codex.exists())  # CODEX_HOME 优先，不碰 ~/.codex
        self.assertFalse(self.claude.exists())
        self.assertFalse(self.claude_md.exists())
        self.assertIn("integration install codex", self.herdr_calls())
        self.assertNotIn("integration install claude", self.herdr_calls())
        self.assert_block(self.agents.read_text())
        self.assertIn("sandbox_mode", (codex_home / "config.toml").read_text())  # 不改 config.toml
        self.assertIn('sandbox_mode = "workspace-write"', (codex_home / "config.toml").read_text())

    def test_link_both(self) -> None:
        self.set_herdr(claude="current (v11)", codex="current (v10)")
        out = self.install_json("--host", "both", *self.ws_args(), "--repo-dir", str(self.ws / "team"),
                                "--repo-dir", str(self.ws))
        self.assertTrue(out["ok"])
        self.assertEqual(out["hosts"], ["claude", "codex"])
        self.assert_link(self.command, self.pkg_dir / "flow" / "dispatch.md")
        self.assert_link(self.skill, self.pkg_dir / "codex" / "skills" / "drover")
        # Codex 的 herdr 技能软链到 Claude Code 那份（那份是同一次安装里先生成的）
        self.assert_link(self.codex / "skills" / "herdr", self.claude / "skills" / "herdr")
        self.assertEqual((self.codex / "skills" / "herdr" / "SKILL.md").read_text(), FAKE_SKILL)
        self.assertEqual(self.load(self.config), {"workspace": "~/ws", "repo_dirs": ["~/ws/team", "~/ws"]})
        # 两个 hook 都已经是 current：不执行 integration install
        self.assertFalse([c for c in self.herdr_calls() if c.startswith("integration install")])
        self.assertEqual(self.step(out, "claude-integration")["changes"], False)
        self.assertEqual(self.load(self.state)["hosts"], ["claude", "codex"])


# ---------------------------------------------------------------- copy 模式


class CopyInstallTests(InstallTestBase):
    def test_copy_both(self) -> None:
        out = self.install_json("--host", "both", "--mode", "copy", *self.ws_args())
        self.assertTrue(out["ok"])
        self.assertFalse(self.pkg_dir.is_symlink())
        self.assertTrue(self.pkg_dir.is_dir())
        self.assertTrue((self.pkg_dir / ".drover-copy").is_file())
        self.assertFalse((self.pkg_dir / ".git").exists())  # worktree 的 .git 文件不复制
        # 标记记下复制自哪个 clone、它当时的 HEAD（bin/drover 的 drover_version 在 copy 模式读 commit）
        head = subprocess.run(["git", "-C", str(PKG), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
        marker = json.loads((self.pkg_dir / ".drover-copy").read_text())
        self.assertEqual((marker["source"], marker["commit"]), (str(PKG), head))
        # 拆出去、走到那一步才读的流程文件（integrate / wrapup / sub-orch / review）也要随副本带上
        for rel in ["bin/drover", "flow/dispatch.md", "flow/integrate.md", "flow/wrapup.md", "flow/sub-orch.md",
                    "flow/review.md", "flow/routing.md", "codex/skills/drover/SKILL.md", "install.py"]:
            self.assertEqual((self.pkg_dir / rel).read_bytes(), (PKG / rel).read_bytes(), rel)
        self.assertTrue(os.access(self.pkg_dir / "bin" / "drover", os.X_OK))
        # 入口都经 ~/.drover/pkg 指过去，解析后落在副本里
        self.assert_link(self.bin, self.pkg_dir / "bin" / "drover")
        self.assertEqual(self.bin.resolve(), (self.pkg_dir / "bin" / "drover").resolve())
        self.assert_link(self.command, self.pkg_dir / "flow" / "dispatch.md")
        self.assertEqual(self.command.resolve(), (self.pkg_dir / "flow" / "dispatch.md").resolve())
        self.assert_link(self.skill, self.pkg_dir / "codex" / "skills" / "drover")
        self.assertEqual(self.skill.resolve(), (self.pkg_dir / "codex" / "skills" / "drover").resolve())
        self.assertEqual(self.load(self.state)["mode"], "copy")

        # 重跑：副本和包一致 → 什么都不动
        again = self.install_json("--host", "both", "--mode", "copy", *self.ws_args())
        self.assertEqual([s["key"] for s in again["steps"] if s["changes"]], [])

        # 副本过期（模拟包更新）→ 重跑时直接替换旧副本，不备份
        (self.pkg_dir / "flow" / "dispatch.md").write_text("旧版本\n")
        third = self.install_json("--host", "both", "--mode", "copy", *self.ws_args())
        self.assertTrue(self.step(third, "pkg")["changes"])
        self.assertIsNone(self.step(third, "pkg")["backup"])
        self.assertEqual((self.pkg_dir / "flow" / "dispatch.md").read_bytes(),
                         (PKG / "flow/dispatch.md").read_bytes())
        self.assertEqual(self.backups(self.state_home, "pkg"), [])

    def test_switch_link_to_copy_and_back(self) -> None:
        self.install_json("--host", "claude", *self.ws_args())
        self.assertTrue(self.pkg_dir.is_symlink())
        self.install_json("--host", "claude", "--mode", "copy", *self.ws_args())
        self.assertFalse(self.pkg_dir.is_symlink())
        self.install_json("--host", "claude", "--mode", "link", *self.ws_args())
        self.assert_link(self.pkg_dir, PKG)
        self.assertEqual(self.backups(self.state_home, "pkg"), [])  # 两次切换都不留备份
        self.assertEqual(self.all_backups(), [])

    def test_rerun_hint_works_for_copy_install(self) -> None:
        """提示里给 copy 方式装的人的重跑写法（python3 ~/.drover/pkg/install.py 再加 --mode copy）照敲就过：跑的是副本自己，
        包目录那一项认得出"就是当前运行的这份副本"，退出码 0；"下一步"里的重跑命令带着这句。"""
        out = self.install_json("--host", "claude", "--mode", "copy", *self.ws_args())
        self.assertIn(f"{RERUN} --oncall{COPY_NOTE}", "\n".join(out["next_steps"]))
        again = self.install_json("--host", "claude", "--mode", "copy", script=self.pkg_dir / "install.py")
        self.assertTrue(again["ok"], dump_steps(again))
        self.assertEqual(self.step(again, "pkg")["state"], "就是当前运行的这份副本")
        self.assertEqual(self.load(self.state)["mode"], "copy")


# ---------------------------------------------------------------- 备份与幂等


class BackupIdempotencyTests(InstallTestBase):
    def test_backup_then_idempotent(self) -> None:
        self.write(self.command, "旧的 drover 命令\n")
        self.write(self.bin, "#!/bin/sh\necho old\n")
        old_skill = self.skill / "SKILL.md"
        self.write(old_skill, "---\nname: drover\n---\n旧的技能\n")
        self.write_json(self.settings, {"permissions": {"allow": ["Bash(git:*)"]}})
        self.set_herdr(claude="current (v11)", codex="outdated (v9)")

        first = self.install_json("--host", "both", *self.ws_args())
        self.assertTrue(first["ok"])
        cmd_bak = self.backups(self.command.parent, "drover.md")
        self.assertEqual(len(cmd_bak), 1)
        self.assertEqual(cmd_bak[0].read_text(), "旧的 drover 命令\n")
        bin_bak = self.backups(self.bin.parent, "drover")
        self.assertEqual(len(bin_bak), 1)
        self.assertEqual(bin_bak[0].read_text(), "#!/bin/sh\necho old\n")
        # Codex 会扫描 skills 目录：技能目录的备份不放在原地，放到 ~/.drover/backups/codex-skills/
        self.assertEqual(self.backups(self.codex / "skills", "drover"), [])
        skill_bak = self.backups(self.state_home / "backups" / "codex-skills", "drover")
        self.assertEqual(len(skill_bak), 1)
        self.assertEqual((skill_bak[0] / "SKILL.md").read_text(), "---\nname: drover\n---\n旧的技能\n")
        self.assert_link(self.command, self.pkg_dir / "flow" / "dispatch.md")
        self.assert_link(self.bin, self.pkg_dir / "bin" / "drover")
        self.assertIn("integration install codex", self.herdr_calls())  # 不是 current 就装
        self.assertNotIn("integration install claude", self.herdr_calls())

        backups_before = self.all_backups()
        agents_before = self.agents.read_bytes()
        second = self.install_json("--host", "both", *self.ws_args())
        self.assertTrue(second["ok"])
        self.assertEqual([s["key"] for s in second["steps"] if s["changes"]], [])  # 全部跳过
        self.assertEqual(self.all_backups(), backups_before)  # 不产生新备份
        self.assertEqual(self.agents.read_bytes(), agents_before)
        for path, rules in [(self.settings, self.global_rules), (self.ws_settings, self.ws_rules)]:
            allow = self.load(path)["permissions"]["allow"]
            for rule in rules:
                self.assertEqual(allow.count(rule), 1, f"{path.name} 里 {rule} 重复了")

    def test_same_content_replaced_without_backup(self) -> None:
        self.write(self.command, (PKG / "flow" / "dispatch.md").read_text())
        out = self.install_json("--host", "claude", *self.ws_args())
        step = self.step(out, "claude-command")
        self.assertTrue(step["changes"])
        self.assertIsNone(step["backup"])
        self.assert_link(self.command, self.pkg_dir / "flow" / "dispatch.md")
        self.assertEqual(self.backups(self.command.parent, "drover.md"), [])

    def test_existing_config_kept_unless_explicit(self) -> None:
        self.write_json(self.config, {"workspace": "~/ws", "repo_dirs": ["~/ws/a"], "extra": 1})
        self.install_json("--host", "claude")  # 不传 --workspace / --repo-dir：沿用
        self.assertEqual(self.load(self.config), {"workspace": "~/ws", "repo_dirs": ["~/ws/a"], "extra": 1})
        self.assert_block(self.agents.read_text())  # workspace 取自已有配置
        self.install_json("--host", "claude", "--repo-dir", str(self.ws / "b"))  # 只改显式传的键
        self.assertEqual(self.load(self.config), {"workspace": "~/ws", "repo_dirs": ["~/ws/b"], "extra": 1})
        self.assertEqual(len(self.backups(self.state_home, "config.json")), 1)


# ---------------------------------------------------------------- 权限规则的范围


class PermissionScopeTests(InstallTestBase):
    """全局 settings 对本机所有 Claude Code 会话生效（含 worker）：只放行 drover heavy（worker 只用它，它有命令名单）。
    整个 drover CLI（accept --verify 跑任意命令、push、cleanup、prompt……）只在主工作台的 settings 里放行：主会话、编排者
    都在主工作台里起。旧版本加进全局的宽规则，重跑 install（含自动更新）时换掉。"""

    def test_global_only_heavy_workspace_whole_cli(self) -> None:
        out = self.install_json("--host", "claude", *self.ws_args())
        self.assertTrue(out["ok"], dump_steps(out))
        allow = self.load(self.settings)["permissions"]["allow"]
        self.assertEqual([r for r in allow if "/bin/drover" in r], [HEAVY_RULE, self.heavy_full])
        ws_allow = self.load(self.ws_settings)["permissions"]["allow"]
        self.assertEqual([r for r in ws_allow if "/bin/drover" in r], [CLI_RULE, self.cli_full])
        record = self.load(self.state)["added_rules"]
        self.assertEqual([r for r in record[str(self.settings)] if "/bin/drover" in r], [HEAVY_RULE, self.heavy_full])
        self.assertEqual([r for r in record[str(self.ws_settings)] if "/bin/drover" in r], [CLI_RULE, self.cli_full])

    def test_full_path_rules_added_by_rerun_and_uninstalled(self) -> None:
        """装过的机器升级到放行完整路径写法的版本：--check、--dry-run 各报缺一条、写明是哪条，重跑 install 补上（别的不动），
        --check 通过；--uninstall 两种写法都删，用户自己加的完整路径规则留着"""
        self.install_json("--host", "claude", *self.ws_args())
        own = f"Bash({self.bin} watch *)"
        full = {"claude-settings": (self.settings, self.heavy_full), "workspace-settings": (self.ws_settings, self.cli_full)}
        record = self.load(self.state)
        for path, rule in full.values():
            data = self.load(path)
            data["permissions"]["allow"].remove(rule)
            data["permissions"]["allow"].append(own)
            self.write_json(path, data)
            record["added_rules"][str(path)].remove(rule)
        self.write_json(self.state, record)

        for out in (self.install_json("--check", rc=1), self.install_json("--dry-run", "--host", "claude")):
            for key, (_, rule) in full.items():
                self.assertEqual(self.step(out, key)["action"], f"追加：{rule}")
        self.assertTrue(self.install_json("--host", "claude")["ok"])
        for path, rule in full.values():
            self.assertEqual(self.load(path)["permissions"]["allow"][-2:], [own, rule])
        self.assertTrue(self.install_json("--check")["ok"])

        self.assertTrue(self.install_json("--uninstall")["ok"])
        for path, _ in full.values():
            self.assertEqual(self.load(path)["permissions"]["allow"], [own])

    def test_rerun_replaces_old_wide_rule(self) -> None:
        """旧版本装出来的样子：全局有 Bash(~/.drover/bin/drover:*)（安装记录里也记着）、主工作台没有。--check 报这两项没装对；
        重跑 install 把宽规则从全局删掉、加上 heavy 那条，主工作台加上整个 CLI；用户自己的规则不动、不重排，改之前备份一份；
        安装记录跟着改（--uninstall 按它撤）；再跑一次什么都不改，--check 通过"""
        self.install_json("--host", "claude", *self.ws_args())
        settings = self.load(self.settings)
        allow = settings["permissions"]["allow"]
        allow[allow.index(HEAVY_RULE)] = CLI_RULE
        allow.insert(0, "Bash(git:*)")
        self.write_json(self.settings, settings)
        ws_settings = self.load(self.ws_settings)
        ws_settings["permissions"]["allow"].remove(CLI_RULE)
        self.write_json(self.ws_settings, ws_settings)
        record = self.load(self.state)
        record["added_rules"] = {str(self.settings): [CLI_RULE, *self.global_rules[1:]],
                                 str(self.ws_settings): self.ws_rules[1:]}
        self.write_json(self.state, record)

        check = self.install_json("--check", rc=1)
        verdicts = dict(zip([s["key"] for s in check["steps"]], check["verdicts"]))
        self.assertEqual((verdicts["claude-settings"], verdicts["workspace-settings"]), ("fail", "fail"))
        self.assertIn(CLI_RULE, self.step(check, "claude-settings")["action"])

        out = self.install_json("--host", "claude")
        self.assertTrue(out["ok"], dump_steps(out))
        allow = self.load(self.settings)["permissions"]["allow"]
        self.assertNotIn(CLI_RULE, allow)
        self.assertEqual(allow[0], "Bash(git:*)")
        self.assertEqual(allow.count(HEAVY_RULE), 1)
        self.assertEqual(len(self.backups(self.claude, "settings.json")), 1)
        self.assertEqual(self.load(self.ws_settings)["permissions"]["allow"].count(CLI_RULE), 1)
        rules = self.load(self.state)["added_rules"]
        self.assertNotIn(CLI_RULE, rules[str(self.settings)])
        self.assertIn(HEAVY_RULE, rules[str(self.settings)])
        self.assertIn(CLI_RULE, rules[str(self.ws_settings)])

        again = self.install_json("--host", "claude")
        self.assertEqual([s["key"] for s in again["steps"] if s["changes"]], [])
        self.assertTrue(self.install_json("--check")["ok"])


# ---------------------------------------------------------------- 安装记录的 installed_commit


class InstalledCommitTests(InstallTestBase):
    """安装记录的 installed_commit：drover 自己的各项都装好时，记下包所在仓库（clone）的 HEAD。自动更新拿它和 clone 的 HEAD
    比，不一样（上次没装好、进程被杀）就重跑 install；有失败项时不改，留着上次装好的那个。"""

    @staticmethod
    def pkg_head() -> str:
        return subprocess.run(["git", "-C", str(PKG), "rev-parse", "HEAD"], capture_output=True, text=True,
                              check=True, timeout=60).stdout.strip()

    def test_recorded_on_success_kept_on_failure(self) -> None:
        self.install_json("--host", "claude", *self.ws_args())
        self.assertEqual(self.load(self.state)["installed_commit"], self.pkg_head())
        record = self.load(self.state)
        record["installed_commit"] = "0" * 40  # 当成上次装好的是一个旧提交
        self.write_json(self.state, record)
        good = self.agents.read_text()
        self.agents.write_text(good + BEGIN + "\n多出来的开头标记\n")  # 标记不成对：路由区块那一项失败
        out = self.install_json("--host", "claude", rc=1)
        self.assertFalse(out["ok"])
        self.assertEqual(self.load(self.state)["installed_commit"], "0" * 40)
        self.agents.write_text(good)
        out = self.install_json("--host", "claude")
        self.assertEqual([s["key"] for s in out["steps"] if s["changes"]], ["state"])  # 别的项都不用改，照样补记
        self.assertEqual(self.load(self.state)["installed_commit"], self.pkg_head())

    def test_old_record_without_commit_gets_it(self) -> None:
        """旧版本写的安装记录没有 installed_commit、各项都已装好：重跑只改安装记录这一项、补上；再跑什么都不改"""
        self.install_json("--host", "claude", *self.ws_args())
        record = self.load(self.state)
        record.pop("installed_commit")
        self.write_json(self.state, record)
        out = self.install_json("--host", "claude")
        self.assertEqual([s["key"] for s in out["steps"] if s["changes"]], ["state"])
        self.assertEqual(self.load(self.state)["installed_commit"], self.pkg_head())
        again = self.install_json("--host", "claude")
        self.assertEqual([s["key"] for s in again["steps"] if s["changes"]], [])


# ---------------------------------------------------------------- AGENTS.md 区块


class AgentsMdTests(InstallTestBase):
    def test_block_step_rereads_file(self) -> None:
        """区块那一步执行时重读 AGENTS.md：计划和执行之间隔着装飞书插件（最长 600 秒），这段时间里区块外的改动（比如主会话
        按你的话改"本机补充"）不被计划时读到的旧内容盖掉。假 herdr 装插件时往 AGENTS.md 末尾追加一段来模拟"""
        head = "# 我的工作台\n\n上面的个人内容\n\n"
        self.write(self.agents, head + BEGIN + "\n旧的路由规则\n" + END + "\n")
        added = "\n## 本机补充\n\n- 装插件那几分钟里新写的一条\n"
        self.set_herdr(plugin_install_appends=[str(self.agents), added])
        out = self.install_json("--host", "claude", *self.ws_args(), "--oncall")
        self.assertTrue(self.step(out, "oncall-plugin")["result"].startswith("完成"), dump_steps(out))
        self.assertTrue(self.step(out, "routing")["result"].startswith("完成"), dump_steps(out))
        text = self.agents.read_text()
        self.assertTrue(text.startswith(head + BEGIN), text[:200])
        self.assertTrue(text.endswith(added), text[-300:])
        self.assert_block(text)

    def test_personal_without_markers_appends_block(self) -> None:
        personal = "# 我的工作台\n\n个人规则：仓库在 ~/ws/company 下。\n"
        self.write(self.agents, personal)
        p = self.run_install("--host", "claude", *self.ws_args())
        self.assertIn("已有内容可能和路由规则重复，请检查", p.stdout)
        text = self.agents.read_text()
        self.assertTrue(text.startswith(personal.rstrip("\n") + "\n\n" + BEGIN))  # 个人内容一字不改
        self.assert_block(text)
        bak = self.backups(self.ws, "AGENTS.md")
        self.assertEqual(len(bak), 1)
        self.assertEqual(bak[0].read_text(), personal)

    def test_existing_block_only_block_replaced(self) -> None:
        head = "# 我的工作台\n\n上面的个人内容\n\n"
        tail = "\n\n## 本机补充\n\n- 下面的个人内容\n"
        self.write(self.agents, head + BEGIN + "\n旧的路由规则\n" + END + tail)
        out = self.install_json("--host", "claude", *self.ws_args())
        self.assertIsNone(self.step(out, "routing")["backup"])  # 替换区块不备份
        text = self.agents.read_text()
        self.assertTrue(text.startswith(head + BEGIN))
        self.assertTrue(text.endswith(END + tail))
        self.assertNotIn("旧的路由规则", text)
        self.assert_block(text)
        self.assertEqual(self.backups(self.ws, "AGENTS.md"), [])

    def test_unpaired_markers_left_alone(self) -> None:
        broken = "# 工作台\n" + BEGIN + "\n没有结束标记\n"
        self.write(self.agents, broken)
        out = self.install_json("--host", "claude", *self.ws_args(), rc=1)
        self.assertFalse(out["ok"])
        self.assertEqual(self.step(out, "routing")["level"], "fail")
        self.assertEqual(self.agents.read_text(), broken)

    def test_claude_md_appended(self) -> None:
        self.write(self.claude_md, "# 个人 CLAUDE.md\n不以换行结尾")
        self.install_json("--host", "claude", *self.ws_args())
        self.assertEqual(self.claude_md.read_text(), "# 个人 CLAUDE.md\n不以换行结尾\n@AGENTS.md\n")
        self.assertEqual(len(self.backups(self.ws, "CLAUDE.md")), 1)


# ---------------------------------------------------------------- --check


class CheckTests(InstallTestBase):
    def test_check_ok_then_missing_link(self) -> None:
        self.install_json("--host", "both", *self.ws_args())
        ok = self.install_json("--check")  # 不传 --host：按安装记录查两个宿主
        self.assertTrue(ok["ok"], json.dumps(ok, ensure_ascii=False, indent=1))
        self.assertEqual(ok["hosts"], ["claude", "codex"])
        self.assertNotIn("fail", ok["verdicts"])
        self.assertEqual(self.step(ok, "chain")["level"], "ok")
        self.assertEqual(self.run_install("--check").returncode, 0)

        self.command.unlink()
        bad = self.install_json("--check", rc=1)
        self.assertFalse(bad["ok"])
        failed = [s["key"] for s, v in zip(bad["steps"], bad["verdicts"]) if v == "fail"]
        self.assertEqual(failed, ["claude-command"])
        p = self.run_install("--check", rc=1)
        self.assertIn("[✗] Claude Code 的 /drover 命令  ~/.claude/commands/drover.md", p.stdout)
        self.assertIn("没装对：Claude Code 的 /drover 命令", p.stdout)

    def test_check_reports_integration_and_stale_block(self) -> None:
        self.install_json("--host", "claude", *self.ws_args(), "--oncall")
        self.set_herdr(claude="outdated (v3)")
        text = self.agents.read_text().replace(END, "区块里被手改的一行\n" + END)
        self.agents.write_text(text)
        calls_before = len(self.herdr_calls())
        out = self.install_json("--check", rc=1)
        verdicts = dict(zip([s["key"] for s in out["steps"]], out["verdicts"]))
        self.assertEqual(verdicts["claude-integration"], "fail")
        self.assertEqual(verdicts["routing"], "warn")  # 区块过期只提示
        # --check 只查不装：只有只读的 integration status、plugin list、config-dir（插件装着时目录本来就在）
        self.assertEqual(sorted(set(self.herdr_calls()[calls_before:])),
                         ["integration status", "plugin config-dir " + PLUGIN_ID, "plugin list --json"])


# ---------------------------------------------------------------- Codex 规则读取上限（project_doc_max_bytes）


DOC_LIMIT_LABEL = "Codex 规则读取上限"
DOC_LIMIT_DEFAULT = 32768  # Codex 没设 project_doc_max_bytes 时读项目说明的上限（字节）
DOC_LIMIT_FIX = "project_doc_max_bytes = 131072"  # 提示里让加进 config.toml 顶层的那一行（现在的规则文件算出来的建议值）


class CodexDocLimitTests(InstallTestBase):
    """Codex 只读主工作台 AGENTS.md 的前 project_doc_max_bytes 字节（config.toml 的顶层键，默认 32768），后面的直接丢掉。
    drover 的路由区块本身就比默认值大：选了 codex 宿主、装完之后的 AGENTS.md 比上限大时 install / --check 只提示，
    不改 config.toml。"""

    def setUp(self) -> None:
        super().setUp()
        self.codex_config = self.codex / "config.toml"

    def install_codex(self, *args: str, rc: int = 0) -> dict:
        return self.install_json("--host", "codex", *self.ws_args(), *args, rc=rc)

    def doc_step(self, out: dict) -> dict:
        return self.step(out, "codex-doc-limit")

    def agents_bytes(self) -> int:
        return len(self.agents.read_bytes())

    @staticmethod
    def result_line(text: str) -> str:
        return next(x for x in text.splitlines() if x.startswith("结果："))

    def test_fresh_install_warns_and_leaves_config_alone(self) -> None:
        """全新安装（AGENTS.md 装之前不存在）、config.toml 没设上限：输出里有这条提示，带实际字节数、32768 和要加的那一行；
        config.toml 一个字节没变"""
        config = 'model = "x"\n\n[tui]\nfoo = 1\n'
        self.write(self.codex_config, config)
        self.assertFalse(self.agents.exists())
        p = self.run_install("--host", "codex", *self.ws_args())
        size = self.agents_bytes()
        self.assertGreater(size, DOC_LIMIT_DEFAULT)  # 路由区块本身就比默认上限大
        self.assertIn(f"{DOC_LIMIT_LABEL}  ~/.codex/config.toml", p.stdout)
        for part in (f"AGENTS.md {size} 字节", f"读取上限 {DOC_LIMIT_DEFAULT} 字节", "没设 project_doc_max_bytes",
                     f"前 {DOC_LIMIT_DEFAULT} 字节", DOC_LIMIT_FIX, "只提示，不自动改", f"提示：{DOC_LIMIT_LABEL}："):
            self.assertIn(part, p.stdout)
        self.assertEqual(self.codex_config.read_bytes(), config.encode())

    def test_no_config_file_counts_as_default(self) -> None:
        """~/.codex/config.toml 根本没有：和没设一样按默认 32768 算；只提示，不算失败，也不新建 config.toml"""
        out = self.install_codex()
        st = self.doc_step(out)
        self.assertEqual((st["level"], st["changes"], st["action"], st["path"]),
                         ("warn", False, "只提示，不自动改", "~/.codex/config.toml"), st)
        for part in (f"{self.agents_bytes()} 字节", str(DOC_LIMIT_DEFAULT), "没设"):
            self.assertIn(part, st["state"])
        # 提示里有后果、修法（加在顶层、新开的会话生效），也说了只用 Claude Code 当主会话的不受影响
        for part in (DOC_LIMIT_FIX, "第一个 [表] 之前", "新开的 Codex 会话", "Claude Code"):
            self.assertIn(part, st["note"])
        self.assertIn(f"{DOC_LIMIT_LABEL}：{st['note']}", out["notes"])
        self.assertTrue(out["ok"])
        self.assertFalse(self.codex_config.exists())

    def test_check_hint_until_limit_raised(self) -> None:
        """--check：没设上限时这一项是提示（退出码照样 0，结果行"有提示"里有它）；顶层设了 131072（带下划线、行尾带注释的
        写法也认）后不再是提示"""
        self.install_codex()
        size = self.agents_bytes()
        out = self.install_json("--check")
        self.assertTrue(out["ok"], dump_steps(out))
        verdicts = dict(zip([s["key"] for s in out["steps"]], out["verdicts"]))
        self.assertEqual(verdicts["codex-doc-limit"], "warn")
        text = self.run_install("--check", rc=0).stdout
        self.assertIn(f"[!] {DOC_LIMIT_LABEL}  ~/.codex/config.toml", text)
        for part in (f"AGENTS.md {size} 字节", str(DOC_LIMIT_DEFAULT), DOC_LIMIT_FIX):
            self.assertIn(part, text)
        self.assertTrue(self.result_line(text).startswith("结果：安装完整；有提示："), self.result_line(text))
        self.assertIn(DOC_LIMIT_LABEL, self.result_line(text))

        for line in ("project_doc_max_bytes = 131072", "project_doc_max_bytes = 131_072  # 让 Codex 读全 drover 规则",
                     "project_doc_max_bytes=131072"):
            with self.subTest(line=line):
                self.write(self.codex_config, f'model = "x"\n{line}\n\n[tui]\nfoo = 1\n')
                st = self.doc_step(self.install_json("--check"))
                self.assertEqual((st["level"], st["note"]), ("ok", ""), st)
                for part in (f"{size} 字节", "131072"):
                    self.assertIn(part, st["state"])  # 没超过也写出两个数，方便人对
                text = self.run_install("--check").stdout
                self.assertIn(f"[✓] {DOC_LIMIT_LABEL}  ~/.codex/config.toml", text)
                self.assertNotIn(DOC_LIMIT_LABEL, self.result_line(text))

    def test_size_is_what_install_will_leave(self) -> None:
        """字节数按装完之后的内容算：磁盘上是个很小的旧区块（比上限小），计划里已经是换成新区块之后的字节数"""
        self.write(self.agents, "# 我的工作台\n\n" + BEGIN + "\n旧的路由规则\n" + END + "\n\n## 本机补充\n\n- 个人内容\n")
        self.assertLess(self.agents_bytes(), DOC_LIMIT_DEFAULT)
        planned = self.doc_step(self.install_codex("--dry-run"))
        self.assertEqual(planned["level"], "warn", planned)
        self.install_codex()
        self.assertIn(f"{self.agents_bytes()} 字节", planned["state"])
        self.assertIn(DOC_LIMIT_FIX, planned["note"])

    def test_limit_inside_table_does_not_count(self) -> None:
        """上限只写在某个 [表] 里的不算（Codex 只认顶层的）：照样提示，按没设算"""
        self.write(self.codex_config, 'model = "x"\n\n[profiles.big]\nproject_doc_max_bytes = 131072\n')
        st = self.doc_step(self.install_codex())
        self.assertEqual(st["level"], "warn", st)
        for part in ("没设", str(DOC_LIMIT_DEFAULT)):
            self.assertIn(part, st["state"])
        self.assertIn(DOC_LIMIT_FIX, st["note"])

    def test_limit_set_but_smaller_than_file(self) -> None:
        """设了但比文件小的照样提示，提示里是设的值（40000），不是默认的 32768"""
        self.write(self.codex_config, "project_doc_max_bytes = 40000\n")
        st = self.doc_step(self.install_codex())
        self.assertEqual(st["level"], "warn", st)
        self.assertIn("40000", st["state"])
        self.assertIn("前 40000 字节", st["note"])
        self.assertIn(DOC_LIMIT_FIX, st["note"])
        self.assertNotIn(str(DOC_LIMIT_DEFAULT), st["state"] + st["note"])

    def test_zero_limit_warns(self) -> None:
        """设成 0（Codex 这时一个字节都不读，也不出警告）照样提示"""
        self.write(self.codex_config, "project_doc_max_bytes = 0\n")
        st = self.doc_step(self.install_codex())
        self.assertEqual(st["level"], "warn", st)
        self.assertIn("project_doc_max_bytes = 0", st["state"])
        self.assertIn("一个字节都不读", st["note"])
        self.assertIn(DOC_LIMIT_FIX, st["note"])
        self.assertNotIn(str(DOC_LIMIT_DEFAULT), st["state"] + st["note"])

    def test_suggestion_doubles_for_large_file(self) -> None:
        """文件很大时建议值翻倍（从 131072 起，不到文件字节数的 1.5 倍就翻倍）：区块外垫到 15 万字节，设了 131072 的照样
        提示、让改成 262144；改成 262144 后不再提示"""
        self.install_codex()  # 先装一次，量出只有区块时多大
        block_only = self.agents.read_text()
        pad = "x" * (150000 - len(block_only.encode()))
        self.write(self.agents, "# 我的工作台\n\n" + pad + "\n\n" + block_only)
        size = self.agents_bytes()
        self.assertGreater(size, 131072)
        self.write(self.codex_config, "project_doc_max_bytes = 131072\n")
        st = self.doc_step(self.install_codex())
        self.assertEqual(st["level"], "warn", st)
        for part in (f"{size} 字节", "131072"):
            self.assertIn(part, st["state"])
        self.assertIn("project_doc_max_bytes = 262144", st["note"])
        self.assertNotIn(DOC_LIMIT_FIX, st["note"])
        self.write(self.codex_config, "project_doc_max_bytes = 262144\n")
        self.assertEqual(self.doc_step(self.install_codex())["level"], "ok")

    def test_claude_only_has_no_such_item(self) -> None:
        """只选 claude 时没有这一项（Claude Code 读 AGENTS.md 没有这个上限）"""
        out = self.install_json("--host", "claude", *self.ws_args())
        self.assertNotIn("codex-doc-limit", [s["key"] for s in out["steps"]])
        for text in (self.run_install("--host", "claude", *self.ws_args()).stdout, self.run_install("--check").stdout):
            self.assertNotIn(DOC_LIMIT_LABEL, text)
            self.assertNotIn("project_doc_max_bytes", text)

    def test_broken_block_falls_back_to_file_on_disk(self) -> None:
        """区块标记不成对（"主工作台路由区块"那一项报失败、不动文件）：这一项按磁盘上现有的文件算，不重复报失败"""
        for pad, level in ((0, "ok"), (40000, "warn")):
            with self.subTest(pad=pad):
                broken = "# 工作台\n" + "x" * pad + "\n" + BEGIN + "\n没有结束标记\n"
                self.write(self.agents, broken)
                out = self.install_codex(rc=1)
                self.assertEqual(self.step(out, "routing")["level"], "fail")
                st = self.doc_step(out)
                self.assertEqual(st["level"], level, st)
                self.assertIn(f"{len(broken.encode())} 字节", st["state"])
                self.assertEqual(self.agents.read_text(), broken)

    def test_check_without_workspace(self) -> None:
        """没装过（没有 config.json）时 --check：主工作台查不了由"主工作台路由区块"那一项报，这一项不跟着报"""
        out = self.install_json("--check", "--host", "codex", rc=1)
        self.assertEqual(self.step(out, "routing")["level"], "fail")
        st = self.doc_step(out)
        self.assertEqual((st["level"], st["note"]), ("ok", ""), st)


# ---------------------------------------------------------------- --profile


class ProfileTests(InstallTestBase):
    def test_profile_written_on_fresh_install(self) -> None:
        out = self.install_json("--host", "claude", *self.ws_args(), "--profile", "example")
        self.assertTrue(out["ok"])
        self.assertEqual(out["profile"], "example")
        self.assertEqual(self.load(self.config), {"workspace": "~/ws", "repo_dirs": ["~/ws"], "profile": "example"})
        step = self.step(out, "profile")
        self.assertEqual(step["level"], "ok")
        self.assertEqual(step["path"], str(PKG / "profiles" / "example"))
        # 包里的 profile 解析得到，--check 也认（按装好的包解析）
        check = self.install_json("--check")
        self.assertEqual(dict(zip([s["key"] for s in check["steps"]], check["verdicts"]))["profile"], "ok")

    def test_profile_only_changes_that_key(self) -> None:
        self.write_json(self.config, {"workspace": "~/ws", "repo_dirs": ["~/ws/a"], "extra": 1})
        out = self.install_json("--host", "claude", "--profile", "example")
        self.assertIn("只改显式传的键", self.step(out, "config")["action"])
        self.assertEqual(self.load(self.config),
                         {"workspace": "~/ws", "repo_dirs": ["~/ws/a"], "extra": 1, "profile": "example"})
        self.assertEqual(len(self.backups(self.state_home, "config.json")), 1)  # 改之前备份
        # 再装一次不传 --profile：沿用，不再备份
        self.install_json("--host", "claude")
        self.assertEqual(self.load(self.config)["profile"], "example")
        self.assertEqual(len(self.backups(self.state_home, "config.json")), 1)
        # 其他项都已装好时，--dry-run --profile 只计划改 config（外加安装记录），不写
        team = self.home / "team-profile"
        (team / "repos").mkdir(parents=True)
        before = self.snapshot()
        dry = self.install_json("--host", "claude", "--profile", str(team), "--dry-run")
        self.assertEqual([s["key"] for s in dry["steps"] if s["changes"]], ["config", "state"])
        self.assertEqual(self.snapshot(), before)
        # 写路径：存成 ~/… 的绝对形式，其他键不动
        self.install_json("--host", "claude", "--profile", str(team))
        self.assertEqual(self.load(self.config),
                         {"workspace": "~/ws", "repo_dirs": ["~/ws/a"], "extra": 1, "profile": "~/team-profile"})
        self.assertEqual(len(self.backups(self.state_home, "config.json")), 2)

    def test_profile_none_clears_key(self) -> None:
        self.write_json(self.config, {"workspace": "~/ws", "repo_dirs": ["~/ws"], "profile": "example", "extra": 1})
        dry = self.install_json("--host", "claude", "--profile", "none", "--dry-run")
        self.assertIn("去掉 profile", self.step(dry, "config")["action"])
        self.assertEqual(self.load(self.config)["profile"], "example")  # dry-run 不写
        out = self.install_json("--host", "claude", "--profile", "none")
        self.assertIsNone(out["profile"])
        self.assertEqual(self.load(self.config), {"workspace": "~/ws", "repo_dirs": ["~/ws"], "extra": 1})
        self.assertEqual(len(self.backups(self.state_home, "config.json")), 1)
        self.assertEqual(self.step(out, "profile")["level"], "ok")  # 没配置 profile 不算错

    def test_profile_not_found(self) -> None:
        self.install_json("--host", "claude", *self.ws_args())
        before = self.config.read_text()
        # 显式传一个解析不到的 profile：直接报错，不写
        p = self.run_install("--host", "claude", "--profile", "no-such-team", rc=2)
        self.assertIn("no-such-team", p.stderr)
        self.assertIn("包里有的 profile：example；", p.stderr)  # 列出包里有的 profile
        self.assertEqual(self.config.read_text(), before)
        # config 里手写了一个不存在的 profile：--check 报 ✗
        self.write_json(self.config, {"workspace": "~/ws", "repo_dirs": ["~/ws"], "profile": "no-such-team"})
        out = self.install_json("--check", rc=1)
        self.assertFalse(out["ok"])
        verdicts = dict(zip([s["key"] for s in out["steps"]], out["verdicts"]))
        self.assertEqual(verdicts["profile"], "fail")
        self.assertEqual([k for k, v in verdicts.items() if v == "fail"], ["profile"])
        text = self.run_install("--check", rc=1).stdout
        self.assertIn("[✗] 团队 profile", text)
        self.assertIn("没装对：团队 profile", text)
        # 路径形式的 profile 目录不存在也一样
        self.write_json(self.config, {"workspace": "~/ws", "repo_dirs": ["~/ws"], "profile": "~/gone-profile"})
        out = self.install_json("--check", rc=1)
        self.assertEqual(self.step(out, "profile")["level"], "fail")
        self.assertIn("gone-profile", self.step(out, "profile")["path"])


# ---------------------------------------------------------------- --uninstall


class UninstallTests(InstallTestBase):
    def test_uninstall_link_both(self) -> None:
        personal = "# 我的工作台\n\n个人内容\n"
        self.write(self.agents, personal)
        self.write_json(self.settings, {"model": "opus", "permissions": {"allow": ["Read(~/.drover/**)"]}})
        ws_settings = {"permissions": {"allow": ["Skill(code-review)"]}, "enabledMcpjsonServers": ["x"]}
        self.write_json(self.ws_settings, ws_settings)
        task = self.state_home / "some-task" / "dispatch.md"
        self.write(task, "# dispatch: some-task\n")
        wt_file = self.home / ".herdr" / "worktrees" / "repo" / "task-x" / "a.txt"
        self.write(wt_file, "worktree 里的改动\n")
        self.install_json("--host", "both", *self.ws_args())
        self.assertTrue(self.pkg_dir.is_symlink())

        p = self.run_install("--uninstall")
        for gone in [self.pkg_dir, self.bin, self.command, self.skill, self.claude_skill,
                     self.codex / "skills" / "herdr", self.claude_md, self.state]:
            self.assertFalse(gone.exists() or gone.is_symlink(), f"{gone} 应该被撤掉")
        self.assertTrue(PKG.is_dir())  # clone 本身不动
        self.assertIn(f"动作：删除软链（{PKG_DIR_KEPT}）", p.stdout)  # 包目录这一项说的也是这个
        self.assertEqual(self.agents.read_text(), personal)  # 区块外内容不变，区块去掉
        settings = self.load(self.settings)
        self.assertEqual(settings["model"], "opus")
        self.assertEqual(settings["permissions"]["allow"], ["Read(~/.drover/**)"])  # 原来就有的规则保留
        self.assertEqual(self.load(self.ws_settings), ws_settings)
        self.assertTrue(self.config.is_file())  # config.json 保留
        self.assertEqual(task.read_text(), "# dispatch: some-task\n")  # 任务记录不动
        self.assertEqual(wt_file.read_text(), "worktree 里的改动\n")
        self.assertIn("备份（不自动还原", p.stdout)
        self.assertIn("settings.json.bak-drover-", p.stdout)
        self.assertIn("AGENTS.md.bak-drover-", p.stdout)
        self.assertEqual(self.backups(self.claude, "settings.json")[0].exists(), True)  # 备份留着

    def test_uninstall_copy_and_new_files(self) -> None:
        self.install_json("--host", "claude", "--mode", "copy", *self.ws_args())
        self.assertTrue((self.pkg_dir / ".drover-copy").is_file())
        self.assertTrue(self.ws_settings.exists())
        out = self.install_json("--uninstall")
        self.assertTrue(out["ok"])
        self.assertFalse(self.pkg_dir.exists())  # copy 的副本删掉
        self.assertFalse(self.bin.is_symlink())
        self.assertFalse(self.agents.exists())  # install 新建的 AGENTS.md，去掉区块后为空 → 删
        self.assertFalse(self.ws_settings.exists())  # install 新建的 settings.local.json，规则删完为空 → 删
        self.assertFalse(self.settings.exists())  # ~/.claude/settings.json 同理

    def test_uninstall_one_host_keeps_shared(self) -> None:
        self.install_json("--host", "both", *self.ws_args())
        self.install_json("--uninstall", "--host", "claude")
        self.assertFalse(self.command.is_symlink())
        # Codex 还装着：包、CLI 入口、路由区块、被 Codex 软链引用的 herdr 技能都留着
        self.assertTrue(self.pkg_dir.is_symlink())
        self.assertTrue(self.bin.is_symlink())
        self.assertTrue(self.claude_skill.is_file())
        self.assertIn(BEGIN, self.agents.read_text())
        self.assertEqual(self.load(self.state)["hosts"], ["codex"])
        self.assertEqual(self.install_json("--check")["hosts"], ["codex"])

    def test_uninstall_leaves_foreign_links(self) -> None:
        other = self.home / "elsewhere.md"
        self.write(other, "别人的命令\n")
        self.command.parent.mkdir(parents=True)
        os.symlink(str(other), str(self.command))
        out = self.install_json("--uninstall", "--host", "claude")
        self.assertEqual(self.step(out, "claude-command")["changes"], False)
        self.assertTrue(self.command.is_symlink())
        self.assertFalse(self.state.exists())  # 没有安装记录时不凭空写一份


# ---------------------------------------------------------------- --dry-run


class DryRunTests(InstallTestBase):
    def test_dry_run_writes_nothing(self) -> None:
        self.write(self.agents, "# 个人\n")
        self.write(self.command, "旧命令\n")
        self.write_json(self.settings, {"permissions": {"allow": []}})
        before = self.snapshot()
        out = self.install_json("--dry-run", "--host", "both", "--mode", "link", *self.ws_args(),
                                "--repo-dir", str(self.ws))
        self.assertEqual(out["command"], "dry-run")
        self.assertTrue(self.step(out, "claude-command")["backup"])  # 计划里写明会备份
        self.assertIn("追加", self.step(out, "routing")["action"])
        self.assertEqual(self.snapshot(), before)
        calls = self.herdr_calls()
        self.assertIn("integration status", calls)  # 只读查询可以跑
        self.assertFalse([c for c in calls if c.startswith("integration install") or c == "--skill"])

        p = self.run_install("--dry-run", "--host", "both", *self.ws_args())
        for word in ["现状：", "动作：", "备份：", "dry-run"]:
            self.assertIn(word, p.stdout)
        self.assertEqual(self.snapshot(), before)

    def test_uninstall_dry_run_writes_nothing(self) -> None:
        self.install_json("--host", "both", *self.ws_args())
        before = self.snapshot()
        out = self.install_json("--uninstall", "--dry-run")
        self.assertTrue([s for s in out["steps"] if s["changes"]])
        self.assertEqual(self.snapshot(), before)


# ---------------------------------------------------------------- cd+git 拦截 hook（~/.claude/settings.json 的 PreToolUse）


# 照本机 ~/.claude/settings.json 现在的形状造的 herdr hook（SessionStart），和一项用户自己的 PreToolUse。
HERDR_SESSION_START = [{"matcher": "^(startup|resume|clear|compact|fork)$", "hooks": [
    {"type": "command", "command": "bash '/Users/someone/.claude/hooks/herdr-agent-state.sh' session", "timeout": 10}]}]
USER_PRE_TOOL = {"matcher": "Edit|Write", "hooks": [{"type": "command", "command": "~/.claude/hooks/fmt.sh"}]}


def hook_stdin(command: str) -> bytes:
    return json.dumps({"session_id": "s", "hook_event_name": "PreToolUse", "tool_name": "Bash", "cwd": "/tmp",
                       "tool_input": {"command": command}, "agent_id": "a1", "agent_type": "Explore"}).encode()


class CdGitHookTests(InstallTestBase):
    def user_settings(self) -> dict:
        return {"model": "opus", "hooks": {"SessionStart": HERDR_SESSION_START, "PreToolUse": [USER_PRE_TOOL]},
                "statusLine": {"type": "command", "command": "sh ~/.claude/statusline-command.sh"}}

    def ours(self, settings: dict) -> list:
        return [h for g in settings.get("hooks", {}).get("PreToolUse", []) for h in g.get("hooks", [])
                if "cd_git_guard.py" in h.get("command", "")]

    def run_hook_command(self, command: str) -> subprocess.CompletedProcess:
        """照 Claude Code 的做法用 shell 跑 settings 里写的 hook 命令，stdin 是真实格式的 PreToolUse JSON。"""
        cmd = self.load(self.settings)["hooks"]["PreToolUse"][-1]["hooks"][0]["command"]
        return subprocess.run(["sh", "-c", cmd], input=hook_stdin(command), env=self.env, cwd=str(self.tmp),
                              capture_output=True, timeout=30)

    def assert_hook_works(self) -> None:
        deny = self.run_hook_command("cd /tmp/x && git log")
        self.assertEqual(deny.returncode, 0, deny.stderr)
        spec = json.loads(deny.stdout.decode())["hookSpecificOutput"]
        self.assertEqual(spec["permissionDecision"], "deny")
        self.assertIn("git -C /tmp/x log", spec["permissionDecisionReason"])
        allow = self.run_hook_command("git -C /tmp/x log")
        self.assertEqual((allow.returncode, allow.stdout), (0, b""))

    def test_hook_first_install_adds_it(self) -> None:
        out = self.install_json("--host", "claude", *self.ws_args())
        step = self.step(out, "claude-hook")
        self.assertTrue(step["changes"])
        self.assertEqual(step["state"], "不存在")
        settings = self.load(self.settings)
        self.assertEqual(settings["hooks"], {"PreToolUse": [{"matcher": "Bash", "hooks": [self.hook_entry()]}],
                                             "SessionStart": [{"hooks": [self.session_entry()]}],
                                             "UserPromptSubmit": [{"hooks": [self.prompt_entry()]}]})
        self.assertNotIn(str(PKG), self.hook_command())  # 指向装好的包，不是 clone 目录
        self.assertEqual(self.load(self.state)["added_hooks"],
                         {str(self.settings): [self.hook_command(), self.session_command(), self.prompt_command()]})
        self.assert_hook_works()
        check = self.install_json("--check")
        self.assertEqual(check["verdicts"][[s["key"] for s in check["steps"]].index("claude-hook")], "ok")

    def test_hook_keeps_existing_hooks_and_keys(self) -> None:
        original = self.user_settings()
        self.write_json(self.settings, original)
        before_text = self.settings.read_text()
        self.install_json("--host", "claude", *self.ws_args())
        settings = self.load(self.settings)
        self.assertEqual(settings["model"], "opus")
        self.assertEqual(settings["statusLine"], original["statusLine"])
        self.assertEqual(settings["hooks"]["SessionStart"],  # herdr 的 hook 原样保留，主会话登记 hook 追加在后面
                         HERDR_SESSION_START + [{"hooks": [self.session_entry()]}])
        self.assertEqual(settings["hooks"]["PreToolUse"],
                         [USER_PRE_TOOL, {"matcher": "Bash", "hooks": [self.hook_entry()]}])  # 别的项在前、不动
        # 权限规则和 hook 两项改的是同一个文件：只备份一份，内容是改之前的原文件
        bak = self.backups(self.claude, "settings.json")
        self.assertEqual(len(bak), 1)
        self.assertEqual(bak[0].read_text(), before_text)
        self.assert_hook_works()

    def test_hook_rerun_idempotent(self) -> None:
        self.write_json(self.settings, self.user_settings())
        self.install_json("--host", "claude", *self.ws_args())
        backups_before = self.all_backups()
        again = self.install_json("--host", "claude", *self.ws_args())
        self.assertEqual([s["key"] for s in again["steps"] if s["changes"]], [])
        self.assertIn("已有", self.step(again, "claude-hook")["state"])
        self.assertEqual(len(self.ours(self.load(self.settings))), 1)  # 不重复追加
        self.assertEqual(self.all_backups(), backups_before)

    def test_hook_stale_path_updated_in_place(self) -> None:
        """settings 里是 drover 的旧项（脚本路径变了）：就地更新那一项，同组里用户的 hook 不动，不重复追加。"""
        old_cmd = "python3 /old/clone/hooks/cd_git_guard.py"
        mine = {"type": "command", "command": "~/.claude/hooks/my-bash-guard.sh"}
        settings = self.user_settings()
        settings["hooks"]["PreToolUse"].append({"matcher": "Bash", "hooks": [mine, {"type": "command", "command": old_cmd}]})
        self.write_json(self.settings, settings)
        dry = self.install_json("--host", "claude", *self.ws_args(), "--dry-run")
        self.assertIn("旧项", self.step(dry, "claude-hook")["state"])
        self.assertIn("更新那一项", self.step(dry, "claude-hook")["action"])
        self.install_json("--host", "claude", *self.ws_args())
        pre = self.load(self.settings)["hooks"]["PreToolUse"]
        self.assertEqual(pre, [USER_PRE_TOOL, {"matcher": "Bash", "hooks": [mine, self.hook_entry()]}])
        self.assertEqual(self.load(self.state)["added_hooks"],
                         {str(self.settings): [self.hook_command(), self.session_command(), self.prompt_command()]})
        # check 也认旧项是"没装对"
        pre[1]["hooks"][1]["command"] = old_cmd
        self.write_json(self.settings, dict(self.load(self.settings), hooks={"PreToolUse": pre}))
        bad = self.install_json("--check", rc=1)
        self.assertEqual(self.step(bad, "claude-hook")["level"], "fail")

    def test_hook_dry_run_writes_nothing(self) -> None:
        self.write_json(self.settings, self.user_settings())
        before = self.snapshot()
        out = self.install_json("--host", "claude", *self.ws_args(), "--dry-run")
        step = self.step(out, "claude-hook")
        self.assertTrue(step["changes"])
        self.assertIn(self.hook_command(), step["action"])
        self.assertIn("matcher Bash", step["action"])
        self.assertEqual(self.snapshot(), before)
        text = self.run_install("--host", "claude", *self.ws_args(), "--dry-run").stdout
        self.assertIn("Claude Code 的 cd+git 拦截 hook  ~/.claude/settings.json", text)
        self.assertEqual(self.snapshot(), before)

    def test_hook_check_missing_then_ok(self) -> None:
        self.install_json("--host", "claude", *self.ws_args())
        self.assertTrue(self.install_json("--check")["ok"])
        settings = self.load(self.settings)
        del settings["hooks"]
        self.write_json(self.settings, settings)
        bad = self.install_json("--check", rc=1)
        failed = [s["key"] for s, v in zip(bad["steps"], bad["verdicts"]) if v == "fail"]
        self.assertEqual(failed, ["claude-hook", "claude-session-hook", "claude-prompt-hook"])
        self.assertIn("没装对：Claude Code 的 cd+git 拦截 hook", self.run_install("--check", rc=1).stdout)
        self.install_json("--host", "claude")  # 重跑补上
        self.assertTrue(self.install_json("--check")["ok"])

    def test_hook_uninstall_only_ours(self) -> None:
        original = self.user_settings()
        self.write_json(self.settings, original)
        self.install_json("--host", "claude", *self.ws_args())
        out = self.install_json("--uninstall")
        self.assertTrue(out["ok"])
        self.assertTrue(self.step(out, "claude-hook")["changes"])
        settings = self.load(self.settings)
        self.assertEqual(settings["hooks"], original["hooks"])  # herdr 的 SessionStart、用户的 PreToolUse 都在
        self.assertEqual((settings["model"], settings["statusLine"]), (original["model"], original["statusLine"]))

    def test_hook_uninstall_leaves_no_empty_structure(self) -> None:
        # 原来只有 herdr 的 SessionStart：撤完不留空的 PreToolUse
        self.write_json(self.settings, {"hooks": {"SessionStart": HERDR_SESSION_START}})
        self.install_json("--host", "claude", *self.ws_args())
        self.install_json("--uninstall")
        self.assertEqual(self.load(self.settings)["hooks"], {"SessionStart": HERDR_SESSION_START})
        # 原来没有 hooks：撤完也没有 hooks 键
        self.write_json(self.settings, {"model": "opus"})
        self.install_json("--host", "claude", *self.ws_args())
        self.install_json("--uninstall")
        self.assertNotIn("hooks", self.load(self.settings))
        # 原来没有 settings.json：install 新建的，撤完整个删掉
        self.settings.unlink()
        self.install_json("--host", "claude", *self.ws_args())
        self.install_json("--uninstall")
        self.assertFalse(self.settings.exists())

    def test_hook_uninstall_keeps_hand_added_copy(self) -> None:
        """安装记录里没有的不删：install 之前用户自己就加了一模一样的一项。"""
        settings = {"hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [self.hook_entry()]}]}}
        self.write_json(self.settings, settings)
        out = self.install_json("--host", "claude", *self.ws_args())
        self.assertFalse(self.step(out, "claude-hook")["changes"])
        # 记录里只有这次真加的主会话登记 hook、读新规则 hook，没有用户自己加的那一项
        self.assertEqual(self.load(self.state)["added_hooks"],
                         {str(self.settings): [self.session_command(), self.prompt_command()]})
        self.install_json("--uninstall")
        self.assertEqual(self.load(self.settings)["hooks"], settings["hooks"])

    def test_hook_uninstall_codex_keeps_it(self) -> None:
        self.install_json("--host", "both", *self.ws_args())
        self.install_json("--uninstall", "--host", "codex")
        self.assertEqual(len(self.ours(self.load(self.settings))), 1)
        self.assertEqual(self.load(self.state)["added_hooks"],
                         {str(self.settings): [self.hook_command(), self.session_command(), self.prompt_command()]})
        self.install_json("--uninstall", "--host", "claude")
        self.assertFalse(self.settings.exists())

    def test_hook_copy_mode(self) -> None:
        self.write_json(self.settings, self.user_settings())
        out = self.install_json("--host", "claude", "--mode", "copy", *self.ws_args())
        self.assertTrue(out["ok"])
        script = self.pkg_dir / "hooks" / "cd_git_guard.py"
        self.assertFalse(self.pkg_dir.is_symlink())
        self.assertEqual(script.read_bytes(), (PKG / "hooks" / "cd_git_guard.py").read_bytes())  # 随包复制
        self.assertEqual(self.ours(self.load(self.settings)), [self.hook_entry()])
        self.assert_hook_works()
        self.assertTrue(self.install_json("--check")["ok"])
        # 副本里的脚本没了：--check 报没装对；hook 命令本身放行（不挡住所有 Bash）
        script.unlink()
        bad = self.install_json("--check", rc=1)
        self.assertIn("脚本", self.step(bad, "claude-hook")["state"])
        gone = self.run_hook_command("cd /tmp/x && git log")
        self.assertEqual((gone.returncode, gone.stdout), (0, b""))
        self.assertTrue(self.install_json("--uninstall")["ok"])
        self.assertEqual(self.load(self.settings)["hooks"], self.user_settings()["hooks"])

    def test_hook_link_to_copy_and_back(self) -> None:
        self.install_json("--host", "claude", *self.ws_args())
        self.install_json("--host", "claude", "--mode", "copy", *self.ws_args())
        self.install_json("--host", "claude", "--mode", "link", *self.ws_args())
        self.assertEqual(self.ours(self.load(self.settings)), [self.hook_entry()])  # 路径不变，不重复
        self.assert_hook_works()

    def test_hook_in_help(self) -> None:
        text = self.run_install("--help").stdout
        self.assertIn("hooks.PreToolUse", text)
        self.assertIn("cd_git_guard.py", text)
        self.assertIn("git -C", text)


# ---------------------------------------------------------------- 装好的 drover CLI 能跑


PKG_ROOT_PROBE = '''import importlib.machinery, importlib.util, json, sys
loader = importlib.machinery.SourceFileLoader("drover_probe", sys.argv[1])
spec = importlib.util.spec_from_loader("drover_probe", loader)
mod = importlib.util.module_from_spec(spec)
loader.exec_module(mod)
print(json.dumps({"pkg_root": str(mod.PKG_ROOT), "doc": str(mod.DISPATCH_DOC), "doc_exists": mod.DISPATCH_DOC.is_file(),
                  "workspace": str(mod.TRUSTED_ROOT), "repo_dirs": [str(d) for d in mod.REPO_DIRS]}))
'''


class DroverChainTests(InstallTestBase):
    def run_cli(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run([str(self.bin), *args], env=self.env, cwd=str(self.tmp), capture_output=True,
                              text=True, timeout=60)

    def probe(self) -> dict:
        probe = self.tmp / "probe.py"
        probe.write_text(PKG_ROOT_PROBE)
        p = subprocess.run([sys.executable, str(probe), str(self.bin)], env=self.env, cwd=str(self.tmp),
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(p.returncode, 0, p.stderr)
        return json.loads(p.stdout)

    def run_chain(self, mode: str, expected_root: Path) -> None:
        """~/.drover/bin/drover 能跑，算出的 PKG_ROOT 是装好的那份包。"""
        self.install_json("--host", "claude", "--mode", mode, *self.ws_args())
        p = self.run_cli("--help")
        self.assertEqual(p.returncode, 0, p.stderr)
        p = self.run_cli("history", "--repo", "x")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertTrue(json.loads(p.stdout)["ok"])
        info = self.probe()
        self.assertEqual(Path(info["pkg_root"]), expected_root.resolve())
        self.assertTrue(info["doc_exists"], info)  # PKG_ROOT/flow/dispatch.md 存在

    def test_link_chain(self) -> None:
        self.run_chain("link", PKG)

    def test_copy_chain(self) -> None:
        self.run_chain("copy", self.pkg_dir)

    def test_cli_uses_new_names(self) -> None:
        """装好的 CLI 是改名后的：子命令 orch-start / orch-status，config 从 ~/.drover/config.json 读。"""
        self.install_json("--host", "claude", *self.ws_args())
        p = self.run_cli("--help")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("orch-start", p.stdout)
        self.assertIn("orch-status", p.stdout)
        info = self.probe()
        self.assertEqual(Path(info["workspace"]), self.ws)  # ~/.drover/config.json 生效
        self.assertEqual([Path(d) for d in info["repo_dirs"]], [self.ws])


# ---------------------------------------------------------------- 改名后的布局：只有 drover 这个名字


class NewLayoutTests(InstallTestBase):
    """新装只有新名字；用户自己写的 dispatch 命令 / 技能，install 和 --uninstall 都不碰、不备份。"""

    def assert_no_old_names(self, text: str, where: str) -> None:
        for old in OLD_NAMES:
            self.assertNotIn(old, text, f"{where} 里还有旧名字 {old}")

    def test_fresh_install_only_new_names(self) -> None:
        out = self.install_json("--host", "both", *self.ws_args())
        self.assertTrue(out["ok"])
        self.assert_link(self.pkg_dir, PKG)
        self.assert_link(self.bin, self.pkg_dir / "bin" / "drover")
        self.assert_link(self.command, self.pkg_dir / "flow" / "dispatch.md")
        self.assert_link(self.skill, self.pkg_dir / "codex" / "skills" / "drover")
        self.assertEqual(self.bin.resolve(), (PKG / "bin" / "drover").resolve())
        self.assertEqual((self.skill / "SKILL.md").resolve(), (PKG / "codex" / "skills" / "drover" / "SKILL.md").resolve())
        self.assertIn("name: drover", (self.skill / "SKILL.md").read_text())
        # ~/.herdr 下什么都不写，没有任何叫 dispatch 的入口
        self.assertFalse((self.home / ".herdr").exists())
        self.assertEqual([p for p in self.home_entries() if "dispatch" in p.name], [])
        self.assertEqual(sorted(os.listdir(self.state_home)), ["bin", "config.json", "drover-install.json", "pkg"])
        self.assertEqual(os.listdir(self.state_home / "bin"), ["drover"])
        for s in out["steps"]:
            self.assertNotIn("dispatch", s["path"], s)
        self.assertEqual(self.step(out, "pkg")["path"], "~/.drover/pkg")
        self.assertEqual(self.step(out, "bin")["path"], "~/.drover/bin/drover")
        self.assertEqual(self.step(out, "config")["path"], "~/.drover/config.json")
        self.assertEqual(self.step(out, "state")["path"], "~/.drover/drover-install.json")
        for path, rules in ((self.settings, self.global_rules), (self.ws_settings, self.ws_rules)):
            allow = self.load(path)["permissions"]["allow"]
            self.assertEqual(allow, rules)
            self.assert_no_old_names(json.dumps(allow), path.name)
        record = self.load(self.state)
        self.assert_no_old_names(json.dumps(record), "安装记录")

    def test_dry_run_and_help_show_only_new_layout(self) -> None:
        before = self.snapshot()
        text = self.run_install("--dry-run", "--host", "both", *self.ws_args()).stdout
        for new in ["~/.drover/pkg", "~/.drover/bin/drover", "~/.drover/config.json", "~/.claude/commands/drover.md",
                    "~/.codex/skills/drover", "Skill(drover)", "Bash(~/.drover/bin/drover:*)", "Read(~/.drover/**)"]:
            self.assertIn(new, text)
        self.assert_no_old_names(text, "--dry-run 输出")
        self.assertEqual(self.snapshot(), before)
        help_text = self.run_install("--help").stdout
        for new in ["~/.drover/pkg", "~/.drover/bin/drover", "/drover 命令", "~/.codex/skills/drover", "$drover",
                    "Skill(drover)", "~/.drover/backups/codex-skills/"]:
            self.assertIn(new, help_text)
        self.assert_no_old_names(help_text, "--help")
        self.assertNotIn("协调者", help_text)

    def user_owned_case(self, own: list) -> None:
        """own：用户自己的 dispatch 命令 / 技能（以及它们指向的东西）。装、查、卸都不碰它们，也不为它们备份。"""
        before = self.snapshot_of(*own)
        self.assertTrue(before)
        out = self.install_json("--host", "both", *self.ws_args())
        self.assertTrue(out["ok"])
        self.assertFalse([s for s in out["steps"] if "dispatch" in s["path"]])  # 计划里没有它们
        self.assertEqual(self.snapshot_of(*own), before)
        self.assertTrue(self.install_json("--check")["ok"])
        self.assertTrue(self.install_json("--uninstall")["ok"])
        self.assertEqual(self.snapshot_of(*own), before)
        self.assertFalse(self.command.exists() or self.command.is_symlink())
        self.assertFalse(self.skill.exists() or self.skill.is_symlink())
        self.assertEqual([b for b in self.all_backups() if "dispatch" in b.name], [])

    def test_user_dispatch_files_untouched(self) -> None:
        own_cmd = self.claude / "commands" / "dispatch.md"
        own_skill = self.codex / "skills" / "dispatch"
        self.write(own_cmd, "# 用户自己写的 dispatch 命令\n")
        self.write(own_skill / "SKILL.md", "---\nname: dispatch\n---\n用户自己写的技能\n")
        self.user_owned_case([own_cmd, own_skill])

    def test_user_dispatch_symlinks_untouched(self) -> None:
        tools = self.home / "my-tools"
        self.write(tools / "dispatch.md", "# 软链到别处的命令\n")
        self.write(tools / "dispatch-skill" / "SKILL.md", "---\nname: dispatch\n---\n软链到别处的技能\n")
        own_cmd = self.claude / "commands" / "dispatch.md"
        own_skill = self.codex / "skills" / "dispatch"
        own_cmd.parent.mkdir(parents=True)
        own_skill.parent.mkdir(parents=True)
        os.symlink(str(tools / "dispatch.md"), str(own_cmd))
        os.symlink(str(tools / "dispatch-skill"), str(own_skill))
        self.user_owned_case([own_cmd, own_skill, tools])

    def test_uninstall_cleans_new_layout(self) -> None:
        self.install_json("--host", "both", *self.ws_args())
        out = self.install_json("--uninstall")
        self.assertTrue(out["ok"])
        for gone in [self.pkg_dir, self.bin, self.bin.parent, self.state, self.command, self.skill,
                     self.claude_skill.parent, self.codex / "skills" / "herdr", self.claude_md, self.agents,
                     self.ws_settings, self.settings]:
            self.assertFalse(gone.exists() or gone.is_symlink(), f"{gone} 应该被撤掉")
        self.assertEqual(os.listdir(self.state_home), ["config.json"])  # 只留 config.json
        self.assertTrue((PKG / "bin" / "drover").is_file())  # clone 本身不动
        self.assertFalse((self.home / ".herdr").exists())

    # 假的 Codex 配置里两样都设好：沙箱、规则读取上限（不设的话这两项在 --check 里是提示）
    CODEX_CONFIG_OK = 'sandbox_mode = "danger-full-access"\nproject_doc_max_bytes = 131072\n'

    def test_copy_new_layout(self) -> None:
        self.write(self.codex / "config.toml", self.CODEX_CONFIG_OK)
        place_fake(self.fakebin / "codex", "#!/bin/sh\nexit 0\n")  # --install-deps 不去装 codex
        # --install-deps：codex 函数那一段写进 shell 配置（不写的话 --check 里它是提示项）
        out = self.install_json("--install-deps", "--host", "both", "--mode", "copy", *self.ws_args())
        self.assertTrue(out["ok"])
        self.assertFalse(self.pkg_dir.is_symlink())
        self.assertTrue(is_pkg(self.pkg_dir))
        self.assertFalse((self.pkg_dir / "bin" / "dispatch").exists())
        self.assertFalse((self.pkg_dir / "codex" / "skills" / "dispatch").exists())
        real = self.pkg_dir.resolve()
        self.assertEqual(self.bin.resolve(), real / "bin" / "drover")
        self.assertEqual(self.command.resolve(), real / "flow" / "dispatch.md")
        self.assertEqual(self.skill.resolve(), real / "codex" / "skills" / "drover")
        check = self.install_json("--check")
        self.assertEqual(set(check["verdicts"]), {"ok"}, json.dumps(check, ensure_ascii=False, indent=1))
        self.assertTrue(self.install_json("--uninstall")["ok"])
        self.assertFalse(self.pkg_dir.exists())
        self.assertEqual(os.listdir(self.state_home), ["config.json"])

    def test_check_all_ok_after_install(self) -> None:
        self.write(self.codex / "config.toml", self.CODEX_CONFIG_OK)
        place_fake(self.fakebin / "codex", "#!/bin/sh\nexit 0\n")  # 同 test_copy_new_layout
        self.install_json("--install-deps", "--host", "both", *self.ws_args())
        out = self.install_json("--check")
        self.assertTrue(out["ok"])
        self.assertEqual(set(out["verdicts"]), {"ok"}, json.dumps(out, ensure_ascii=False, indent=1))
        text = self.run_install("--check").stdout
        for line in ["[✓] 包目录  ~/.drover/pkg", "[✓] drover CLI 入口  ~/.drover/bin/drover",
                     "[✓] 本机配置  ~/.drover/config.json", "[✓] Claude Code 的 /drover 命令  ~/.claude/commands/drover.md",
                     "[✓] Codex 的 drover 技能  ~/.codex/skills/drover", "[✓] drover 链路  ~/.drover/bin/drover"]:
            self.assertIn(line, text)
        self.assertNotIn("[✗]", text)
        self.assertNotIn("[!]", text)
        self.assertIn("结果：安装完整。", text)
        self.assert_no_old_names(text, "--check 输出")


def is_pkg(p: Path) -> bool:
    return (p / "bin" / "drover").is_file() and (p / "flow" / "dispatch.md").is_file()


# ---------------------------------------------------------------- --help


# ---------------------------------------------------------------- 缺依赖：herdr 没装


FAKE_INSTALLER = '''#!/bin/sh
# 假的 herdr 安装器：照官方脚本的行为把 herdr 放进 ${HERDR_INSTALL_DIR:-$HOME/.local/bin}（软链到测试的假 herdr），不联网。
echo "fake-installer HERDR_INSTALL_DIR=${HERDR_INSTALL_DIR:-}" >> "{log}"
[ "{fail}" = 1 ] && { echo "download failed (fake)"; exit 3; }
dir="${HERDR_INSTALL_DIR:-$HOME/.local/bin}"
mkdir -p "$dir"
ln -sf "{herdr}" "$dir/herdr"
echo "installed herdr to $dir/herdr"
'''


class NoHerdrBase(InstallTestBase):
    """PATH 里没有 herdr 的环境：PATH = 只有假 claude / 假 curl 的目录 + 去掉所有含 herdr 的目录后的真实 PATH。"""

    def setUp(self) -> None:
        super().setUp()
        self.nobin = self.tmp / "nobin"
        self.nobin.mkdir()
        self.curl_log = self.tmp / "curl.log"
        self.installer_log = self.tmp / "installer.log"
        for name, body in (("claude", "#!/bin/sh\nexit 0\n"), ("codex", "#!/bin/sh\nexit 0\n"),
                           ("curl", f"#!/bin/sh\necho \"curl $*\" >> '{self.curl_log}'\nexit 97\n")):
            (self.nobin / name).write_text(body)
            (self.nobin / name).chmod(0o755)
        os.symlink(self.fakebin / "node", self.nobin / "node")  # 假 node 放最前面，不用机器上的
        dirs = [d for d in os.environ.get("PATH", "").split(os.pathsep)
                if d and not os.path.exists(os.path.join(d, "herdr"))]
        self.noherdr_env = dict(self.env, PATH=os.pathsep.join([str(self.nobin), *dirs]))
        self.assertIsNone(shutil.which("herdr", path=self.noherdr_env["PATH"]), "测试环境的 PATH 里不能有 herdr")
        self.local_herdr = self.home / ".local" / "bin" / "herdr"
        self.addCleanup(lambda: self.assertFalse(self.curl_log.exists(), "不能调用 curl（不联网）"))

    def env_with_installer(self, fail: bool = False, **extra: str) -> dict:
        script = self.tmp / "fake-herdr-installer.sh"
        script.write_text(FAKE_INSTALLER.replace("{log}", str(self.installer_log))
                          .replace("{herdr}", str(self.fakebin / "herdr")).replace("{fail}", "1" if fail else "0"))
        return dict(self.noherdr_env, **{INSTALLER_ENV: f"sh '{script}'"}, **extra)

    def official_env(self) -> dict:
        """不设替换命令：计划里显示的是官方命令。只在不会执行安装的场景（dry-run、非交互不带参数）用。"""
        env = dict(self.noherdr_env)
        env.pop(INSTALLER_ENV)
        return env


class MissingHerdrTests(NoHerdrBase):
    def test_dry_run_lists_official_command(self) -> None:
        before = self.snapshot()
        out = self.install_json("--dry-run", "--install-deps", "--host", "claude", *self.ws_args(),
                                env=self.official_env())
        herdr = self.step(out, "herdr")
        self.assertEqual([s["key"] for s in out["steps"]][:2], ["shell-path", "herdr"])  # 依赖放在计划的最前面
        self.assertTrue(herdr["changes"])
        self.assertIn(f"安装 herdr：直接执行（--install-deps） {HERDR_OFFICIAL}", herdr["action"])
        for key in ("claude-herdr-skill", "claude-integration"):  # 后面要用 herdr 的项先排上，等装完再跑
            self.assertTrue(self.step(out, key)["changes"], key)
            self.assertIn("装好 herdr 后", self.step(out, key)["action"])
        self.assertEqual(self.snapshot(), before)  # dry-run 什么都不写，也不装
        self.assertFalse(self.installer_log.exists())
        self.assertFalse(self.local_herdr.exists())

    def test_non_interactive_without_flag_does_not_install(self) -> None:
        out = self.install_json("--host", "claude", *self.ws_args(), rc=1, env=self.official_env())
        self.assertFalse(out["ok"])
        self.assertEqual(out["deps_mode"], "no")
        herdr = self.step(out, "herdr")
        self.assertFalse(herdr["changes"])
        self.assertEqual(herdr["level"], "fail")
        self.assertIn(HERDR_OFFICIAL, herdr["action"])
        self.assertIn("--install-deps", herdr["action"])
        self.assertEqual(self.step(out, "claude-herdr-skill")["level"], "fail")
        self.assertEqual(self.step(out, "claude-integration")["level"], "fail")
        self.assertTrue(self.pkg_dir.is_symlink())  # 不需要 herdr 的项照常装好
        self.assertFalse(self.local_herdr.exists())
        p = self.run_install("--host", "claude", *self.ws_args(), rc=1, env=self.official_env())
        self.assertIn(f"缺 herdr：官方安装命令 {HERDR_OFFICIAL}", p.stdout)  # 文字输出的提示里有命令

    def test_install_deps_runs_installer_then_continues(self) -> None:
        out = self.install_json("--install-deps", "--host", "both", *self.ws_args(), env=self.env_with_installer())
        self.assertTrue(out["ok"], json.dumps(out, ensure_ascii=False, indent=1))
        self.assertEqual(self.installer_log.read_text().count("fake-installer"), 1)
        self.assertTrue(self.local_herdr.is_symlink())
        self.assertEqual(out["herdr_installed"], str(self.local_herdr))  # PATH 没刷新也找到了
        self.assertIn("装好了", self.step(out, "herdr")["result"])
        calls = self.herdr_calls()
        for call in ("--skill", "integration status", "integration install claude", "integration install codex"):
            self.assertIn(call, calls)
        self.assertEqual(self.claude_skill.read_text(), FAKE_SKILL)
        self.assert_link(self.codex / "skills" / "herdr", self.claude / "skills" / "herdr")
        joined = "\n".join(out["next_steps"])
        # ~/.local/bin、~/.drover/bin 都不在 PATH 里：drover 加进了 ~/.zshrc，新终端里直接敲短的那条
        self.assertIn("1. 开主会话：开一个新终端（让 PATH 生效：drover 把 ~/.local/bin、~/.drover/bin 加进了 ~/.zshrc），"
                      f"运行 {START_SHORT}", joined)
        self.assertEqual((self.home / ".zshrc").read_text().count("# >>> drover PATH >>>"), 1)
        # 再跑一次：herdr 已经在官方安装目录里，不再装
        again = self.install_json("--host", "both", *self.ws_args(), env=self.env_with_installer())
        self.assertEqual(self.step(again, "herdr")["level"], "warn")  # 只提示 PATH
        self.assertEqual(self.installer_log.read_text().count("fake-installer"), 1)

    def test_herdr_install_dir_respected(self) -> None:
        custom = self.tmp / "custom-bin"
        env = self.env_with_installer(HERDR_INSTALL_DIR=str(custom))
        out = self.install_json("--install-deps", "--host", "claude", *self.ws_args(), env=env)
        self.assertTrue(out["ok"])
        self.assertEqual(out["herdr_installed"], str(custom / "herdr"))
        self.assertIn(f"HERDR_INSTALL_DIR={custom}", self.installer_log.read_text())
        self.assertIn("integration install claude", self.herdr_calls())

    def test_installer_failure_reported(self) -> None:
        out = self.install_json("--install-deps", "--host", "claude", *self.ws_args(), rc=1,
                                env=self.env_with_installer(fail=True))
        self.assertIn("退出码 3", self.step(out, "herdr")["result"])
        self.assertIn("download failed", self.step(out, "herdr")["result"])
        self.assertTrue(self.step(out, "claude-herdr-skill")["result"].startswith("失败"))
        self.assertTrue(self.pkg_dir.is_symlink())
        # 怎么办直接写在这一项的提示里（步骤下面、汇总、--json 的 notes 都有）：常见原因、重跑、brew
        note = self.step(out, "herdr")["note"]
        for words in ("网络慢", "120 秒", "重跑一次", "只补没装上的", "brew install herdr"):
            self.assertIn(words, note)
        self.assertTrue(any(n.startswith("herdr 命令：") and "brew install herdr" in n for n in out["notes"]), out["notes"])
        text = self.run_install("--install-deps", "--host", "claude", *self.ws_args(), rc=1,
                                env=self.env_with_installer(fail=True)).stdout
        self.assertIn("  提示：herdr 命令：", text)
        self.assertIn("brew install herdr", text.split("汇总：")[1])

    def test_herdr_off_path_is_used_and_reported(self) -> None:
        self.local_herdr.parent.mkdir(parents=True)
        os.symlink(str(self.fakebin / "herdr"), str(self.local_herdr))
        out = self.install_json("--host", "claude", *self.ws_args(), env=self.noherdr_env)
        self.assertTrue(out["ok"])
        herdr = self.step(out, "herdr")
        self.assertEqual(herdr["level"], "warn")
        self.assertIn("不在 PATH 里", herdr["state"])
        self.assertIn("--skill", self.herdr_calls())  # 后面的项用官方安装目录里的 herdr
        check = self.install_json("--check", rc=1, env=self.noherdr_env)  # drover CLI 按名字调 herdr：不在 PATH 算缺
        row = [d for d in check["deps"] if d["name"] == "herdr"][0]
        self.assertIsNone(row["path"])
        self.assertIn("export PATH=", row["hint"])

    def test_check_gives_install_hint(self) -> None:
        out = self.install_json("--check", "--host", "claude", rc=1, env=self.official_env())
        row = [d for d in out["deps"] if d["name"] == "herdr"][0]
        self.assertIn(HERDR_OFFICIAL, row["hint"])
        text = self.run_install("--check", "--host", "claude", rc=1, env=self.official_env()).stdout
        self.assertIn(f"装法：{HERDR_OFFICIAL}", text)

    def run_pty(self, args: list, answer: str, env: dict) -> tuple:
        """在伪终端里跑 install.py（stdin / stdout 都是终端，走"问一句"），看到 [Y/n] 就回答。"""
        rc, text, answered = self.pty_run([sys.executable, str(INSTALL), *args], env, [(b"[Y/n]", answer)])
        self.assertTrue(answered, f"没看到提问：{text[-500:]}")
        return rc, text

    def test_interactive_asks_first(self) -> None:
        env = self.env_with_installer()
        rc, text = self.run_pty(["--host", "claude", *self.ws_args()], "n", env)
        self.assertEqual(rc, 1)
        self.assertIn("这次要往 ~/.drover 以外装这几样", text)
        self.assertIn("  - herdr：sh '", text)  # 列出要跑的命令（这里是换掉的假安装器）
        self.assertIn("现在装吗？[Y/n]", text)
        self.assertIn("你选了不装", text)
        self.assertIn(f"再重跑 {RERUN}，或者直接运行 {RERUN} --install-deps（copy 方式装的都再加 --mode copy）", text)
        self.assertNotIn("120 秒", text)  # 是你不让装，不是下载失败：不给"网络慢"那段话
        self.assertFalse(self.installer_log.exists())
        rc, text = self.run_pty(["--host", "claude", *self.ws_args()], "", env)  # 直接回车 = 同意
        self.assertEqual(rc, 0, text[-800:])
        self.assertEqual(self.installer_log.read_text().count("fake-installer"), 1)
        self.assertIn("integration install claude", self.herdr_calls())
        self.assertIn("开主会话：开一个新终端（让 PATH 生效", text)
        self.assertIn(f"运行 {START_SHORT}", text)


# ---------------------------------------------------------------- 机器上已经有桌面版 Herdr


# 认出桌面版时三处（计划里"herdr 命令"的现状、"下一步"、--check 依赖栏 herdr 那一行）都要有的两句。
DESKTOP_WORDS = ("命令行版 herdr（官网叫 Herdr TUI）", f"在终端里运行 {START_CMD}，不是打开桌面应用")


class DesktopHerdrTests(NoHerdrBase):
    """机器上有桌面版 Herdr（Herdr app，或者只有 herdr-core）：它和 drover 用的命令行版是两个互不相通的程序，没有 herdr
    命令。install 照旧另装命令行版，只是把这件事说清楚；不停下来问。"""

    def put_linux_app(self) -> Path:
        """桌面版官方安装脚本在 Linux 上落下的：~/.local/share/herdr-app/ 和软链 ~/.local/bin/herdr-app。"""
        home = self.home / ".local" / "share" / "herdr-app"
        self.write(home / "herdr-app", "")
        (self.home / ".local" / "bin").mkdir(parents=True, exist_ok=True)
        os.symlink(home / "herdr-app", self.home / ".local" / "bin" / "herdr-app")
        return home

    def plan_state(self, env: dict) -> str:
        """dry-run 的计划里"herdr 命令"那一项的现状（带 --install-deps：没装 herdr 又不让装时 dry-run 退出码是 1）"""
        out = self.install_json("--dry-run", "--install-deps", "--host", "claude", *self.ws_args(), env=env)
        return self.step(out, "herdr")["state"]

    def assert_desktop(self, text: str, path: str) -> None:
        for words in (*DESKTOP_WORDS, path):
            self.assertIn(words, text)

    def test_plan_next_steps_and_check_say_which_herdr(self) -> None:
        """只有桌面版、没有 herdr 命令：dry-run 的计划、--check、装完的"下一步"都写明 drover 用的是命令行版、要另装一份、
        开主会话是在终端里运行启动命令；说明写在"现状"里，不进提示。装上以后重跑和 --check 照样说明，不再说"另装"。"""
        self.put_linux_app()
        plan = self.install_json("--dry-run", "--install-deps", "--host", "claude", *self.ws_args(), env=self.official_env())
        herdr = self.step(plan, "herdr")
        self.assert_desktop(herdr["state"], "~/.local/share/herdr-app")
        self.assertIn("另装一份命令行版，和桌面版互不影响", herdr["state"])
        self.assertIn(f"安装 herdr：直接执行（--install-deps） {HERDR_OFFICIAL}", herdr["action"])  # 照旧装，不停下来问
        self.assertFalse([n for n in plan["notes"] if "桌面" in n], plan["notes"])
        check = self.install_json("--check", "--host", "claude", rc=1, env=self.official_env())
        row = [d for d in check["deps"] if d["name"] == "herdr"][0]
        self.assert_desktop(row["note"], "~/.local/share/herdr-app")
        self.assertIn("另装一份命令行版，和桌面版互不影响", row["note"])  # 从 git clone 装：照旧另装
        self.assertIn(HERDR_OFFICIAL, row["hint"])
        text = self.run_install("--check", "--host", "claude", rc=1, env=self.official_env()).stdout
        self.assertIn("      提示：这台机器上有桌面版 Herdr（~/.local/share/herdr-app）", text)
        out = self.install_json("--install-deps", "--host", "claude", *self.ws_args(), env=self.env_with_installer())
        self.assertTrue(out["ok"], dump_steps(out))
        self.assert_desktop("\n".join(out["next_steps"]), "~/.local/share/herdr-app")
        self.assertTrue(self.local_herdr.is_symlink())
        # 命令行版装上了（这里用 PATH 上有 herdr 的环境）：重跑的计划和 --check 还是说明，但不再说"另装"
        again = self.install_json("--host", "claude", *self.ws_args())
        state = self.step(again, "herdr")["state"]
        self.assertTrue(state.startswith("已装。"), state)
        self.assert_desktop(state, "~/.local/share/herdr-app")
        self.assertNotIn("另装", state)
        self.assertEqual(self.step(again, "herdr")["note"], "")
        self.assertFalse([n for n in again["notes"] if "桌面" in n], again["notes"])
        row = [d for d in self.install_json("--check")["deps"] if d["name"] == "herdr"][0]
        self.assertTrue(row["path"])
        self.assert_desktop(row["note"], "~/.local/share/herdr-app")
        self.assertNotIn("另装", row["note"])

    def test_mac_app_and_core_only(self) -> None:
        """macOS 的 Herdr.app（~/Applications，或系统的应用程序目录）、只装了 herdr-core 都认得出，写出认到的是哪个"""
        cases = {"~/Applications/Herdr.app": self.home / "Applications" / "Herdr.app",
                 str(self.app_dir / "Herdr.app"): self.app_dir / "Herdr.app",
                 "~/.local/bin/herdr-app": self.home / ".local" / "bin" / "herdr-app"}
        for shown, path in cases.items():
            with self.subTest(shown):
                path.mkdir(parents=True)
                state = self.plan_state(self.official_env())
                self.assert_desktop(state, f"桌面版 Herdr（{shown}）")
                shutil.rmtree(path)
        self.write(self.home / ".local" / "bin" / "herdr-core", "")
        state = self.plan_state(self.official_env())
        self.assert_desktop(state, "herdr-core（桌面版 Herdr 的内核，~/.local/bin/herdr-core）")

    def test_no_desktop_output_unchanged(self) -> None:
        """没有桌面版：计划里 herdr 那一项、--check 的 herdr 那一行、"下一步"第 1 条和以前一字不差，哪里都不提桌面版。
        （hc 不算：别的软件也有叫 hc 的命令）"""
        self.write(self.home / ".local" / "bin" / "hc", "")
        self.assertEqual(self.plan_state(self.official_env()), "没装（PATH 和官方安装目录里都没有）")
        out = self.install_json("--host", "claude", *self.ws_args())
        self.assertEqual(self.step(out, "herdr")["state"], "已装")
        self.assertEqual(out["next_steps"][1], f"  1. 开主会话：在终端里运行 {START_SHORT}")
        text = self.run_install("--check").stdout
        self.assertNotIn("桌面", "\n".join(out["next_steps"]) + text)
        self.assertNotIn("      提示：", text.split("安装状态：")[0])
        self.assertIsNone([d for d in self.install_json("--check")["deps"] if d["name"] == "herdr"][0]["note"])

    def test_next_steps_say_what_start_does_and_what_is_left_to_you(self) -> None:
        """"下一步"对所有人都写：启动命令替你做什么（开 Herdr、在主工作台起主会话、批信任框、接进去），和省不掉、要你自己
        做的几步（第一次登录、MCP 之类的弹窗、怎么离开、下次怎么回来）。以前手动做的那几步（过 herdr 的欢迎框和设置框、
        cd、自己启动 claude、自己选信任框）不再写"""
        # 只装了一个宿主：只说它的登录，不提另一个
        claude = "\n".join(self.install_json("--host", "claude", *self.ws_args())["next_steps"])
        self.assertIn("在主工作台 ~/ws 起好 claude 主会话、", claude)
        self.assertIn("claude 第一次启动按浏览器提示登录", claude)
        self.assertNotIn("codex", claude.lower())
        self.assertNotIn("问你", claude)  # 只装了一个：启动命令不问
        # 两个都装了（安装记录里以前装过的也算）：启动命令先问起哪个、选了才起，不替你选；写出不想被问时怎么带 --kind
        steps = self.install_json("--host", "codex")["next_steps"]
        joined = "\n".join(steps)
        for words in ("问你这次主会话起 Claude Code 还是 Codex", "照提示选，选了才起",
                      f"不想被问就敲 {START_SHORT} --kind claude 或 {START_SHORT} --kind codex",
                      "在主工作台 ~/ws 起好你选的那个", "选 Codex 时它替你带上 -s danger-full-access",
                      "是否信任这个文件夹", "已经开着就直接接进去，不问",
                      "claude 第一次启动按浏览器提示登录", "先 codex login", "MCP 之类的其他弹窗", "自己点掉",
                      "ctrl+b 再按 q", f"下次回来还是敲 {START_SHORT}"):
            self.assertIn(words, joined)
        for words in ("欢迎框", "设置框", "cd ", "按 ↓", "运行 herdr", "输入 herdr"):
            self.assertNotIn(words, joined)
        does = next(line for line in steps if "它会把 Herdr 开起来" in line)  # 起哪个不替你定：没有"默认"，也不写死 claude
        for words in ("默认", "起好 claude 主会话", "要用 Codex 就敲"):
            self.assertNotIn(words, does)

    def test_next_steps_single_codex_host_is_started_without_asking(self) -> None:
        """只装了 Codex：启动命令不问，直接起 codex 主会话，写明它替你带上沙箱参数"""
        steps = "\n".join(self.install_json("--host", "codex", *self.ws_args())["next_steps"])
        self.assertIn("在主工作台 ~/ws 起好 codex 主会话（它替你带上 -s danger-full-access）、", steps)
        self.assertNotIn("问你", steps)
        self.assertNotIn("--kind", steps)


# ---------------------------------------------------------------- 缺依赖：claude / codex 没装


class MissingAgentCliTests(InstallTestBase):
    def path_without(self, *names: str) -> str:
        dirs = [d for d in os.environ.get("PATH", "").split(os.pathsep)
                if d and not any(os.path.exists(os.path.join(d, n)) for n in names)]
        return os.pathsep.join([str(self.fakebin), *dirs])

    def test_host_cli_missing_only_warns(self) -> None:
        env = dict(self.env, PATH=self.path_without("codex", "herdr"))  # fakebin 里有假 herdr、假 claude，没有 codex
        self.assertIsNone(shutil.which("codex", path=env["PATH"]))
        out = self.install_json("--host", "codex", *self.ws_args(), env=env)
        self.assertTrue(out["ok"])  # 入口照样装，只提示
        step = self.step(out, "codex-cli")
        self.assertEqual(step["level"], "warn")
        self.assertFalse(step["changes"])
        self.assertIn(CODEX_OFFICIAL, step["note"])
        self.assert_link(self.skill, self.pkg_dir / "codex" / "skills" / "drover")
        self.assertEqual(self.step(out, "herdr")["level"], "ok")

    def test_check_names_missing_selected_host(self) -> None:
        """--check：选定的宿主没装时，claude / codex 那一行的装法写出它的官方命令；装在 ~/.local/bin、只是不在 PATH 里时说 PATH"""
        env = dict(self.env, PATH=self.path_without("codex", "herdr"))
        self.install_json("--host", "codex", *self.ws_args(), env=env)

        def hint() -> str:
            rows = self.install_json("--check", rc=None, env=env)["deps"]
            return [d for d in rows if d["name"].startswith("claude / codex")][0]["hint"]
        self.assertIn(f"选定的宿主 codex 没装：{CODEX_OFFICIAL}", hint())
        local = self.home / ".local" / "bin"
        local.mkdir(parents=True)
        (local / "codex").write_text("#!/bin/sh\nexit 0\n")
        (local / "codex").chmod(0o755)
        self.assertIn("codex 装在 ~/.local/bin，这个目录不在 PATH 里", hint())

    def test_no_agents_detected_lists_official_commands(self) -> None:
        env = dict(self.env, PATH=str(self.tmp / "empty-bin"))
        p = self.run_install("--dry-run", rc=2, env=env)
        self.assertIn(CLAUDE_OFFICIAL, p.stderr)
        self.assertIn(CODEX_OFFICIAL, p.stderr)
        self.assertIn("--host claude|codex|both", p.stderr)  # 选了哪个，install 就把它一起装上
        self.assertFalse(self.state_home.exists())


# ---------------------------------------------------------------- 外部依赖一次装齐：herdr、选定宿主的命令行、Node（nvm）


# 假的 claude / codex / Node 安装器：照官方脚本的行为把可执行文件放进家目录（claude、codex 到 ~/.local/bin，codex 认
# CODEX_INSTALL_DIR；Node 到 $NVM_DIR/versions/node/v22.11.0/bin），不联网。调用和收到的环境变量记进 {log}。
FAKE_DEP_INSTALLER = '''#!/bin/sh
echo "fake-{name} CODEX_NON_INTERACTIVE=${CODEX_NON_INTERACTIVE:-} NVM_DIR=${NVM_DIR:-} XDG_CONFIG_HOME=${XDG_CONFIG_HOME:-unset} PATH=$PATH" >> "{log}"
[ "{fail}" = 1 ] && { echo "download failed (fake {name})"; exit 4; }
case "{name}" in
  node) dir="$NVM_DIR/versions/node/v22.11.0/bin"; mkdir -p "$dir"; printf '#!/bin/sh\\necho v22.11.0\\n' > "$dir/node"; chmod +x "$dir/node" ;;
  codex) dir="${CODEX_INSTALL_DIR:-$HOME/.local/bin}"; mkdir -p "$dir"; printf '#!/bin/sh\\nexit 0\\n' > "$dir/codex"; chmod +x "$dir/codex"
    # 照 codex install.sh 的 add_to_path（第 602–607 行）：进程 PATH 里没有安装目录，就往 profile 加它自己那段
    case ":$PATH:" in *":$dir:"*) ;; *) echo "# >>> Codex installer >>>" >> "$HOME/.zprofile" ;; esac ;;
  *) dir="$HOME/.local/bin"; mkdir -p "$dir"; printf '#!/bin/sh\\nexit 0\\n' > "$dir/{name}"; chmod +x "$dir/{name}" ;;
esac
echo "installed {name} (fake)"
'''
NVM_OFFICIAL = "curl -o- https://raw.githubusercontent.com/nvm-sh/nvm/v0.40.8/install.sh | PROFILE=/dev/null bash"


class ExternalDepsTests(InstallTestBase):
    """全新机器：PATH 里没有 herdr、claude、codex、node（只有一个只记日志的假 curl），安装命令都换成假的安装器。"""

    def setUp(self) -> None:
        super().setUp()
        nobin = self.tmp / "nobin"
        nobin.mkdir()
        self.curl_log = self.tmp / "curl.log"
        (nobin / "curl").write_text(f"#!/bin/sh\necho \"curl $*\" >> '{self.curl_log}'\nexit 97\n")
        (nobin / "curl").chmod(0o755)
        dirs = [d for d in os.environ.get("PATH", "").split(os.pathsep)
                if d and not any(os.path.exists(os.path.join(d, n)) for n in ("herdr", "claude", "codex", "node"))]
        self.bare_env = dict(self.env, PATH=os.pathsep.join([str(nobin), *dirs]), SHELL="/bin/zsh")
        for tool in ("herdr", "claude", "codex", "node"):
            self.assertIsNone(shutil.which(tool, path=self.bare_env["PATH"]), tool)
        self.dep_log = self.tmp / "deps-installer.log"
        self.local_bin = self.home / ".local" / "bin"
        self.nvm_node = self.home / ".nvm" / "versions" / "node" / "v22.11.0" / "bin" / "node"
        self.zshrc = self.home / ".zshrc"
        self.addCleanup(lambda: self.assertFalse(self.curl_log.exists(), "不能调用 curl（不联网）"))

    def env_with(self, fail: tuple = (), **extra: str) -> dict:
        """四样的安装命令都换成假安装器；fail 里列的那几样装失败。"""
        env = dict(self.bare_env, **extra)
        herdr = self.tmp / "fake-herdr-installer.sh"
        herdr.write_text(FAKE_INSTALLER.replace("{log}", str(self.dep_log)).replace("{herdr}", str(self.fakebin / "herdr"))
                         .replace("{fail}", "1" if "herdr" in fail else "0"))
        env[INSTALLER_ENV] = f"sh '{herdr}'"
        for name, var in DEP_INSTALLER_ENVS.items():
            script = self.tmp / f"fake-{name}-installer.sh"
            script.write_text(FAKE_DEP_INSTALLER.replace("{name}", name).replace("{log}", str(self.dep_log))
                              .replace("{fail}", "1" if name in fail else "0"))
            env[var] = f"sh '{script}'"
        return env

    def official_env(self) -> dict:
        """不换安装命令：计划里显示的是官方命令。只在不会执行安装的场景（dry-run、非交互不带 --install-deps）用。"""
        return {k: v for k, v in self.bare_env.items() if k not in (INSTALLER_ENV, *DEP_INSTALLER_ENVS.values())}

    def installed(self) -> list:
        """按顺序：哪几个假安装器跑过（herdr 的假安装器记的是 fake-installer）。"""
        lines = self.dep_log.read_text().splitlines() if self.dep_log.exists() else []
        return [line.split()[0].replace("fake-installer", "herdr").replace("fake-", "") for line in lines]

    def test_dry_run_lists_command_location_profile_sudo(self) -> None:
        """dry-run：每样外部依赖写清要跑的官方命令、装到哪、改不改 shell 配置、不用 sudo；什么都不装、不写"""
        before = self.snapshot()
        out = self.install_json("--dry-run", "--install-deps", "--host", "both", "--oncall", *self.ws_args(),
                                env=self.official_env())
        self.assertTrue(out["ok"], json.dumps(out, ensure_ascii=False, indent=1))
        self.assertEqual([s["key"] for s in out["steps"]][:4], ["shell-path", "herdr", "claude-cli", "codex-cli"])
        expect = {"herdr": (HERDR_OFFICIAL, "装到 ~/.local/bin/herdr", "脚本不改 shell 配置"),
                  "claude-cli": (CLAUDE_OFFICIAL, "装到 ~/.local/bin/claude", "脚本不改 shell 配置"),
                  # drover 先把 ~/.local/bin 加进 PATH，Codex 的脚本看到已在 PATH 里就不改 profile
                  "codex-cli": (CODEX_OFFICIAL, "装到 ~/.local/bin/codex", "drover 先把 ~/.local/bin 加进 PATH"),
                  "oncall-node": (NVM_OFFICIAL, "装到 ~/.nvm", "不改 shell 配置（PROFILE=/dev/null")}
        for key, parts in expect.items():
            step = self.step(out, key)
            self.assertTrue(step["changes"], key)
            self.assertIn("直接执行（--install-deps）", step["action"])
            for part in (*parts, "不用 sudo"):
                self.assertIn(part, step["action"], key)
        path_step = self.step(out, "shell-path")  # 改哪个文件、加哪几行都写清；drover 自己的入口目录也在同一段里
        self.assertEqual((path_step["path"], path_step["changes"]), ("~/.zshrc", True))
        for part in ("往 ~/.zshrc 末尾加一段带 drover 标记的 PATH", "# >>> drover PATH >>>", "# <<< drover PATH <<<",
                     'case ":$PATH:" in *":$HOME/.local/bin:"*) ;; *) export PATH="$HOME/.local/bin:$PATH" ;; esac',
                     f'case ":$PATH:" in *":$HOME/.drover/bin:"*) ;; *) {DROVER_BIN_EXPORT} ;; esac',
                     "--uninstall 会删掉这一段"):
            self.assertIn(part, path_step["action"])
        self.assertIn("nvm install 22", self.step(out, "oncall-node")["action"])
        keys = [s["key"] for s in out["steps"]]
        self.assertLess(keys.index("oncall-node"), keys.index("oncall-plugin"))  # Node 先装，插件等它
        self.assertIn("装好 herdr 后", self.step(out, "oncall-plugin")["action"])
        self.assertEqual(self.snapshot(), before)
        self.assertFalse(self.dep_log.exists())

    def test_non_interactive_without_flag_only_gives_commands(self) -> None:
        """非交互、不带 --install-deps（agent 的 shell、drover update）：一样都不装，只给命令；herdr 和 Node 照旧算失败
        （退出码 1，和以前一样），宿主命令行只提示"""
        out = self.install_json("--host", "both", "--oncall", *self.ws_args(), rc=1, env=self.official_env())
        self.assertEqual(out["deps_mode"], "no")
        for key, cmd, level in (("herdr", HERDR_OFFICIAL, "fail"), ("claude-cli", CLAUDE_OFFICIAL, "warn"),
                                ("codex-cli", CODEX_OFFICIAL, "warn"), ("oncall-node", NVM_OFFICIAL, "fail")):
            step = self.step(out, key)
            self.assertEqual((step["changes"], step["level"]), (False, level), key)
            self.assertIn(cmd, step["action"], key)
            self.assertIn("--install-deps", step["action"], key)
        path_step = self.step(out, "shell-path")  # PATH 也只提示（照提示自己装的 herdr 会进 ~/.local/bin），不写 shell 配置
        self.assertEqual((path_step["changes"], path_step["level"]), (False, "warn"))
        self.assertIn(f"运行 {RERUN} --install-deps{COPY_NOTE}会往 ~/.zshrc 末尾加", path_step["action"])
        self.assertIn('export PATH="$HOME/.local/bin:$PATH"', path_step["note"])
        self.assertFalse(self.zshrc.exists())
        self.assertEqual(out["deps_installed"], {})
        self.assertFalse(self.local_bin.exists())
        self.assertFalse((self.home / ".nvm").exists())
        self.assertTrue(self.pkg_dir.is_symlink())  # drover 自己的各项照装

    def test_install_deps_installs_all_then_skips(self) -> None:
        """--install-deps（非交互）：按顺序装 herdr → claude → codex → Node，插件等 Node 装好再装；装过的记进安装记录。
        重跑：装过的都跳过（不在 PATH 里只提示）"""
        env = self.env_with(XDG_CONFIG_HOME=str(self.tmp / "xdg"))
        out = self.install_json("--install-deps", "--host", "both", "--oncall", *self.ws_args(), env=env)
        self.assertTrue(out["ok"], json.dumps(out, ensure_ascii=False, indent=1))
        self.assertEqual(self.installed(), ["herdr", "claude", "codex", "node"])
        log = self.dep_log.read_text()
        self.assertIn("fake-codex CODEX_NON_INTERACTIVE=1", log)  # 不在终端里问要不要马上启动 Codex
        self.assertIn(f"fake-node CODEX_NON_INTERACTIVE= NVM_DIR={self.home / '.nvm'} XDG_CONFIG_HOME=unset", log)
        self.assertIn("Node 22.11.0", self.step(out, "oncall-node")["result"])
        self.assertTrue(self.step(out, "oncall-plugin")["result"].startswith("完成"))
        self.assertEqual(self.plugin_calls(), [ONCALL_INSTALL])
        self.assertIn("登录要你自己来", self.step(out, "codex-cli")["result"])
        want = {"herdr": str(self.local_bin / "herdr"), "claude": str(self.local_bin / "claude"),
                "codex": str(self.local_bin / "codex"), "nvm": str(self.nvm_node)}
        self.assertEqual(out["deps_installed"], want)
        self.assertEqual(self.load(self.state)["deps_installed"], want)
        self.assertEqual(self.load(self.state)["path_block"], str(self.zshrc))
        self.assertEqual(self.zshrc.read_text().count("# >>> drover PATH >>>"), 1)
        joined = "\n".join(out["next_steps"])
        self.assertIn("1. 开主会话：开一个新终端（让 PATH 生效：drover 把 ~/.local/bin、~/.drover/bin 加进了 ~/.zshrc），"
                      f"运行 {START_SHORT}", joined)
        self.assertNotIn("export PATH=", joined)  # 不用新手自己改 shell 配置
        self.assertIn("先 codex login", joined)
        self.assertIn("ctrl+b 再按 q", joined)
        again = self.install_json("--install-deps", "--host", "both", "--oncall", env=env)
        self.assertTrue(again["ok"])
        self.assertEqual(len(self.installed()), 4)  # 一样都没重装
        for key in ("herdr", "claude-cli", "codex-cli"):
            self.assertEqual((self.step(again, key)["changes"], self.step(again, key)["level"]), (False, "warn"), key)
            self.assertIn("不在 PATH 里", self.step(again, key)["state"])
        self.assertIn("drover 加过这一段", self.step(again, "shell-path")["state"])  # 这个终端的 PATH 还是旧的：不重复写
        self.assertEqual(self.zshrc.read_text().count("# >>> drover PATH >>>"), 1)
        self.assertEqual(self.step(again, "oncall-node")["level"], "ok")
        self.assertEqual(self.load(self.state)["deps_installed"], want)

    def run_pty(self, answer: str) -> tuple:
        env = self.env_with()
        rc, text, answered = self.pty_run([sys.executable, str(INSTALL), "--host", "both", *self.ws_args()], env,
                                          [(b"[Y/n]", answer)])
        self.assertTrue(answered, f"没看到提问：{text[-500:]}")
        self.assertEqual(text.count("[Y/n]"), 1, text[-2000:])  # 一句问完
        # 有要装的：问的是"装"，PATH 那一段和要装的几样列在一起（只有 PATH 一项时的另一种问法见 PATH_ONLY_ASK）
        for line in ("这次要往 ~/.drover 以外装这几样（官方安装脚本，都装在你的家目录）：", "现在装吗？[Y/n]",
                     "  - PATH：往 ~/.zshrc 末尾加一段带 drover 标记的 PATH", "  - herdr：sh '", "  - Claude Code：sh '",
                     "  - Codex CLI：sh '"):
            self.assertIn(line, text)
        for words in PATH_ONLY_ASK:
            self.assertNotIn(words, text)
        self.assertLess(text.index("  - PATH："), text.index("  - herdr："))  # 列的顺序跟着计划走
        return rc, text

    def test_interactive_one_question_no(self) -> None:
        """交互终端里答 n：一样都不装，只给命令；herdr 算失败（退出码 1），宿主命令行只提示；PATH 不写、也不先备份"""
        self.zshrc.write_text("# 原来的\n")
        rc, text = self.run_pty("n")
        self.assertEqual(rc, 1, text[-1500:])
        self.assertEqual(self.installed(), [])
        self.assertIn("你选了不装", text)
        self.assertIn("你选了不加", text)
        self.assertIn("警告：没做成", text)  # claude / codex、PATH：只记警告
        self.assertFalse(self.local_bin.exists())
        self.assertEqual(self.zshrc.read_text(), "# 原来的\n")
        self.assertEqual(self.backups(self.home, ".zshrc"), [])

    def test_interactive_one_question_yes(self) -> None:
        """交互终端里直接回车：PATH 和三样一起做，只问这一次"""
        rc, text = self.run_pty("")
        self.assertEqual(rc, 0, text[-1500:])
        self.assertEqual(self.installed(), ["herdr", "claude", "codex"])
        self.assertIn("# >>> drover PATH >>>", self.zshrc.read_text())
        self.assertIn("开一个新终端（让 PATH 生效", text)
        self.assertIn(f"运行 {START_SHORT}", text)

    def test_only_selected_host_cli(self) -> None:
        """--host claude：claude、codex 都没装，只装 claude"""
        out = self.install_json("--install-deps", "--host", "claude", *self.ws_args(), env=self.env_with())
        self.assertTrue(out["ok"])
        self.assertEqual(self.installed(), ["herdr", "claude"])
        self.assertNotIn("codex-cli", [s["key"] for s in out["steps"]])
        self.assertFalse((self.local_bin / "codex").exists())

    def test_node_only_with_oncall_and_no_node(self) -> None:
        """Node 只在接飞书、本机一个 node 都没有时装：不接飞书不装；本机有旧 node 不装（只提示升级，退出码 1）"""
        env = self.env_with()
        out = self.install_json("--install-deps", "--host", "claude", *self.ws_args(), env=env)
        self.assertNotIn("node", self.installed())
        self.assertIn("不检查", self.step(out, "oncall-node")["state"])
        old = self.tmp / "old-node"
        old.mkdir()
        (old / "node").write_text("#!/bin/sh\necho v16.20.0\n")
        (old / "node").chmod(0o755)
        env_old = dict(env, PATH=os.pathsep.join([str(old), env["PATH"]]))
        out = self.install_json("--install-deps", "--host", "claude", "--oncall", rc=1, env=env_old)
        step = self.step(out, "oncall-node")
        self.assertEqual((step["changes"], step["level"]), (False, "fail"))
        self.assertIn("Node 16.20.0 太旧", step["state"])
        self.assertNotIn("node", self.installed())
        out = self.install_json("--install-deps", "--host", "claude", "--oncall", env=env)  # 一个 node 都没有：装
        self.assertTrue(out["ok"], json.dumps(out, ensure_ascii=False, indent=1))
        self.assertEqual(self.installed().count("node"), 1)

    def test_failures(self) -> None:
        """herdr 装失败：这一项失败、退出码 1，其余照装（claude 照样装上）；宿主命令行装失败只记警告，退出码 0"""
        out = self.install_json("--install-deps", "--host", "claude", *self.ws_args(), rc=1, env=self.env_with(fail=("herdr",)))
        self.assertTrue(self.step(out, "herdr")["result"].startswith("失败"))
        self.assertIn("download failed", self.step(out, "herdr")["result"])
        self.assertTrue(self.step(out, "claude-cli")["result"].startswith("完成"))
        self.assertTrue(self.step(out, "routing")["result"].startswith("完成"))
        self.dep_log.unlink()
        shutil.rmtree(self.local_bin)
        out = self.install_json("--install-deps", "--host", "claude", rc=0, env=self.env_with(fail=("claude",)))
        step = self.step(out, "claude-cli")
        self.assertTrue(step["result"].startswith("警告"), step)
        self.assertIn("download failed (fake claude)", step["note"])
        self.assertIn("不用重跑 install", step["note"])
        self.assertTrue(self.step(out, "herdr")["result"].startswith("完成"))
        self.assertNotIn("claude", out["deps_installed"])

    def test_uninstall_keeps_deps_and_lists_how_to_remove(self) -> None:
        """--uninstall 不删 drover 装过的 herdr、claude、codex、nvm，只列出来和手动删法"""
        self.install_json("--install-deps", "--host", "both", "--oncall", *self.ws_args(), env=self.env_with())
        text = self.run_install("--uninstall", "--dry-run", env=self.bare_env).stdout
        self.assertIn("drover 替你装过、没删的工具", text)
        self.assertIn("herdr（~/.local/bin/herdr）：先 herdr server stop", text)
        out = self.install_json("--uninstall", env=self.bare_env)
        self.assertTrue(out["ok"])
        kept = {d["name"]: d["remove"] for d in out["kept_deps"]}
        self.assertEqual(sorted(kept), ["claude", "codex", "herdr", "nvm"])
        self.assertIn("rm -rf ~/.local/share/claude", kept["claude"])
        self.assertIn("# >>> Codex installer >>>", kept["codex"])
        self.assertIn("rm -rf ~/.nvm", kept["nvm"])
        for path in (self.local_bin / "herdr", self.local_bin / "claude", self.local_bin / "codex", self.nvm_node):
            self.assertTrue(os.path.lexists(path), path)
        self.assertFalse(self.zshrc.exists())  # ~/.zshrc 是 install 新建的：删掉 drover 那一段后是空的，一并删掉
        self.assertFalse(self.state.exists())

    # ---- PATH：装依赖的目录加进 shell 配置

    def test_path_block_once_with_backup_and_uninstall_restores(self) -> None:
        """~/.local/bin 不在 PATH：写一次带标记的块（写前备份原文件）；重跑不重复、不再备份；--uninstall 只删这一段，
        原来的内容一个字节不差，之后追加的内容也留着"""
        original = "# 我的 zshrc\nalias ll='ls -l'\n"
        self.zshrc.write_text(original)
        env = self.env_with()
        self.install_json("--install-deps", "--host", "claude", *self.ws_args(), env=env)
        text = self.zshrc.read_text()
        self.assertTrue(text.startswith(original + "\n# >>> drover PATH >>>\n"), text)
        self.assertEqual(text.count("# >>> drover PATH >>>"), 1)
        backups = self.backups(self.home, ".zshrc")
        self.assertEqual([b.read_text() for b in backups], [original])
        again = self.install_json("--install-deps", "--host", "claude", env=env)
        self.assertFalse(self.step(again, "shell-path")["changes"])
        self.assertEqual(self.zshrc.read_text(), text)
        self.assertEqual(len(self.backups(self.home, ".zshrc")), 1)
        self.zshrc.write_text(text + "export EDITOR=vim\n")  # 装完以后用户自己又加了一行
        self.install_json("--uninstall", env=self.bare_env)
        self.assertEqual(self.zshrc.read_text(), original + "export EDITOR=vim\n")

    def test_path_already_on_path_not_written(self) -> None:
        """~/.local/bin、~/.drover/bin 都已在 PATH 里：不写 shell 配置，"下一步"直接敲短的那条启动命令"""
        env = self.env_with()
        env["PATH"] = os.pathsep.join([str(self.local_bin), str(self.state_home / "bin"), env["PATH"]])
        out = self.install_json("--install-deps", "--host", "claude", *self.ws_args(), env=env)
        self.assertTrue(out["ok"])
        self.assertIn("不用加", self.step(out, "shell-path")["state"])
        self.assertFalse(self.zshrc.exists())
        self.assertIn(f"1. 开主会话：在终端里运行 {START_SHORT}", "\n".join(out["next_steps"]))
        self.assertNotIn("path_block", self.load(self.state))

    def test_later_installers_see_dir_on_path(self) -> None:
        """同一次运行里，加完 PATH 后面的安装命令 PATH 里就有 ~/.local/bin：Codex 的脚本看到它已在 PATH 里，不再往
        ~/.zprofile 加自己那段（假安装器照 install.sh 第 602–607 行的判断）"""
        self.install_json("--install-deps", "--host", "both", *self.ws_args(), env=self.env_with())
        for line in self.dep_log.read_text().splitlines():
            if line.startswith(("fake-claude", "fake-codex")):
                self.assertIn(f"PATH={self.local_bin}{os.pathsep}", line)
        self.assertFalse((self.home / ".zprofile").exists())

    def put_tools_in_local_bin(self) -> None:
        """herdr、claude 早就装在 ~/.local/bin，这个目录不在 PATH 里。"""
        self.local_bin.mkdir(parents=True)
        os.symlink(self.fakebin / "herdr", self.local_bin / "herdr")
        (self.local_bin / "claude").write_text("#!/bin/sh\nexit 0\n")
        (self.local_bin / "claude").chmod(0o755)

    def test_only_path_to_ask_says_what_breaks_without_it(self) -> None:
        """herdr、claude 早就装了、只是目录不在 PATH 里：交互终端里这次要问的只有 PATH 这一项，问的是"加"不是"装"；照实说
        加了以后找得到这几个命令，不加的话 drover 在 Herdr 里按名字调用它们会报找不到"""
        self.put_tools_in_local_bin()
        rc, text, answered = self.pty_run([sys.executable, str(INSTALL), "--host", "claude", *self.ws_args()],
                                          self.env_with(), [(b"[Y/n]", "n")])
        self.assertEqual((rc, answered), (0, 1), text[-1500:])
        for words in (*PATH_ONLY_ASK, f"  加了以后：新开的终端里找得到 herdr、claude / codex、能直接敲 {START_SHORT}",
                      "  不加：drover 在 Herdr 里按名字调用 herdr、claude / codex 会报找不到，得自己把目录加进 PATH"):
            self.assertIn(words, text)
        for words in DEPS_ASK:
            self.assertNotIn(words, text)
        self.assertEqual(self.installed(), [])
        self.assertFalse(self.zshrc.exists())

    def test_existing_tools_off_path_only_need_path(self) -> None:
        """herdr、claude 早就在 ~/.local/bin、只是不在 PATH 里：不重装，只加 PATH（同一次同意）"""
        self.put_tools_in_local_bin()
        out = self.install_json("--host", "claude", *self.ws_args(), env=self.env_with())  # 非交互、不带 flag：只提示
        step = self.step(out, "shell-path")
        self.assertEqual((step["changes"], step["level"]), (False, "warn"))
        self.assertIn(f"运行 {RERUN} --install-deps{COPY_NOTE}会往 ~/.zshrc 末尾加", step["action"])
        self.assertIn('export PATH="$HOME/.local/bin:$PATH"', step["note"])
        self.assertFalse(self.zshrc.exists())
        # 没加：herdr、claude 不在这个终端的 PATH 上，启动命令在这里起不来——先自己加 PATH（两个目录一起）、开新终端再敲
        joined = "\n".join(out["next_steps"])
        self.assertIn(f'1. 开主会话：先把 export PATH="$HOME/.local/bin:$PATH"、{DROVER_BIN_EXPORT} 写进 ~/.zshrc', joined)
        self.assertIn(f"再运行 {START_SHORT}", joined)
        out = self.install_json("--install-deps", "--host", "claude", env=self.env_with())
        self.assertEqual(self.installed(), [])
        self.assertTrue(self.step(out, "shell-path")["result"].startswith("完成"))
        self.assertIn('export PATH="$HOME/.local/bin:$PATH"', self.zshrc.read_text())

    def test_block_sourced_twice_adds_dir_once(self) -> None:
        """块里先判断目录在不在 PATH：同一个文件 source 两次也只加一次（sh、zsh、bash 都照这个写法）"""
        self.install_json("--install-deps", "--host", "claude", *self.ws_args(), env=self.env_with())
        for shell in ("/bin/sh", "/bin/zsh", "/bin/bash"):
            if not os.path.exists(shell):
                continue
            p = subprocess.run([shell, "-c", f". '{self.zshrc}'; . '{self.zshrc}'; printf %s \"$PATH\""],
                               env={"HOME": str(self.home), "PATH": "/usr/bin:/bin"}, capture_output=True, text=True,
                               timeout=30)
            self.assertEqual(p.stdout.split(":").count(str(self.local_bin)), 1, (shell, p.stdout, p.stderr))

    def test_which_rc_file(self) -> None:
        """写哪个文件：zsh 是 $ZDOTDIR/.zshrc（默认 ~/.zshrc）；bash 在 macOS 上是 login 读的那个（已有的 ~/.profile 优先于
        新建 ~/.bash_profile），Linux 上是 ~/.bashrc；认不出的 shell 只提示"""
        def path_step(**extra: str) -> dict:
            return self.step(self.install_json("--dry-run", "--install-deps", "--host", "claude", *self.ws_args(),
                                               env=self.env_with(**extra)), "shell-path")
        zdot = self.tmp / "zdot"
        self.assertEqual(path_step(ZDOTDIR=str(zdot))["path"], str(zdot / ".zshrc"))
        mac = platform.system() == "Darwin"
        self.assertEqual(path_step(SHELL="/bin/bash")["path"], "~/.bash_profile" if mac else "~/.bashrc")
        if mac:
            (self.home / ".profile").write_text("# 已有的\n")
            self.assertEqual(path_step(SHELL="/bin/bash")["path"], "~/.profile")
        fish = path_step(SHELL="/opt/homebrew/bin/fish")
        self.assertEqual((fish["changes"], fish["level"]), (False, "warn"))
        self.assertIn("认不出你的 shell", fish["action"])


# ---------------------------------------------------------------- PATH：drover 自己的入口目录（~/.drover/bin）

# shell 配置里 drover 那一段的说明行，改写法之前的版本写进去的原话（已经装了的机器的启动文件里还是它）。
OLD_PATH_NOTE = ("# drover 的 install.py 加的：drover、herdr、claude / codex 这几个命令在下面的目录里。"
                 "python3 install.py --uninstall 会删掉这一段。")


class DroverBinPathTests(InstallTestBase):
    """herdr、claude 都在 PATH 上，只有 ~/.drover/bin（drover 命令所在的目录）不在：已经装过 drover 的机器、和大多数第一次装的
    机器都是这样。加不加沿用装依赖的那一次同意（交互终端问一句、--install-deps 直接加、非交互只提示）。它单独缺不算警告：
    完整路径照样能用，所以非交互重跑（drover update 就是这样跑 install 的）和 --check 的退出码、结论都和它在 PATH 上时一样。"""

    def setUp(self) -> None:
        super().setUp()
        self.zshrc = self.home / ".zshrc"
        dirs = [d for d in self.env["PATH"].split(os.pathsep) if d != str(self.state_home / "bin")]
        self.off_env = dict(self.env, PATH=os.pathsep.join(dirs))

    def ask(self, answer: str) -> tuple:
        """交互终端里装一次（~/.drover/bin 不在 PATH 上）：只问一句，问的就是 PATH 那一段。"""
        rc, text, answered = self.pty_run([sys.executable, str(INSTALL), "--host", "claude", *self.ws_args()], self.off_env,
                                          [(b"[Y/n]", answer)])
        self.assertTrue(answered, f"没看到提问：{text[-500:]}")
        self.assertEqual(text.count("[Y/n]"), 1, text[-2000:])
        # 这一问不装东西：照实说往哪个文件加一段、加了以后新开的终端里能直接敲启动命令、不加也能用完整路径
        for words in (*PATH_ONLY_ASK, f"  加了以后：新开的终端里能直接敲 {START_SHORT}",
                      f"  不加：也能用，{START_SHORT} 敲完整路径 {START_CMD}"):
            self.assertIn(words, text)
        for words in DEPS_ASK:
            self.assertNotIn(words, text)
        return rc, text

    def test_interactive_yes_adds_it(self) -> None:
        """交互终端里同意（直接回车）：往 ~/.zshrc 加带标记的那一段，里面只有 ~/.drover/bin；"下一步"给完整路径（这个终端的
        PATH 还没生效），并说明新开的终端里直接敲短的；新开的 shell 读了这个文件就找得到 drover"""
        rc, text = self.ask("")
        self.assertEqual(rc, 0, text[-1500:])
        block = self.zshrc.read_text()
        self.assertEqual(block.count("# >>> drover PATH >>>"), 1)
        self.assertIn(DROVER_BIN_EXPORT, block)
        self.assertNotIn(".local/bin", block)  # 别的目录都在 PATH 上，不多加
        self.assertEqual(self.load(self.state)["path_block"], str(self.zshrc))
        self.assertIn(f"1. 开主会话：在终端里运行 {START_CMD}（这个终端的 PATH 还没生效，先用完整路径；drover 把 ~/.drover/bin "
                      f"加进了 ~/.zshrc，新开的终端里直接敲 {START_SHORT}）", text)
        p = subprocess.run(["/bin/sh", "-c", f". '{self.zshrc}'; command -v drover"],
                           env={"HOME": str(self.home), "PATH": "/usr/bin:/bin"}, capture_output=True, text=True, timeout=30)
        self.assertEqual(p.stdout.strip(), str(self.bin), p.stderr)

    def test_interactive_no_leaves_rc_alone(self) -> None:
        """交互终端里答 n：不写 shell 配置、也不先备份；只记警告，退出码还是 0；"下一步"给完整路径和自己加的写法"""
        self.zshrc.write_text("# 原来的\n")
        rc, text = self.ask("n")
        self.assertEqual(rc, 0, text[-1500:])
        self.assertIn("你选了不加", text)
        self.assertEqual(self.zshrc.read_text(), "# 原来的\n")
        self.assertEqual(self.backups(self.home, ".zshrc"), [])
        self.assertIn(f"1. 开主会话：在终端里运行 {START_CMD}", text)
        self.assertIn(f"想直接敲 {START_SHORT}：把 {DROVER_BIN_EXPORT} 写进 ~/.zshrc", text)

    def test_non_interactive_only_hints(self) -> None:
        """非交互、不带 --install-deps（agent 的 shell、drover update）：不写 shell 配置，只在这一项的现状、动作和"下一步"里说；
        不算警告，也不进提示（notes）"""
        out = self.install_json("--host", "claude", *self.ws_args(), env=self.off_env)
        self.assertTrue(out["ok"])
        step = self.step(out, "shell-path")
        self.assertEqual((step["changes"], step["level"], step["note"]), (False, "ok", ""))
        self.assertIn("~/.drover/bin 不在 PATH 里", step["state"])
        self.assertIn(START_CMD, step["state"])  # 完整路径照样能用
        self.assertIn(f"运行 {RERUN} --install-deps{COPY_NOTE}会往 ~/.zshrc 末尾加", step["action"])
        self.assertIn(DROVER_BIN_EXPORT, step["action"])
        self.assertFalse([n for n in out["notes"] if "PATH" in n], out["notes"])
        self.assertFalse(self.zshrc.exists())
        self.assertNotIn("path_block", self.load(self.state))
        self.assertEqual(out["next_steps"][1], f"  1. 开主会话：在终端里运行 {START_CMD}")
        self.assertIn(f"     想直接敲 {START_SHORT}：把 {DROVER_BIN_EXPORT} 写进 ~/.zshrc（bash 用 ~/.bashrc），开一个新终端",
                      out["next_steps"])

    def test_on_path_nothing_to_do(self) -> None:
        """~/.drover/bin 已在 PATH 上：这一项不用动（带 --install-deps 也不写），交互终端里不问；"下一步"直接敲短的"""
        out = self.install_json("--install-deps", "--host", "claude", *self.ws_args())
        step = self.step(out, "shell-path")
        self.assertEqual((step["changes"], step["level"]), (False, "ok"))
        self.assertIn("不用加", step["state"])
        self.assertFalse(self.zshrc.exists())
        self.assertNotIn("path_block", self.load(self.state))
        self.assertEqual(out["next_steps"][1], f"  1. 开主会话：在终端里运行 {START_SHORT}")
        rc, text, answered = self.pty_run([sys.executable, str(INSTALL), "--host", "claude"], self.env, [(b"[Y/n]", "n")])
        self.assertEqual((rc, answered), (0, 0), text[-1500:])
        self.assertFalse(self.zshrc.exists())

    def test_rerun_and_check_same_as_on_path(self) -> None:
        """已经装了的机器非交互重跑（drover update 调 install 的写法）和 --check：~/.drover/bin 不在 PATH 上时，退出码、ok、
        每一项的 level、提示（notes）、--check 的结论都和它在 PATH 上时一样；重跑几次都不多出提示，也不写 shell 配置"""
        self.install_json("--host", "claude", *self.ws_args())
        update_args = ("--mode", "link", "--host", "claude")  # bin/drover 的 update_install 这样调（install_json 再加 --json）
        on = self.install_json(*update_args)  # run_install 默认断言退出码 0
        for _ in range(2):
            off = self.install_json(*update_args, env=self.off_env)
            self.assertEqual((off["ok"], off["notes"]), (on["ok"], on["notes"]))
            self.assertEqual([(s["key"], s["level"], s["changes"]) for s in off["steps"]],
                             [(s["key"], s["level"], s["changes"]) for s in on["steps"]])
        self.assertFalse(self.zshrc.exists())
        check_on, check_off = self.install_json("--check"), self.install_json("--check", env=self.off_env)
        self.assertEqual((check_off["ok"], check_off["verdicts"], check_off["deps"]),
                         (check_on["ok"], check_on["verdicts"], check_on["deps"]))

        def verdict_line(env: dict) -> str:
            return next(line for line in self.run_install("--check", env=env).stdout.splitlines() if line.startswith("结果："))
        self.assertEqual(verdict_line(self.off_env), verdict_line(self.env))

    def test_install_deps_extends_older_block(self) -> None:
        """旧版 drover 加过的那一段（只管 ~/.local/bin）：--install-deps 重跑时原地换成两个目录都有的一段，不多出第二段；
        --uninstall 只删这一段，其余内容不动"""
        old = ('# >>> drover PATH >>>\n# 旧版的说明\n'
               'case ":$PATH:" in *":$HOME/.local/bin:"*) ;; *) export PATH="$HOME/.local/bin:$PATH" ;; esac\n'
               '# <<< drover PATH <<<\n')
        self.zshrc.write_text("# 我的\n" + old)
        out = self.install_json("--install-deps", "--host", "claude", *self.ws_args(), env=self.off_env)
        self.assertTrue(self.step(out, "shell-path")["result"].startswith("完成"), self.step(out, "shell-path"))
        text = self.zshrc.read_text()
        self.assertTrue(text.startswith("# 我的\n# >>> drover PATH >>>\n"), text)
        self.assertEqual(text.count("# >>> drover PATH >>>"), 1)
        self.assertIn('export PATH="$HOME/.local/bin:$PATH"', text)
        self.assertIn(DROVER_BIN_EXPORT, text)
        self.install_json("--uninstall", env=self.off_env)
        self.assertEqual(self.zshrc.read_text(), "# 我的\n")

    def test_block_in_older_wording_is_still_recognized(self) -> None:
        """旧版本写进去的那一段（说明那一行是旧写法，OLD_PATH_NOTE）：认这一段靠的是两行标记，不是说明那一行。重跑安装不
        重复加、也不改它；--uninstall 删得干净，其余内容不动。"""
        self.zshrc.write_text("# 我的\n")
        self.install_json("--install-deps", "--host", "claude", *self.ws_args(), env=self.off_env)
        lines = self.zshrc.read_text().splitlines(keepends=True)
        note = lines.index("# >>> drover PATH >>>\n") + 1
        self.assertIn("python3 ~/.drover/pkg/install.py --uninstall 会删掉这一段", lines[note])  # 新写的是新写法
        lines[note] = OLD_PATH_NOTE + "\n"
        old = "".join(lines)
        self.zshrc.write_text(old)
        again = self.install_json("--install-deps", "--host", "claude", env=self.off_env)
        self.assertFalse(self.step(again, "shell-path")["changes"])
        self.assertEqual(self.zshrc.read_text(), old)
        self.assertEqual(len(self.backups(self.home, ".zshrc")), 1)  # 只有第一次加之前的那一份
        self.install_json("--uninstall", env=self.off_env)
        self.assertEqual(self.zshrc.read_text(), "# 我的\n")


# ---------------------------------------------------------------- 首次安装：主工作台没有默认值，不能是家目录


FIRST_INSTALL_HINT = "首次安装要用 --workspace 指定主工作台（你平时放各个仓库、开主会话的目录，不能是家目录）"
WORKSPACE_QUESTION = "主工作台目录（你平时放各个仓库、开主会话的目录，不能是家目录）："
HOME_REASONS = ("Claude Code 会从当前目录往上找 CLAUDE.md", "Codex 会加载 AGENTS.md")


class FirstInstallWorkspaceTests(InstallTestBase):
    """没有 config.json（或 config 里没有 workspace）、又没传 --workspace：交互终端里问（没有默认值），非交互退出码 2、
    不给建议值。主工作台是家目录或它的上级目录时拒绝（--check 只提示，--uninstall 照常）。"""

    def assert_no_suggestion(self, text: str) -> None:
        self.assertIn("--workspace <目录>", text)
        self.assertNotIn("--workspace ~", text)
        self.assertNotIn(str(PKG.parent), text)  # 不拿 clone 的上一级当建议值

    def assert_nothing_written(self, before: dict) -> None:
        self.assertEqual(self.snapshot(), before)
        self.assertFalse(self.state_home.exists())
        self.assertEqual(self.herdr_calls(), [])  # 在计划之前就停下

    def install_pty(self, answers: list) -> tuple:
        return self.pty_run([sys.executable, str(INSTALL), "--host", "claude"], self.env, answers)

    def test_non_interactive_exits_2_without_suggestion(self) -> None:
        before = self.snapshot()
        p = self.run_install("--host", "claude", rc=2)
        self.assertIn(FIRST_INSTALL_HINT, p.stderr)
        self.assertIn("--repo-dir（按名字找仓库的目录）默认就是 workspace", p.stderr)
        self.assertIn("在终端里重跑安装命令会问你", p.stderr)  # 用发布包装的机器上没有 ./install.sh
        self.assertNotIn("install.sh", p.stderr)
        self.assert_no_suggestion(p.stderr)
        self.assertEqual(p.stdout, "")
        self.assert_nothing_written(before)
        self.assertFalse((self.home / "Git-Repo").exists())

    def test_json_exits_2_without_suggestion(self) -> None:
        before = self.snapshot()
        out = self.install_json("--host", "claude", rc=2)
        self.assertFalse(out["ok"])
        self.assertIn(FIRST_INSTALL_HINT, out["error"])
        self.assertEqual(out["missing"], "workspace")
        self.assertNotIn("suggested_workspace", out)
        self.assert_no_suggestion(out["error"])
        self.assert_nothing_written(before)

    def test_dry_run_exits_2_too(self) -> None:
        before = self.snapshot()
        p = self.run_install("--dry-run", "--host", "both", rc=2)
        self.assertIn(FIRST_INSTALL_HINT, p.stderr)
        self.assert_no_suggestion(p.stderr)
        out = self.install_json("--dry-run", "--host", "both", rc=2)
        self.assertIn(FIRST_INSTALL_HINT, out["error"])
        self.assert_nothing_written(before)

    def test_interactive_empty_input_asks_again(self) -> None:
        q = WORKSPACE_QUESTION.encode()
        rc, text, answered = self.install_pty([(q, ""), (q, "~/elsewhere")])
        self.assertEqual((rc, answered), (0, 2), text[-800:])
        self.assertNotIn("不能是家目录）[", text)  # 没有默认值
        self.assertIn("要填一个目录", text)
        self.assertEqual(self.load(self.config), {"workspace": "~/elsewhere", "repo_dirs": ["~/elsewhere"]})
        self.assertIn(BEGIN, (self.home / "elsewhere" / "AGENTS.md").read_text())  # ~ 按 HOME 展开，目录一起新建
        self.assertEqual((self.home / "elsewhere" / "CLAUDE.md").read_text(), "@AGENTS.md\n")

    def test_interactive_home_rejected_then_asks_again(self) -> None:
        q = WORKSPACE_QUESTION.encode()
        rc, text, answered = self.install_pty([(q, "~"), (q, str(self.ws))])
        self.assertEqual((rc, answered), (0, 2), text[-800:])
        self.assertIn("主工作台不能是家目录", text)
        for reason in HOME_REASONS:
            self.assertIn(reason, text)
        self.assertEqual(self.load(self.config)["workspace"], "~/ws")
        self.assert_block(self.agents.read_text())
        for path in (self.home / "AGENTS.md", self.home / "CLAUDE.md", self.claude / "settings.local.json"):
            self.assertFalse(path.exists(), path)

    def test_interactive_eof_and_ctrl_c(self) -> None:
        q = WORKSPACE_QUESTION.encode()
        before = self.snapshot()
        rc, text, answered = self.install_pty([(q, b"\x04")])  # Ctrl-D：按缺参数退出
        self.assertEqual((rc, answered), (2, 1), text[-800:])
        self.assertIn(FIRST_INSTALL_HINT, text)
        rc, text, answered = self.install_pty([(q, signal.SIGINT)])  # Ctrl-C
        self.assertEqual((rc, answered), (130, 1), text[-800:])
        self.assertIn("取消了：没有填主工作台，什么都没装", text)
        self.assertNotIn("Traceback", text)
        self.assert_nothing_written(before)

    def test_workspace_home_or_above_rejected(self) -> None:
        """--workspace 是家目录或它的上级（~、$HOME、$HOME/、相对路径、软链、HOME 的上级、/）：安装、--dry-run、--json
        都退出码 2，原因里提到 CLAUDE.md / AGENTS.md，什么都不写"""
        link = self.tmp / "home-link"
        os.symlink(str(self.home), str(link))
        before = self.snapshot()
        home_cases = ["~", str(self.home), str(self.home) + "/", "home", str(link)]  # "home" 按当前目录 self.tmp 解析
        for ws in home_cases + [str(self.home.parent), "/"]:
            for extra in ([], ["--dry-run"]):
                p = self.run_install("--host", "claude", "--workspace", ws, *extra, rc=2)
                self.assertIn(f"--workspace {ws}：主工作台不能是", p.stderr)
                for reason in HOME_REASONS:
                    self.assertIn(reason, p.stderr)
                if ws in home_cases:
                    self.assertIn("~/.claude/settings.local.json", p.stderr)
                else:
                    self.assertIn("家目录的上级目录", p.stderr)
            out = self.install_json("--host", "claude", "--workspace", ws, rc=2)
            self.assertEqual((out["invalid"], out["rejected_workspace"]), ("workspace", ws))
        self.assert_nothing_written(before)

    def test_existing_config_home_rejected_check_warns(self) -> None:
        """已有 config 的 workspace 是家目录（以前这样装过）：安装、--dry-run 拒绝；--check 只提示（!），退出码不变；
        --uninstall 照常撤掉家目录里的区块"""
        self.install_json("--host", "claude", *self.ws_args())
        # 模拟以前把家目录当主工作台装过：主工作台的三份文件放进家目录，config 改成 ~
        shutil.copy(str(self.agents), str(self.home / "AGENTS.md"))
        shutil.copy(str(self.claude_md), str(self.home / "CLAUDE.md"))
        shutil.copy(str(self.ws_settings), str(self.claude / "settings.local.json"))
        self.write_json(self.config, {"workspace": "~", "repo_dirs": ["~"]})
        before = self.snapshot()
        for extra in ([], ["--dry-run"]):
            p = self.run_install("--host", "claude", *extra, rc=2)
            self.assertIn("config.json 里的 workspace 是 ~：主工作台不能是家目录（~）", p.stderr)
            self.assertIn("重跑时加上 --workspace <目录>", p.stderr)
        self.assertEqual(self.snapshot(), before)
        out = self.install_json("--check")
        self.assertTrue(out["ok"], json.dumps(out, ensure_ascii=False, indent=1))
        verdicts = dict(zip([s["key"] for s in out["steps"]], out["verdicts"]))
        self.assertEqual(verdicts["workspace"], "warn")
        self.assertNotIn("fail", verdicts.values())
        self.assertIn("CLAUDE.md", self.step(out, "workspace")["note"])
        text = self.run_install("--check").stdout  # 退出码 0
        self.assertIn("[!] 主工作台位置  ~", text)
        self.assertEqual(self.snapshot(), before)
        self.assertTrue(self.install_json("--uninstall")["ok"])
        self.assertNotIn(BEGIN, (self.home / "AGENTS.md").read_text())

    def test_existing_config_not_asked(self) -> None:
        self.write_json(self.config, {"workspace": "~/ws", "repo_dirs": ["~/ws"]})
        rc, text, _ = self.install_pty([])
        self.assertEqual(rc, 0, text[-800:])
        self.assertNotIn(WORKSPACE_QUESTION, text)  # 交互终端里也不问，照旧沿用
        self.assertEqual(self.load(self.config), {"workspace": "~/ws", "repo_dirs": ["~/ws"]})
        self.assert_block(self.agents.read_text())

    def test_config_without_workspace_counts_as_first_install(self) -> None:
        self.write_json(self.config, {"repo_dirs": ["~/ws"], "extra": 1})
        before = self.config.read_text()
        out = self.install_json("--host", "claude", rc=2)
        self.assertIn(FIRST_INSTALL_HINT, out["error"])
        self.assertIn("在，但里面没有可用的 workspace（没有这个键）", out["error"])
        self.assertEqual(self.config.read_text(), before)
        self.install_json("--host", "claude", *self.ws_args())  # 传了 --workspace：只补这个键
        self.assertEqual(self.load(self.config), {"repo_dirs": ["~/ws"], "extra": 1, "workspace": "~/ws"})

    def test_check_and_uninstall_without_config(self) -> None:
        """没有 config.json：--check、--uninstall 不问、不按缺参数退出，也不再去碰 ~/Git-Repo"""
        old = self.home / "Git-Repo" / "AGENTS.md"
        self.write(old, "# 个人\n\n" + BEGIN + "\n旧区块\n" + END + "\n")
        before = self.snapshot()
        out = self.install_json("--check", "--host", "claude", rc=1)
        self.assertNotIn("error", out)
        self.assertEqual((out["workspace"], out["repo_dirs"]), (None, []))
        for key in ("workspace-settings", "claude-md", "routing"):
            self.assertEqual(self.step(out, key)["level"], "fail")
            self.assertIn("没有配置主工作台", self.step(out, key)["state"])
        self.assertIn("--workspace", self.step(out, "config")["action"])
        text = self.run_install("--check", "--host", "claude", rc=1).stdout
        self.assertIn("主工作台：没配置", text)
        self.assertNotIn(WORKSPACE_QUESTION, text)
        self.assertTrue(self.install_json("--uninstall", "--dry-run")["ok"])
        out = self.install_json("--uninstall")
        self.assertTrue(out["ok"])
        self.assertFalse([s for s in out["steps"] if "Git-Repo" in s["path"]])
        self.assertEqual(self.snapshot(), before)  # ~/Git-Repo/AGENTS.md 里的区块没被撤


# ---------------------------------------------------------------- install.sh


class InstallShTests(InstallTestBase):
    def minimal_bin(self, uname: str = None, link: tuple = ()) -> Path:
        """只放 install.sh 自己要用的 uname、dirname（可以换成假 uname），外加 link 里列的真实命令。"""
        d = self.tmp / "minbin"
        d.mkdir(exist_ok=True)
        for name in ("dirname", *link):
            os.symlink(shutil.which(name), str(d / name))
        if uname:
            (d / "uname").write_text(f"#!/bin/sh\necho {uname}\n")
            (d / "uname").chmod(0o755)
        else:
            os.symlink(shutil.which("uname"), str(d / "uname"))
        return d

    def run_sh(self, *args: str, path: str) -> subprocess.CompletedProcess:
        return subprocess.run(["/bin/sh", str(INSTALL_SH), *args], env=dict(self.env, PATH=path), cwd=str(self.tmp),
                              stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=120)

    def test_syntax(self) -> None:
        p = subprocess.run(["sh", "-n", str(INSTALL_SH)], capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertTrue(os.access(INSTALL_SH, os.X_OK), "install.sh 要有执行权限")

    def test_missing_git_and_python(self) -> None:
        p = self.run_sh("--dry-run", path=str(self.minimal_bin()))
        self.assertEqual(p.returncode, 1)
        self.assertIn("缺 git", p.stderr)
        self.assertIn("缺 python3", p.stderr)
        if sys.platform == "darwin":
            self.assertIn("xcode-select --install", p.stderr)
        else:
            self.assertIn("sudo apt-get install git", p.stderr)
        self.assertIn("再重跑 ./install.sh", p.stderr)
        self.assertFalse(self.state_home.exists())  # 没进 install.py

    def test_linux_hints(self) -> None:
        p = self.run_sh(path=str(self.minimal_bin(uname="Linux")))
        self.assertEqual(p.returncode, 1)
        self.assertIn("Linux 上能装，但这一版没有实测过", p.stderr)
        self.assertIn("sudo apt-get install git", p.stderr)
        self.assertIn("sudo dnf install python3", p.stderr)
        self.assertNotIn("xcode-select", p.stderr)

    def test_unsupported_os(self) -> None:
        p = self.run_sh(path=str(self.minimal_bin(uname="MINGW64_NT-10.0")))
        self.assertEqual(p.returncode, 1)
        self.assertIn("只支持 macOS（Linux 能装，但未实测），当前系统是 MINGW64_NT-10.0。", p.stderr)
        self.assertIn("Windows 暂不支持", p.stderr)
        self.assertIn("WSL2 的 Ubuntu", p.stderr)

    def test_python_too_old(self) -> None:
        d = self.minimal_bin(link=("git",))
        (d / "python3").write_text("#!/bin/sh\n[ \"$1\" = --version ] && { echo 'Python 3.8.10'; exit 0; }\nexit 1\n")
        (d / "python3").chmod(0o755)
        p = self.run_sh(path=str(d))
        self.assertEqual(p.returncode, 1)
        self.assertIn("版本太旧：Python 3.8.10", p.stderr)
        self.assertNotIn("缺 git", p.stderr)

    def test_passes_args_through(self) -> None:
        p = self.run_sh("--help", path=self.env["PATH"])
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("usage: python3 install.py", p.stdout)
        p = self.run_sh("--dry-run", "--host", "claude", "--workspace", str(self.ws), "--json", path=self.env["PATH"])
        self.assertEqual(p.returncode, 0, p.stderr)
        out = json.loads(p.stdout)
        self.assertEqual((out["command"], out["hosts"], out["workspace"]), ("dry-run", ["claude"], "~/ws"))
        self.assertFalse(self.state_home.exists())


class HelpTests(InstallTestBase):
    def test_help_matches_contract(self) -> None:
        out = self.run_install("--help").stdout
        self.assertIn("[--host claude|codex|both] [--mode link|copy|release] [--workspace DIR] [--repo-dir DIR]... "
                      "[--profile NAME|DIR] [--oncall|--no-oncall] [--install-deps] [--dry-run] [--check] "
                      "[--uninstall]", out)
        for flag in ["--host", "--mode", "--workspace", "--repo-dir", "--profile", "--install-deps", "--dry-run",
                     "--check", "--uninstall", "--oncall", "--no-oncall"]:
            self.assertIn(flag, out)
        self.assertIn("自动判断", out)
        self.assertIn(".bak-drover-", out)
        self.assertIn("--profile none", out)
        self.assertIn("playbook_dirs", out)
        # 开头的"一键安装"两种形态都写：发布包（一条 curl 命令，不用 clone）、git clone
        head = out.split("主工作台（--workspace）")[0]
        self.assertIn("releases/latest/download/install.sh | sh", head)
        self.assertIn("git clone", head)
        self.assertIn("~/.drover/tools/herdr", out)  # 自带的 herdr 放在哪、卸载时留着，帮助里有
        # link / copy 只是从 git clone 装时的方式，更新写 drover update，不写成通用的"git pull 就是更新"
        self.assertIn("--mode link / copy 是从 git clone 装时的方式", out)
        self.assertIn("~/.drover/bin/drover update", out)
        self.assertNotIn("git pull 就是更新", out)
        # herdr 按形态说：--install-deps 用官方脚本装 herdr、有桌面版时另装命令行版，都只在从 git clone 装时；发布包用自带的
        self.assertIn("herdr（只在从 git clone 装、link / copy 方式时", out)
        self.assertIn("不动桌面版：从 git clone 装时照旧另装命令行版", out)
        self.assertIn("用发布包装的用包自带的那份", out)

    def test_no_host_detected(self) -> None:
        env = dict(self.env, PATH=str(self.fakebin.parent / "empty-bin"))  # 没有 claude / codex，也没有两个目录
        p = subprocess.run([sys.executable, str(INSTALL), "--dry-run"], env=env, cwd=str(self.tmp),
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(p.returncode, 2)
        self.assertIn("--host", p.stderr)


# ---------------------------------------------------------------- 飞书 oncall（内置的 herdr-oncall 插件）


ENV_SECRET = "FEISHU_APP_SECRET=envfile-secret-91c2"
# 更新前后是不同的插件目录。模拟只读 status、首次认领和接收程序换新，不起真进程。
FAKE_ONCALL_NODE = """import json
import sys
from pathlib import Path

path = Path(sys.argv[1])
state = json.loads(path.read_text())
plugin = next(p for p in state["plugins"] if p["plugin_id"] == "com.codreamer.herdr.oncall")
assert Path(plugin["plugin_root"]).resolve() == Path.cwd()
if sys.argv[2:] == ["src/actions/status.mjs"]:
    owner, pid = state.get("owner"), state.get("pid")
    status = {"ok": True, "version": state.get("status_version", plugin["version"]),
              "enabled": state.get("switch", True), "poller": {"alive": bool(pid)}}
    if plugin["version"] != "0.7.0":
        socket = state.get("binding", owner)
        status.update(session={"socket_path": "/here"},
                      roles={"main_agent_name": state.get("main_name", "drover")},
                      main_agent={"found": state.get("main_found", False)},
                      owner={"socket_path": owner, "current_session": owner == "/here"})
        status["poller"].update(pid=pid, socket_path=socket, bound_to_owner=bool(owner) and socket == owner,
                                current_session=socket == "/here")
    print(json.dumps(status))
elif "ensurePoller()" in sys.argv[4]:
    assert 'claim: "first"' in sys.argv[4] and "pollHere" not in sys.argv[4]
    assert sys.argv[5] == "/here"
    state["claims"] = state.get("claims", 0) + 1
    if not state.get("owner"):
        state["owner"] = state.get("race_owner", "/here")
    if state["owner"] == "/here":
        state["pid"] = state.get("ensure_pid", 303)
        state["binding"] = state.get("ensure_binding", "/here")
    path.write_text(json.dumps(state))
else:
    assert "restartPoller()" in sys.argv[-1]
    state["restarts"] = state.get("restarts", 0) + 1
    if state.get("owner") == "/here" and not state.get("restart_stuck"):
        state["pid"] = 303
    path.write_text(json.dumps(state))
"""


class OncallPluginTests(InstallTestBase):
    def setUp(self) -> None:
        super().setUp()
        place_fake(self.fakebin / "codex", "#!/bin/sh\nexit 0\n")
        script = self.tmp / "fake_oncall.py"
        script.write_text(FAKE_ONCALL_NODE)
        for root in (self.tmp / "plugin-root", self.fakebin / "plugin-root"):
            self.write(root / "bin" / "run-node.sh",
                       f"""exec '{sys.executable}' '{script}' '{self.fakebin / "herdr-state.json"}' "$@"\n""")
            self.write(root / "src" / "actions" / "status.mjs", "// fake\n")

    def write_user_env(self) -> bytes:
        """插件配置目录里用户自己的 .env（飞书配对、密钥）：drover 不能碰它。"""
        self.write(self.oncall_dir / ".env", f"CHANNEL=feishu\n{ENV_SECRET}\n")
        return (self.oncall_dir / ".env").read_bytes()

    def env_without_node(self) -> dict:
        """PATH 里没有任何 node（假的删掉，真实 PATH 里有 node 的目录也去掉）。"""
        (self.fakebin / "node").unlink()
        dirs = [d for d in self.env["PATH"].split(os.pathsep) if d and not os.path.exists(os.path.join(d, "node"))]
        env = dict(self.env, PATH=os.pathsep.join(dirs))
        self.assertIsNone(shutil.which("node", path=env["PATH"]))
        return env

    def test_not_installed_installs_from_github(self) -> None:
        """--oncall、没装：执行 herdr plugin install fulanto/herdr-oncall --ref stable --yes，写 drover.env，安装记录记
        "是 drover 装的"，config.json 记 oncall: true"""
        out = self.install_json("--host", "claude", *self.ws_args(), "--oncall")
        self.assertTrue(out["oncall"])
        self.assertIs(self.load(self.config)["oncall"], True)
        step = self.step(out, "oncall-plugin")
        self.assertIn("herdr " + ONCALL_INSTALL, step["action"])
        self.assertTrue(step["result"].startswith("完成"))
        self.assertEqual(self.plugin_calls(), [ONCALL_INSTALL])
        self.assertEqual(self.drover_env.read_text(), DROVER_ENV)
        self.assertEqual(self.load(self.state)["oncall"], {"installed_by_drover": True, "env": str(self.drover_env)})
        self.assertEqual(self.step(out, "oncall-node")["state"], "Node 22.11.0")
        check = self.install_json("--check")
        verdicts = dict(zip([s["key"] for s in check["steps"]], check["verdicts"]))
        self.assertEqual([verdicts[k] for k in ("oncall-node", "oncall-plugin", "oncall-env")], ["ok", "ok", "ok"])
        # 再跑一次：插件已经够版本，drover.env 也对，什么都不做（不会重装、不会重复写）
        again = self.install_json("--host", "claude")
        self.assertEqual([s["key"] for s in again["steps"] if s["changes"]], [])
        self.assertEqual(self.plugin_calls(), [ONCALL_INSTALL])
        self.assertTrue(self.load(self.state)["oncall"]["installed_by_drover"])  # 重跑不会把"drover 装的"冲掉

    def test_github_old_version_updates(self) -> None:
        """GitHub 装的、低于 0.8.4：执行 herdr plugin update，不重装；不算 drover 装的"""
        self.set_plugin(version="0.8.3")
        self.set_herdr(owner="/here", pid=101, build_pid=202)
        user_env = self.write_user_env()
        dry = self.install_json("--host", "claude", *self.ws_args(), "--dry-run")
        self.assertIn("herdr " + ONCALL_UPDATE, self.step(dry, "oncall-plugin")["action"])
        self.assertEqual(self.plugin_calls(), [])
        out = self.install_json("--host", "claude", *self.ws_args())
        step = self.step(out, "oncall-plugin")
        self.assertEqual(step["level"], "warn")
        self.assertIn("低于 0.8.4", step["state"])
        self.assertEqual(self.plugin_calls(), [ONCALL_UPDATE])
        self.assertIn("0.8.4", step["result"])
        self.assertEqual(self.herdr_state()["pid"], 202)
        self.assertNotIn("restarts", self.herdr_state())
        self.assertFalse([c for c in self.herdr_calls() if c.startswith("plugin action")])
        self.assertEqual((self.oncall_dir / ".env").read_bytes(), user_env)
        self.assertEqual(self.herdr_state()["plugins"][0]["version"], "0.8.4")
        self.assertEqual(self.drover_env.read_text(), DROVER_ENV)
        self.assertFalse(self.load(self.state)["oncall"]["installed_by_drover"])

    def legacy_poller(self, **settings) -> None:
        self.set_plugin(version="0.7.0")
        self.set_herdr(pid=101, owner=None, binding=None, sessions=[{"running": True, "socket_path": "/here"},
                                                                  {"running": False, "socket_path": "/other"}], **settings)

    def test_legacy_poller_first_claim_in_only_running_session(self) -> None:
        self.legacy_poller()
        self.install_json("--host", "codex", *self.ws_args(), "--dry-run")
        self.assertNotIn("claims", self.herdr_state())
        out = self.install_json("--host", "codex", *self.ws_args())
        self.assertIn("0.8.4", self.step(out, "oncall-plugin")["result"])
        self.install_json("--host", "codex")
        state = self.herdr_state()
        self.assertEqual((state["owner"], state["binding"], state["pid"], state["claims"]), ("/here", "/here", 303, 1))
        self.assertEqual(self.plugin_calls(), [ONCALL_UPDATE])
        self.assertNotIn("restarts", state)
        self.assertFalse([c for c in self.herdr_calls() if c.startswith("plugin action")])

    def test_only_active_pre_ownership_poller_can_be_claimed(self) -> None:
        self.legacy_poller()
        self.set_herdr(pid=None)
        self.install_json("--host", "codex", *self.ws_args())
        self.assertNotIn("claims", self.herdr_state())
        self.set_plugin(version="0.8.2")
        self.set_herdr(pid=101)
        out = self.install_json("--host", "codex", rc=1)
        self.assertIn("归属", self.step(out, "oncall-plugin")["result"])
        self.assertNotIn("claims", self.herdr_state())
        self.assertEqual(self.herdr_state()["pid"], 101)

    def test_legacy_poller_waits_for_drover_main_among_multiple_sessions(self) -> None:
        self.legacy_poller()
        self.set_herdr(sessions=[{"running": True, "socket_path": path} for path in ("/here", "/other")])
        out = self.install_json("--host", "codex", *self.ws_args(), rc=1)
        self.assertIn("归属", self.step(out, "oncall-plugin")["result"])
        self.assertNotIn("claims", self.herdr_state())
        self.assertEqual(self.herdr_state()["pid"], 101)
        self.set_herdr(main_found=True)
        self.install_json("--host", "codex")
        self.assertEqual(self.herdr_state()["pid"], 303)
        self.assertEqual(self.plugin_calls(), [ONCALL_UPDATE])
        self.assertNotIn("legacy_poller", self.load(self.state)["oncall"])

    def test_legacy_poller_ambiguous_or_bound_does_not_claim(self) -> None:
        self.legacy_poller(main_found=True, main_name="someone-else")
        here = {"running": True, "socket_path": "/here"}
        for sessions, binding in ((None, None), ([{"running": True, "socket_path": "/other"}], None),
                                  ([here, {"socket_path": "/other"}], None), ([here], "/other")):
            with self.subTest(sessions=sessions, binding=binding):
                self.set_herdr(sessions=sessions, binding=binding)
                out = self.install_json("--host", "codex", *self.ws_args(), rc=1)
                self.assertIn("归属", self.step(out, "oncall-plugin")["result"])
                self.assertNotIn("claims", self.herdr_state())
                self.assertEqual(self.herdr_state()["pid"], 101)

    def test_legacy_poller_concurrent_owner_wins(self) -> None:
        self.legacy_poller(race_owner="/other")
        out = self.install_json("--host", "codex", *self.ws_args(), rc=1)
        self.assertIn("/other", self.step(out, "oncall-plugin")["result"])
        state = self.herdr_state()
        self.assertEqual((state["owner"], state["pid"]), ("/other", 101))
        self.assertNotIn("restarts", state)

    def test_legacy_poller_needs_new_pid_and_binding(self) -> None:
        for pid, binding in ((101, "/here"), (303, None), (None, "/here")):
            with self.subTest(pid=pid, binding=binding):
                self.legacy_poller(ensure_pid=pid, ensure_binding=binding)
                out = self.install_json("--host", "codex", *self.ws_args(), rc=1)
                self.assertIn("接收程序", self.step(out, "oncall-plugin")["result"])
                self.assertEqual(self.load(self.state)["oncall"]["old_poller_pid"], 101)
                self.assertNotIn("restarts", self.herdr_state())

    def test_old_github_ref_switches_to_stable_without_taking_over_install(self) -> None:
        self.set_plugin(version="0.8.2", ref="main")
        user_env = self.write_user_env()
        self.set_herdr(install_version="0.8.4", owner="/here", pid=101)
        out = self.install_json("--host", "codex", *self.ws_args(), "--mode", "copy")
        self.assertEqual(self.plugin_calls(), [ONCALL_INSTALL])
        self.assertIn("0.8.4", self.step(out, "oncall-plugin")["result"])
        self.assertEqual(self.herdr_state()["plugins"][0]["source"]["requested_ref"], "stable")
        self.assertEqual(self.herdr_state()["pid"], 303)
        self.assertEqual(self.herdr_state()["restarts"], 1)
        self.assertEqual((self.oncall_dir / ".env").read_bytes(), user_env)
        state = self.load(self.state)
        self.assertFalse(state["oncall"]["installed_by_drover"])
        self.assertEqual((state["mode"], state["hosts"]), ("copy", ["codex"]))
        self.install_json("--mode", "copy", "--host", "codex")
        self.assertEqual(self.herdr_state()["restarts"], 1)
        self.assertEqual(self.plugin_calls(), [ONCALL_INSTALL])

    def test_unchanged_version_fails_then_retries(self) -> None:
        self.set_plugin(version="0.8.2")
        self.set_herdr(update_version="0.8.2")
        out = self.install_json("--host", "codex", *self.ws_args(), rc=1)
        result = self.step(out, "oncall-plugin")["result"]
        self.assertTrue(result.startswith("失败"), result)
        self.assertIn("0.8.2", result)
        self.assertIn("0.8.4", result)
        self.assertNotIn("installed_commit", self.load(self.state))
        before = self.snapshot()
        check = self.install_json("--check")
        self.assertEqual(self.step(check, "oncall-plugin")["level"], "warn")
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.plugin_calls(), [ONCALL_UPDATE])
        self.set_herdr(update_version="0.8.4")
        self.install_json("--mode", "link", "--host", "codex")
        self.assertEqual(self.plugin_calls(), [ONCALL_UPDATE, ONCALL_UPDATE])
        self.assertNotIn("restarts", self.herdr_state())  # 没有归属记录不认领

    def test_update_command_and_recheck_failures(self) -> None:
        for setting, message in (("plugin_update_fail", "fake: update failed"), ("fail_recheck", "plugin list"),
                                 ("update_enabled", "禁用"), ("status_version", "0.8.2")):
            with self.subTest(setting=setting):
                self.set_plugin(version="0.8.2")
                self.set_herdr(plugin_list_fail=False, plugin_update_fail=setting == "plugin_update_fail",
                               fail_recheck=setting == "fail_recheck", update_enabled=setting != "update_enabled",
                               status_version="0.8.2" if setting == "status_version" else "0.8.4")
                out = self.install_json("--host", "codex", *self.ws_args(), rc=1)
                self.assertIn(message, self.step(out, "oncall-plugin")["result"])
                self.assertFalse(out["ok"])
        self.assertNotIn("restarts", self.herdr_state())

    def test_install_too_old_retries_as_update(self) -> None:
        self.set_herdr(install_version="0.8.2")
        out = self.install_json("--host", "codex", *self.ws_args(), "--oncall", rc=1)
        self.assertIn("0.8.2", self.step(out, "oncall-plugin")["result"])
        self.install_json("--mode", "link", "--host", "codex")
        self.assertEqual(self.plugin_calls(), [ONCALL_INSTALL, ONCALL_UPDATE])
        self.assertTrue(self.load(self.state)["oncall"]["installed_by_drover"])

    def test_missing_ref_reinstall_still_too_old(self) -> None:
        self.set_plugin(version="0.6.6", ref=None)
        (self.tmp / "plugin-root" / "src" / "actions" / "status.mjs").unlink()
        self.set_herdr(install_version="0.8.2")
        out = self.install_json("--host", "codex", *self.ws_args(), rc=1)
        self.assertIn("0.8.2", self.step(out, "oncall-plugin")["result"])
        self.assertEqual(self.plugin_calls(), [ONCALL_INSTALL])
        self.assertFalse(self.load(self.state)["oncall"]["installed_by_drover"])

    def test_switch_ref_keeps_github_source(self) -> None:
        plugin = self.plugin_entry(version="0.8.2", ref="main")
        plugin["source"].update(owner="team", repo="plugins", subdir="oncall")
        self.set_herdr(plugins=[plugin])
        self.install_json("--host", "codex", *self.ws_args())
        self.assertEqual(self.plugin_calls(), ["plugin install team/plugins/oncall --ref stable --yes"])

    def test_status_failed_before_upgrade_does_not_guess_switch_or_pid(self) -> None:
        self.set_plugin(version="0.8.2")
        self.set_herdr(owner="/here", pid=101)
        (self.tmp / "plugin-root" / "bin" / "run-node.sh").write_text("exit 1\n")
        out = self.install_json("--host", "codex", *self.ws_args(), rc=1)
        self.assertIn("status", self.step(out, "oncall-plugin")["result"])
        self.assertEqual(self.plugin_calls(), [])

    def test_retry_after_failed_list_checks_old_poller(self) -> None:
        self.set_plugin(version="0.8.2")
        self.set_herdr(owner="/here", pid=101, fail_recheck=True)
        self.install_json("--host", "codex", *self.ws_args(), rc=1)
        self.set_herdr(plugin_list_fail=False)
        self.install_json("--mode", "link", "--host", "codex")
        self.assertEqual(self.herdr_state()["pid"], 303)
        self.assertEqual(self.plugin_calls(), [ONCALL_UPDATE])

    def test_other_owner_replaced_by_build_needs_no_restart(self) -> None:
        self.set_plugin(version="0.8.2")
        self.set_herdr(owner="/other", pid=101, build_pid=202)
        self.install_json("--host", "codex", *self.ws_args())
        self.assertEqual(self.herdr_state()["pid"], 202)
        self.assertNotIn("restarts", self.herdr_state())
        self.assertFalse([c for c in self.herdr_calls() if c.startswith("plugin action")])

    def test_poller_not_replaced_retries_without_updating_again(self) -> None:
        self.set_plugin(version="0.8.2")
        self.set_herdr(owner="/here", pid=101, restart_stuck=True)
        out = self.install_json("--host", "codex", *self.ws_args(), rc=1)
        self.assertIn("接收程序", self.step(out, "oncall-plugin")["result"])
        self.assertEqual(self.herdr_state()["pid"], 101)
        self.set_herdr(restart_stuck=False)
        self.install_json("--check")
        self.assertEqual(self.herdr_state()["restarts"], 1)
        self.install_json("--mode", "link", "--host", "codex")
        self.assertEqual(self.herdr_state()["pid"], 303)
        self.assertEqual(self.plugin_calls(), [ONCALL_UPDATE])

    def test_other_owner_never_claimed(self) -> None:
        self.set_plugin(version="0.8.2")
        self.set_herdr(owner="/other", pid=101)
        out = self.install_json("--host", "codex", *self.ws_args(), rc=1)
        self.assertIn("/other", self.step(out, "oncall-plugin")["result"])
        self.assertEqual(self.herdr_state()["pid"], 101)
        self.set_herdr(pid=202)  # 归属会话自行换新了
        self.install_json("--mode", "link", "--host", "codex")
        self.assertEqual(self.plugin_calls(), [ONCALL_UPDATE])
        self.assertNotIn("restarts", self.herdr_state())
        self.assertFalse([c for c in self.herdr_calls() if c.startswith("plugin action")])

    def test_github_current_only_writes_env(self) -> None:
        """GitHub 装的、版本够：只写 drover.env（整份），同目录的 .env 一个字节都不动"""
        self.set_plugin(version="0.9.0", ref="main")
        user_env = self.write_user_env()
        mtime = (self.oncall_dir / ".env").stat().st_mtime_ns
        self.write(self.drover_env, "MAIN_AGENT_NAME=someone-else\n")  # 旧的 / 被手改过的 drover.env：整份覆盖
        out = self.install_json("--host", "claude", *self.ws_args())
        self.assertEqual(self.plugin_calls(), [])
        self.assertEqual(self.step(out, "oncall-plugin")["level"], "ok")
        env_step = self.step(out, "oncall-env")
        self.assertEqual((env_step["level"], env_step["path"]), ("warn", disp_home(self.home, self.drover_env)))
        self.assertEqual(self.drover_env.read_text(), DROVER_ENV)
        self.assertEqual((self.oncall_dir / ".env").read_bytes(), user_env)
        self.assertEqual((self.oncall_dir / ".env").stat().st_mtime_ns, mtime)
        self.assertNotIn("envfile-secret", json.dumps(out, ensure_ascii=False))
        self.assertEqual(sorted(p.name for p in self.oncall_dir.iterdir()), [".env", "drover.env"])  # 没留临时文件

    def test_local_link_left_alone(self) -> None:
        """本地链接（开发机）：不动；版本低时提示去链接的目录 git pull；drover.env 照写"""
        self.set_plugin(version="0.6.6", source="local")
        out = self.install_json("--host", "claude", *self.ws_args())
        step = self.step(out, "oncall-plugin")
        self.assertEqual((step["level"], step["changes"]), ("warn", False))
        self.assertIn("git pull", step["note"])
        self.assertIn(str(self.tmp / "plugin-root"), step["note"])
        self.assertEqual(self.plugin_calls(), [])
        self.assertEqual(self.drover_env.read_text(), DROVER_ENV)
        self.set_plugin(version="0.8.4", source="local")
        self.assertEqual(self.step(self.install_json("--check"), "oncall-plugin")["level"], "ok")

    def test_disabled_only_hints(self) -> None:
        """在 herdr 里被禁用：不替用户打开，也不更新，只提示"""
        self.set_plugin(version="0.6.6", source="github", enabled=False)
        out = self.install_json("--host", "claude", *self.ws_args())
        step = self.step(out, "oncall-plugin")
        self.assertEqual((step["level"], step["changes"]), ("warn", False))
        self.assertIn(f"herdr plugin enable {PLUGIN_ID}", step["note"])
        self.assertEqual(self.plugin_calls(), [])
        self.assertFalse([c for c in self.herdr_calls() if c.startswith("plugin enable")])

    def test_switch_off_only_hints(self) -> None:
        """插件自己的开关关着（status 脚本报 enabled: false）：只提示 drover oncall on"""
        self.set_plugin(version="0.8.2")
        self.set_herdr(switch=False)
        out = self.install_json("--host", "claude", *self.ws_args())
        step = self.step(out, "oncall-plugin")
        self.assertEqual((step["level"], step["changes"]), ("warn", False))
        self.assertIn("drover oncall on", step["note"])
        self.assertFalse([c for c in self.herdr_calls() if c.startswith("plugin action")])

    def test_legacy_ids_hinted(self) -> None:
        self.set_herdr(plugins=[{"plugin_id": "fulanto.oncall", "version": "0.3.0", "enabled": True,
                                 "source": {"kind": "github"}}])
        out = self.install_json("--host", "claude", *self.ws_args(), "--oncall")
        step = self.step(out, "oncall-plugin")
        self.assertIn("fulanto.oncall", step["note"])
        self.assertEqual(self.plugin_calls(), [ONCALL_INSTALL])

    def test_no_oncall_skips_and_is_remembered(self) -> None:
        """--no-oncall 照样认：跳过插件和 drover.env（连 plugin list 都不调），记进 config.json；之后不带参数重跑也跳过、
        "下一步"里也不再提 --oncall；--oncall 改回来。主会话登记 hook 照装（登记主会话是 drover 自己的事）。"""
        out = self.install_json("--host", "claude", *self.ws_args(), "--no-oncall")
        self.assertFalse(out["oncall"])
        self.assertEqual(self.load(self.config)["oncall"], False)
        for key in ("oncall-node", "oncall-plugin", "oncall-env"):
            self.assertEqual((self.step(out, key)["changes"], self.step(out, key)["level"]), (False, "ok"))
        # 现状里说要接时怎么办：给完整命令（用发布包装的机器上当前目录里没有 install.py），copy 方式装的多带的参数一起写
        self.assertIn(f"要接时运行 {RERUN} --oncall{COPY_NOTE}", self.step(out, "oncall-plugin")["state"])
        self.assertFalse([c for c in self.herdr_calls() if c.startswith("plugin")])
        self.assertFalse(self.oncall_dir.exists())
        self.assertIn(self.session_entry(), self.load(self.settings)["hooks"]["SessionStart"][0]["hooks"])
        self.assertNotIn("--oncall", "\n".join(out["next_steps"]))
        again = self.install_json("--host", "claude")
        self.assertFalse(again["oncall"])
        self.assertFalse([c for c in self.herdr_calls() if c.startswith("plugin")])
        self.assertTrue(self.install_json("--check")["ok"])
        self.assertIn("不接（要接加 --oncall）", self.run_install("--host", "claude", "--dry-run").stdout)
        back = self.install_json("--host", "claude", "--oncall")
        self.assertTrue(back["oncall"])
        self.assertIn("只改显式传的键", self.step(back, "config")["action"])
        self.assertEqual(self.load(self.config)["oncall"], True)
        self.assertEqual(self.plugin_calls(), [ONCALL_INSTALL])
        self.assertEqual(self.drover_env.read_text(), DROVER_ENV)
        self.assertEqual(len(self.backups(self.state_home, "config.json")), 1)  # 改 config.json 之前备份
        p = self.run_install("--no-oncall", "--oncall", rc=2)
        self.assertIn("not allowed with", p.stderr)

    def test_fresh_install_skips_by_default(self) -> None:
        """新装不带参数：不装插件、不写 drover.env、不配对，config.json 里不记 oncall（没选过），--check 不算失败；
        "下一步"提示可以加 --oncall。只读查一次 plugin list（看是不是以前就装着插件）"""
        out = self.install_json("--host", "claude", *self.ws_args())
        self.assertFalse(out["oncall"])
        self.assertNotIn("oncall", self.load(self.config))
        for key in ("oncall-node", "oncall-plugin", "oncall-env"):
            step = self.step(out, key)
            self.assertEqual((step["changes"], step["level"]), (False, "ok"), key)
        self.assertIn("--oncall", self.step(out, "oncall-plugin")["state"])
        self.assertEqual([c for c in self.herdr_calls() if c.startswith("plugin")], ["plugin list --json"])
        self.assertFalse(self.oncall_dir.exists())
        self.assertNotIn("oncall", self.load(self.state))
        self.assertIn("运行 python3 ~/.drover/pkg/install.py --oncall", "\n".join(out["next_steps"]))
        self.assertNotIn("drover oncall pair", "\n".join(out["next_steps"]))
        check = self.install_json("--check")
        self.assertTrue(check["ok"])
        verdicts = dict(zip([s["key"] for s in check["steps"]], check["verdicts"]))
        self.assertEqual([verdicts[k] for k in ("oncall-node", "oncall-plugin", "oncall-env")], ["ok", "ok", "ok"])
        # 没有 Node、herdr 没在运行也不影响：没选装的不查
        self.set_herdr(plugin_list_fail=True)
        self.assertTrue(self.install_json("--check", env=self.env_without_node())["ok"])
        self.assertEqual(self.plugin_calls(), [])

    def test_already_installed_kept_on_rerun(self) -> None:
        """以前默认装的那批（config.json 里没有 oncall 键）：drover update 那样只带 --mode / --host 重跑，照旧保留、照旧更新，
        --check 照旧查。认"已经接上了"：安装记录里有 oncall，或者 herdr 里装着插件"""
        self.install_json("--host", "claude", *self.ws_args(), "--oncall")
        config = self.load(self.config)
        del config["oncall"]  # 改默认之前装的：config.json 里没有这个键
        self.write_json(self.config, config)
        # 1) 安装记录里有 oncall：插件在 GitHub 上出了新版、本机的低于最低版本 → update，不卸、不停
        self.set_herdr(plugins=[dict(self.herdr_state()["plugins"][0], version="0.6.6")])
        self.drover_env.write_text("MAIN_AGENT_NAME=old\n")
        out = self.install_json("--mode", "link", "--host", "claude")
        self.assertTrue(out["oncall"])
        self.assertIn("herdr " + ONCALL_UPDATE, self.step(out, "oncall-plugin")["action"])
        self.assertEqual(self.plugin_calls(), [ONCALL_INSTALL, ONCALL_UPDATE])
        self.assertEqual(self.herdr_state()["plugins"][0]["version"], "0.8.4")
        self.assertEqual(self.drover_env.read_text(), DROVER_ENV)
        self.assertEqual(self.load(self.state)["oncall"], {"installed_by_drover": True, "env": str(self.drover_env)})
        self.assertNotIn("oncall", self.load(self.config))  # 不替用户写选择
        self.drover_env.unlink()
        self.assertEqual(self.step(self.install_json("--check", rc=1), "oncall-env")["level"], "fail")  # 照旧查
        # 2) 安装记录里没有（比如别人自己装的插件、记录被删了）：herdr 里装着插件也算接上了
        self.state.unlink()
        out = self.install_json("--mode", "link", "--host", "claude")
        self.assertTrue(out["oncall"])
        self.assertEqual(self.drover_env.read_text(), DROVER_ENV)
        self.assertEqual(self.plugin_calls(), [ONCALL_INSTALL, ONCALL_UPDATE])  # 版本够了：不装、不更新
        self.assertTrue(self.install_json("--check")["ok"])

    def test_uninstall_removes_env_hook_and_only_drover_installed_plugin(self) -> None:
        """--uninstall：删 drover.env、撤主会话登记 hook；插件是 drover 装的才卸；插件的 .env 不删"""
        self.install_json("--host", "claude", *self.ws_args(), "--oncall")
        user_env = self.write_user_env()
        out = self.install_json("--uninstall")
        self.assertTrue(out["ok"])
        self.assertFalse(self.drover_env.exists())
        self.assertEqual((self.oncall_dir / ".env").read_bytes(), user_env)
        self.assertIn("plugin uninstall " + PLUGIN_ID, self.herdr_calls())
        self.assertEqual(self.herdr_state()["plugins"], [])
        self.assertFalse(self.settings.exists())  # install 新建的 settings.json：两个 hook 和权限都撤完，整个删掉
        self.assertTrue(any("飞书配对" in k for k in out["kept"]))

        # 用户自己装的插件：drover.env 删，插件不卸
        self.set_plugin(version="0.8.4", source="github")
        self.install_json("--host", "claude", *self.ws_args())
        self.assertFalse(self.load(self.state)["oncall"]["installed_by_drover"])
        before = len([c for c in self.herdr_calls() if c.startswith("plugin uninstall")])
        out = self.install_json("--uninstall")
        self.assertIn("不是 drover 装的", self.step(out, "oncall-plugin")["state"])
        self.assertFalse(self.step(out, "oncall-plugin")["changes"])
        self.assertEqual(len([c for c in self.herdr_calls() if c.startswith("plugin uninstall")]), before)
        self.assertEqual(len(self.herdr_state()["plugins"]), 1)
        self.assertFalse(self.drover_env.exists())

    def test_uninstall_one_host_keeps_oncall(self) -> None:
        """只撤一个宿主、另一个还装着：drover.env 和插件留着（宿主无关，和路由区块一样）"""
        self.install_json("--host", "both", *self.ws_args(), "--oncall")
        out = self.install_json("--uninstall", "--host", "codex")
        self.assertFalse([s for s in out["steps"] if s["key"].startswith("oncall")])
        self.assertTrue(self.drover_env.exists())
        self.assertEqual(self.load(self.state)["oncall"]["env"], str(self.drover_env))

    def test_dry_run_lists_commands_and_writes_nothing(self) -> None:
        """dry-run：计划里列出要执行的 herdr 命令；不装、不写，也不调会建目录的 config-dir"""
        before = self.snapshot()
        out = self.install_json("--host", "claude", *self.ws_args(), "--oncall", "--dry-run")
        self.assertIn("herdr " + ONCALL_INSTALL, self.step(out, "oncall-plugin")["action"])
        env_step = self.step(out, "oncall-env")
        self.assertEqual(env_step["path"], "<插件配置目录>/drover.env")
        self.assertIn(f"herdr plugin config-dir {PLUGIN_ID}", env_step["action"])
        self.assertEqual(self.snapshot(), before)
        self.assertFalse([c for c in self.herdr_calls() if c.startswith(("plugin install", "plugin config-dir"))])
        text = self.run_install("--host", "claude", *self.ws_args(), "--oncall", "--dry-run").stdout
        self.assertIn("herdr " + ONCALL_INSTALL, text)
        self.assertIn("herdr plugin install / update", text)
        self.assertEqual(self.snapshot(), before)

    def test_node_missing_or_old(self) -> None:
        """--check：Node 低于 22 只提示（收不到飞书回复）；没有 Node 算没装对。install 时没有 Node：插件这一项失败、
        说明原因，其余照装"""
        self.install_json("--host", "claude", *self.ws_args(), "--oncall")
        self.set_node("v20.11.1")
        check = self.install_json("--check")
        node = self.step(check, "oncall-node")
        self.assertEqual(node["level"], "warn")
        self.assertIn("收不到飞书里的回复", node["note"])
        self.set_node("v16.20.0")
        self.assertEqual(self.step(self.install_json("--check", rc=1), "oncall-node")["level"], "fail")
        env = self.env_without_node()
        check = self.install_json("--check", rc=1, env=env)
        verdicts = dict(zip([s["key"] for s in check["steps"]], check["verdicts"]))
        self.assertEqual(verdicts["oncall-node"], "fail")
        self.assertIn("没找到 Node", self.step(check, "oncall-node")["state"])
        self.assertIn("oncall-node", [s["key"] for s, v in zip(check["steps"], check["verdicts"]) if v == "fail"])

    def test_install_without_node_fails_only_that_item(self) -> None:
        env = self.env_without_node()
        out = self.install_json("--host", "claude", *self.ws_args(), "--oncall", rc=1, env=env)
        step = self.step(out, "oncall-plugin")
        self.assertIn("没法装", step["action"])
        self.assertIn("--no-oncall", step["note"])
        self.assertEqual(self.plugin_calls(), [])
        for key in ("pkg", "bin", "config", "claude-hook", "claude-session-hook", "routing"):
            self.assertTrue(self.step(out, key)["result"].startswith("完成"), key)
        self.assertTrue(self.agents.exists())

    def test_install_failure_does_not_block_others(self) -> None:
        """GitHub 访问不了（plugin install 失败）：这一项报失败、写明原因和 --no-oncall，其余照装，退出码 1"""
        self.set_herdr(plugin_install_fail=True)
        out = self.install_json("--host", "claude", *self.ws_args(), "--oncall", rc=1)
        step = self.step(out, "oncall-plugin")
        self.assertTrue(step["result"].startswith("失败"))
        self.assertIn("could not reach github.com", step["result"])
        self.assertIn("--no-oncall", step["result"])
        self.assertTrue(self.step(out, "oncall-env")["result"].startswith("失败"))
        self.assertTrue(self.step(out, "routing")["result"].startswith("完成"))
        self.assertTrue(self.step(out, "state")["result"].startswith("完成"))
        self.assertNotIn("oncall", self.load(self.state))  # 没装上：不记"drover 装的"
        self.set_herdr(plugin_install_fail=False)
        self.install_json("--host", "claude")  # 网络好了重跑：补上
        self.assertEqual(self.drover_env.read_text(), DROVER_ENV)

    def test_plugin_list_failure(self) -> None:
        """--oncall 时 herdr plugin list 报错（比如 herdr 没在运行）：插件这一项失败（说明原因），其余照装"""
        self.set_herdr(plugin_list_fail=True)
        out = self.install_json("--host", "claude", *self.ws_args(), "--oncall", rc=1)
        step = self.step(out, "oncall-plugin")
        self.assertIn("查不了", step["state"])
        self.assertIn("herdr 没在运行", step["state"])
        self.assertEqual(step["result"], "没法处理")
        self.assertTrue(self.step(out, "routing")["result"].startswith("完成"))

    def test_check_reports_env_and_plugin(self) -> None:
        self.install_json("--host", "claude", *self.ws_args(), "--oncall")
        self.drover_env.write_text("MAIN_AGENT_NAME=x\n")
        self.assertEqual(self.step(self.install_json("--check"), "oncall-env")["level"], "warn")
        self.drover_env.unlink()
        bad = self.install_json("--check", rc=1)
        self.assertEqual(self.step(bad, "oncall-env")["level"], "fail")
        self.set_herdr(plugins=[])
        bad = self.install_json("--check", rc=1)
        self.assertEqual(self.step(bad, "oncall-plugin")["level"], "fail")
        self.assertIn("没装", self.step(bad, "oncall-env")["state"])
        self.assertEqual(self.plugin_calls(), [ONCALL_INSTALL])  # --check 只查不装

    def install_with_new_herdr(self) -> None:
        nobin = self.tmp / "nobin"
        nobin.mkdir()
        (nobin / "claude").write_text("#!/bin/sh\nexit 0\n")
        (nobin / "claude").chmod(0o755)
        os.symlink(self.fakebin / "node", nobin / "node")
        dirs = [d for d in os.environ.get("PATH", "").split(os.pathsep) if d and not os.path.exists(os.path.join(d, "herdr"))]
        script = self.tmp / "installer.sh"
        script.write_text(f"#!/bin/sh\nmkdir -p \"$HOME/.local/bin\"\nln -sf '{self.fakebin / 'herdr'}' \"$HOME/.local/bin/herdr\"\n")
        env = dict(self.env, PATH=os.pathsep.join([str(nobin), *dirs]), **{INSTALLER_ENV: f"sh '{script}'"})
        out = self.install_json("--install-deps", "--host", "claude", *self.ws_args(), "--oncall", env=env)
        self.assertEqual(self.step(out, "oncall-plugin")["state"], "herdr 还没装")
        self.assertEqual(self.drover_env.read_text(), DROVER_ENV)

    def test_herdr_installed_in_same_run(self) -> None:
        self.install_with_new_herdr()
        self.assertEqual(self.plugin_calls(), [ONCALL_INSTALL])

    def test_old_plugin_found_after_installing_herdr(self) -> None:
        self.set_plugin(version="0.8.2")
        self.install_with_new_herdr()
        self.assertEqual(self.plugin_calls(), [ONCALL_UPDATE])
        self.assertEqual(self.herdr_state()["plugins"][0]["version"], "0.8.4")


def disp_home(home: Path, p: Path) -> str:
    return "~" + str(p)[len(str(home)):]


# ---------------------------------------------------------------- 主会话登记 hook（~/.claude/settings.json 的 SessionStart）


class SessionHookTests(InstallTestBase):
    def ours(self) -> list:
        return [h for g in self.load(self.settings).get("hooks", {}).get("SessionStart", []) for h in g.get("hooks", [])
                if "main-register --hook" in h.get("command", "")]

    def test_install_update_check_uninstall(self) -> None:
        """装：SessionStart 末尾加一组（不设 matcher），herdr 的 SessionStart、用户的其他 hook 原样保留；重跑幂等；
        旧路径就地更新；--check 缺了算没装对；--uninstall 只撤自己那一项"""
        original = {"hooks": {"SessionStart": HERDR_SESSION_START, "PreToolUse": [USER_PRE_TOOL]}, "model": "opus"}
        self.write_json(self.settings, original)
        out = self.install_json("--host", "claude", *self.ws_args())
        step = self.step(out, "claude-session-hook")
        self.assertIn("SessionStart（不设 matcher）", step["action"])
        self.assertIn("timeout 15 秒", step["action"])
        settings = self.load(self.settings)
        self.assertEqual(settings["hooks"]["SessionStart"], HERDR_SESSION_START + [{"hooks": [self.session_entry()]}])
        self.assertEqual(settings["hooks"]["PreToolUse"][0], USER_PRE_TOOL)
        self.assertNotIn(str(PKG), self.session_command())  # 指向装好的包
        again = self.install_json("--host", "claude")
        self.assertFalse(self.step(again, "claude-session-hook")["changes"])
        self.assertEqual(len(self.ours()), 1)

        # 旧路径（比如以前装在别处）：就地更新那一项，不重复追加
        stale = "python3 -I /old/pkg/bin/drover main-register --hook || true"
        settings = self.load(self.settings)
        settings["hooks"]["SessionStart"][-1]["hooks"][0]["command"] = stale
        self.write_json(self.settings, settings)
        bad = self.install_json("--check", rc=1)
        self.assertEqual(self.step(bad, "claude-session-hook")["level"], "fail")
        upd = self.install_json("--host", "claude")
        self.assertIn("更新那一项", self.step(upd, "claude-session-hook")["action"])
        self.assertEqual(self.ours(), [self.session_entry()])
        self.assertTrue(self.install_json("--check")["ok"])

        # 被删了：--check 报没装对，重跑补上
        settings = self.load(self.settings)
        settings["hooks"]["SessionStart"] = HERDR_SESSION_START
        self.write_json(self.settings, settings)
        bad = self.install_json("--check", rc=1)
        failed = [s["key"] for s, v in zip(bad["steps"], bad["verdicts"]) if v == "fail"]
        self.assertEqual(failed, ["claude-session-hook"])
        self.install_json("--host", "claude")
        self.assertEqual(len(self.ours()), 1)

        self.install_json("--uninstall")
        after = self.load(self.settings)
        self.assertEqual((after["hooks"], after["model"]), (original["hooks"], original["model"]))  # 只撤自己的，别的原样

    def test_check_needs_installed_cli(self) -> None:
        """hook 在、但装好的包里没有 bin/drover（包被删了）：--check 算没装对"""
        self.install_json("--host", "claude", "--mode", "copy", *self.ws_args())
        (self.pkg_dir / "bin" / "drover").unlink()
        bad = self.install_json("--check", rc=1)
        self.assertIn("不存在", self.step(bad, "claude-session-hook")["state"])

    def test_hook_command_is_quiet_outside_main_session(self) -> None:
        """照 Claude Code 的做法用 shell 跑 settings 里的命令：不是主会话（不在 herdr 里、工作目录不是主工作台）时
        退出码 0、stdout 为空，一次 herdr 都不调"""
        self.install_json("--host", "claude", *self.ws_args())
        calls_before = len(self.herdr_calls())
        env = {k: v for k, v in self.env.items() if not k.startswith("HERDR_")}  # 测试进程可能跑在真的 herdr 里
        payload = json.dumps({"session_id": "s1", "cwd": str(self.tmp), "hook_event_name": "SessionStart",
                              "source": "startup"})
        for extra in ({}, {"HERDR_ENV": "1", "HERDR_PANE_ID": "w0:p0"}):
            p = subprocess.run(["sh", "-c", self.session_command()], input=payload, env=dict(env, **extra),
                               cwd=str(self.tmp), capture_output=True, text=True, timeout=60)
            self.assertEqual((p.returncode, p.stdout), (0, ""), p.stderr)
        self.assertEqual(len(self.herdr_calls()), calls_before)

    def test_codex_host_has_no_session_hook(self) -> None:
        """Codex 不装：codex 的 SessionStart 第一条消息时才跑、新 hook 要信任（会卡住所有 codex 会话的启动）"""
        out = self.install_json("--host", "codex", *self.ws_args())
        self.assertFalse([s for s in out["steps"] if s["key"] == "claude-session-hook"])
        self.assertFalse((self.codex / "hooks.json").exists())
        self.assertIn("第一条消息时跑 drover main-register", self.run_install("--help").stdout)


# ---------------------------------------------------------------- 主会话读新规则 hook（~/.claude/settings.json 的 UserPromptSubmit）

USER_PROMPT_SUBMIT = [{"hooks": [{"type": "command", "command": "~/.claude/hooks/prompt-log.sh"}]}]


class PromptHookTests(InstallTestBase):
    def ours(self) -> list:
        return [h for g in self.load(self.settings).get("hooks", {}).get("UserPromptSubmit", [])
                for h in g.get("hooks", []) if "rules --hook" in h.get("command", "")]

    def test_install_rerun_check_uninstall(self) -> None:
        """装：UserPromptSubmit 末尾加一组（不设 matcher、timeout 10 秒），用户自己的 UserPromptSubmit 和别的 hook 原样保留；
        重跑幂等（不重复追加）；旧路径就地更新；被删了 --check 算没装对、重跑补上；--uninstall 只撤自己那一项"""
        original = {"hooks": {"UserPromptSubmit": USER_PROMPT_SUBMIT, "SessionStart": HERDR_SESSION_START},
                    "model": "opus"}
        self.write_json(self.settings, original)
        out = self.install_json("--host", "claude", *self.ws_args())
        step = self.step(out, "claude-prompt-hook")
        self.assertIn("UserPromptSubmit（不设 matcher）", step["action"])
        self.assertIn("timeout 10 秒", step["action"])
        settings = self.load(self.settings)
        self.assertEqual(settings["hooks"]["UserPromptSubmit"], USER_PROMPT_SUBMIT + [{"hooks": [self.prompt_entry()]}])
        self.assertNotIn(str(PKG), self.prompt_command())  # 指向装好的包
        again = self.install_json("--host", "claude")
        self.assertFalse(self.step(again, "claude-prompt-hook")["changes"])
        self.assertEqual(self.ours(), [self.prompt_entry()])
        self.assertTrue(self.install_json("--check")["ok"])

        stale = "python3 -I /old/pkg/bin/drover rules --hook || true"
        settings["hooks"]["UserPromptSubmit"][-1]["hooks"][0]["command"] = stale
        self.write_json(self.settings, settings)
        self.assertEqual(self.step(self.install_json("--check", rc=1), "claude-prompt-hook")["level"], "fail")
        upd = self.install_json("--host", "claude")
        self.assertIn("更新那一项", self.step(upd, "claude-prompt-hook")["action"])
        self.assertEqual(self.ours(), [self.prompt_entry()])

        settings = self.load(self.settings)
        settings["hooks"]["UserPromptSubmit"] = USER_PROMPT_SUBMIT
        self.write_json(self.settings, settings)
        bad = self.install_json("--check", rc=1)
        self.assertEqual([s["key"] for s, v in zip(bad["steps"], bad["verdicts"]) if v == "fail"],
                         ["claude-prompt-hook"])
        self.install_json("--host", "claude")
        self.assertEqual(len(self.ours()), 1)

        out = self.install_json("--uninstall")
        self.assertTrue(self.step(out, "claude-prompt-hook")["changes"])
        after = self.load(self.settings)
        self.assertEqual((after["hooks"], after["model"]), (original["hooks"], original["model"]))

    def test_uninstall_drops_empty_event(self) -> None:
        """原来没有 UserPromptSubmit：撤完不留空的 UserPromptSubmit"""
        self.write_json(self.settings, {"hooks": {"SessionStart": HERDR_SESSION_START}})
        self.install_json("--host", "claude", *self.ws_args())
        self.assertEqual(len(self.ours()), 1)
        self.install_json("--uninstall")
        self.assertEqual(self.load(self.settings)["hooks"], {"SessionStart": HERDR_SESSION_START})

    def test_hook_command_is_quiet_outside_main_session(self) -> None:
        """照 Claude Code 的做法用 shell 跑 settings 里的命令：不是主会话（没有 main-session.json、session_id 对不上）、
        stdin 不是 JSON 时退出码 0、stdout 为空，一次 herdr 都不调"""
        self.install_json("--host", "claude", *self.ws_args())
        calls_before = len(self.herdr_calls())
        env = {k: v for k, v in self.env.items() if not k.startswith("HERDR_")}
        payload = json.dumps({"session_id": "s1", "cwd": str(self.ws), "hook_event_name": "UserPromptSubmit",
                              "prompt": "看板"})
        for text in (payload, "不是 JSON"):
            p = subprocess.run(["sh", "-c", self.prompt_command()], input=text, env=env, cwd=str(self.ws),
                               capture_output=True, text=True, timeout=60)
            self.assertEqual((p.returncode, p.stdout), (0, ""), p.stderr)
        self.write_json(self.home / ".drover" / "main-session.json", {"session_id": "s-main"})
        p = subprocess.run(["sh", "-c", self.prompt_command()], input=payload, env=env, cwd=str(self.ws),
                           capture_output=True, text=True, timeout=60)
        self.assertEqual((p.returncode, p.stdout), (0, ""), p.stderr)
        self.assertEqual(len(self.herdr_calls()), calls_before)

    def test_codex_host_has_no_prompt_hook(self) -> None:
        """Codex 不装：新 hook 要用户手动信任，信任之前所有 codex 会话（含编排者、worker）启动都卡住"""
        out = self.install_json("--host", "codex", *self.ws_args())
        self.assertFalse([s for s in out["steps"] if s["key"] == "claude-prompt-hook"])
        self.assertFalse((self.codex / "hooks.json").exists())


# ---------------------------------------------------------------- 终端里装完当场引导配对飞书（伪终端）


PAIR_URL = "https://example.invalid/pair?user_code=TEST-0001"
# 假的插件 status 脚本（contract 第 5 节的形状）：飞书配没配看假 herdr 状态文件里的 feishu_paired。
FAKE_STATUS = '''import json
state = json.load(open({state!r}))
print(json.dumps({{"ok": True, "version": "0.8.4", "enabled": True,
                  "channels": {{"selected": ["feishu"], "telegram": {{"paired": False}},
                               "feishu": {{"paired": bool(state.get("feishu_paired")), "replies_supported": True}}}}}}))
'''


class OncallPairingTests(InstallTestBase):
    """在交互终端里带 --oncall 装、插件装好且版本够、飞书没配对：装完问一句 [Y/n]，默认是 → 发起配对、打印链接（有 qrencode
    就画二维码）、等到配上、发 test。已配对一句带过；非交互不问；没选装的不问。用伪终端跑（stdin、stdout 都是终端）。"""

    def setUp(self) -> None:
        super().setUp()
        root = self.fakebin / "plugin-root"  # 假 herdr 装插件时的 plugin_root
        script = self.tmp / "fake_status.py"
        script.write_text(FAKE_STATUS.format(state=str(self.fakebin / "herdr-state.json")))
        self.write(root / "bin" / "run-node.sh", f"#!/bin/bash\nexec '{sys.executable}' '{script}'\n")
        self.write(root / "src" / "actions" / "status.mjs", "// fake\n")
        place_fake(self.fakebin / "qrencode", '#!/bin/sh\necho "[fake-qr] $3"\n')

    def pty_install(self, answers: list, wait: str = "20", oncall: tuple = ("--oncall",)) -> tuple:
        env = dict(self.env, DROVER_PAIR_WAIT=wait, DROVER_PAIR_POLL="0.05", DROVER_PAIR_LOG_WAIT="10")
        return self.pty_run([sys.executable, str(INSTALL), "--host", "claude", *self.ws_args(), *oncall], env, answers)

    def invokes(self) -> list:
        return [c.split()[3] for c in self.herdr_calls() if c.startswith("plugin action invoke")]

    def test_pairs_by_default_then_sends_test(self) -> None:
        self.set_herdr(pair_succeeds=True)
        rc, out, answered = self.pty_install([(b"[Y/n]", "")])
        self.assertEqual((rc, answered), (0, 1), out)
        self.assertIn("现在用飞书扫码配对吗？[Y/n]", out)
        self.assertIn(PAIR_URL, out)                   # 链接：没弹桌面二维码时用它
        self.assertIn("[fake-qr] " + PAIR_URL, out)    # 有 qrencode 就在终端里画
        self.assertIn("Ctrl-C 跳过", out)
        self.assertIn("飞书配对好了", out)
        self.assertIn("飞书里应该收到了", out)
        self.assertEqual(self.invokes(), ["pair-feishu", "test"])
        self.assertNotIn("扫码配对飞书（Mac", out)       # 当场问了，"下一步"里不再重复提示 pair
        self.assertNotIn("telegram", out.lower())

    def test_waits_for_plugin_action_to_finish(self) -> None:
        """真机：插件的配对动作要跑一阵（已配对的机器 20 多秒），herdr 先给 status: running、没有输出的日志条目。
        读链接那一步要等它跑完，不能读到空的就当"没给链接\""""
        self.set_herdr(pair_succeeds=True, action_running_polls=3)
        rc, out, answered = self.pty_install([(b"[Y/n]", "")])
        self.assertEqual((rc, answered), (0, 1), out)
        self.assertIn("发起配对，等插件给出配对链接", out)
        self.assertIn(PAIR_URL, out)
        self.assertNotIn("没读到配对链接", out)
        self.assertIn("飞书配对好了", out)
        self.assertEqual(self.invokes(), ["pair-feishu", "test"])

    def test_already_paired_only_says_so(self) -> None:
        self.set_herdr(feishu_paired=True)
        rc, out, _ = self.pty_install([])
        self.assertEqual(rc, 0, out)
        self.assertNotIn("[Y/n]", out)
        self.assertIn("飞书已配对", out)
        self.assertEqual(self.invokes(), [])

    def test_decline(self) -> None:
        rc, out, answered = self.pty_install([(b"[Y/n]", "n")])
        self.assertEqual((rc, answered), (0, 1), out)
        self.assertIn("先不配", out)
        self.assertIn("drover oncall pair", out)
        self.assertEqual(self.invokes(), [])

    def test_timeout_then_hint(self) -> None:
        rc, out, _ = self.pty_install([(b"[Y/n]", "")], wait="0.3")
        self.assertEqual(rc, 0, out)
        self.assertIn("没等到配对", out)
        self.assertIn("drover oncall pair", out)
        self.assertEqual(self.invokes(), ["pair-feishu"])  # 没配上不发 test

    def test_ctrl_c_skips_waiting(self) -> None:
        rc, out, answered = self.pty_install([(b"[Y/n]", ""), (b"Ctrl-C", signal.SIGINT)], wait="60")
        self.assertEqual((rc, answered), (0, 2), out)
        self.assertIn("跳过了等待", out)
        self.assertIn("drover oncall status", out)
        self.assertEqual(self.invokes(), ["pair-feishu"])

    def test_non_interactive_does_not_ask(self) -> None:
        """agent 帮装（非交互）：不问、不发起配对，只在"下一步"里提示 drover oncall pair（配对由 agent-install.md 第 7 步做）"""
        out = self.install_json("--host", "claude", *self.ws_args(), "--oncall")
        self.assertIn("drover oncall pair", "\n".join(out["next_steps"]))
        self.assertEqual(self.invokes(), [])

    def test_not_chosen_not_asked(self) -> None:
        """终端里新装、没带 --oncall：不装插件、不问配对，"下一步"提示可以加 --oncall"""
        rc, out, _ = self.pty_install([], oncall=())
        self.assertEqual(rc, 0, out)
        self.assertNotIn("[Y/n]", out)
        self.assertIn("运行 python3 ~/.drover/pkg/install.py --oncall", out)
        self.assertEqual(self.plugin_calls(), [])
        self.assertEqual(self.invokes(), [])
        text = self.run_install("--host", "claude").stdout
        self.assertNotIn("[Y/n]", text)
        self.assertEqual(self.invokes(), [])

    def test_old_plugin_not_offered(self) -> None:
        """插件太旧（没有 status 脚本，看不出配没配）：不问，"下一步"里照常提示"""
        (self.fakebin / "plugin-root" / "src" / "actions" / "status.mjs").unlink()
        rc, out, _ = self.pty_install([])
        self.assertEqual(rc, 0, out)
        self.assertNotIn("[Y/n]", out)
        self.assertIn("drover oncall pair", out)
        self.assertEqual(self.invokes(), [])


class RoutingOncallTests(InstallTestBase):
    def test_rendered_block_has_oncall_rules(self) -> None:
        """渲染进 AGENTS.md 的区块里有"飞书消息"一节；Telegram 只在这一节里留一句括号说明（主会话要认得 [Telegram] 前缀），
        别处只写飞书；两种宿主"会话刚开始"都有 main-register"""
        self.install_json("--host", "claude", *self.ws_args())
        text = self.agents.read_text()
        self.assert_block(text)
        block = text[text.index(BEGIN):text.index(END)]
        self.assertIn("## 飞书消息", block)
        self.assertNotIn("飞书 / Telegram", block)
        self.assertIn("`[飞书]`", block)
        feishu = block[block.index("## 飞书消息"):block.index("## 宿主差异")]
        self.assertIn("（插件也支持 Telegram，那边来的消息开头是 `[Telegram] `，同样处理）", feishu)
        self.assertEqual(block.lower().count("telegram"), 2)  # 只有那一句括号说明（Telegram、[Telegram] 各一次）
        self.assertEqual(len([line for line in block.splitlines() if "telegram" in line.lower()]), 1)
        claude_part = block[block.index("### Claude Code"):block.index("### Codex")]
        codex_part = block[block.index("### Codex"):]
        for part in (claude_part, codex_part):
            self.assertIn("~/.drover/bin/drover main-register", part)
        self.assertIn("AskUserQuestion", block)

    def test_rendered_block_has_relay_marker_rules(self) -> None:
        """三种转达（等你决定 / 完成 / 受阻）回复第一行以【转达】开头，写明哪些情况不用它；
        飞书一节不再说"每一轮都推"，改成只推飞书提问的回答、【转达】开头的转达、确认框"""
        self.install_json("--host", "claude", *self.ws_args())
        text = self.agents.read_text()
        block = text[text.index(BEGIN):text.index(END)]
        relay = block[block.index("## 追踪与转达"):block.index("## 派发约定")]
        lines = {name: next(line for line in relay.splitlines() if line.strip().startswith(f"- **{name}**"))
                 for name in ("等你决定", "完成", "受阻")}
        for name, line in lines.items():
            self.assertIn("`【转达】", line, name)
        self.assertIn("**`【转达】` 标记**", relay)
        dont = next(line for line in relay.splitlines() if "不要用这个标记" in line)
        for case in ("没有变化", "`rollup:进行中`", "追踪叫醒", "确认框", "普通问答"):
            self.assertIn(case, dont)
        self.assertIn("回答 `[飞书]` 消息不用加", relay)
        self.assertNotIn("Telegram", relay)
        self.assertIn("接收审批和下达命令", relay)
        feishu = block[block.index("## 飞书消息"):block.index("## 宿主差异")]
        self.assertIn("不是每轮都推", feishu)
        self.assertIn("只有飞书提问的那一轮的回答", feishu)
        self.assertIn("以 `【转达】` 开头的转达", feishu)
        self.assertIn("确认框会推到用户手机", feishu)
        self.assertNotIn("每一轮的回答都会推", block)

    def test_rendered_block_has_self_contained_question_rules(self) -> None:
        """等你决定转达时问题本身要带上判断要用的内容（选项框会盖住前文、飞书只推卡片）；
        清单类改用文字并结束这一轮；不靠 preview；Claude Code 写进 description，Codex 写进 title"""
        self.install_json("--host", "claude", *self.ws_args())
        text = self.agents.read_text()
        block = text[text.index(BEGIN):text.index(END)]
        relay = block[block.index("## 追踪与转达"):block.index("## 派发约定")]
        decide = relay[relay.index("- **等你决定**"):relay.index("- **完成**")]
        for phrase in ("选项框会盖住", "不推", "`preview`", "不用提问工具", "结束这一轮", "答法"):
            self.assertIn(phrase, decide)
        self.assertIn("不超过 4 个", decide)
        claude_part = block[block.index("### Claude Code"):block.index("### Codex")]
        codex_part = block[block.index("### Codex"):]
        claude_ask = next(line for line in claude_part.splitlines() if line.startswith("- 提问"))
        self.assertIn("AskUserQuestion", claude_ask)
        self.assertIn("`description`", claude_ask)
        self.assertIn("`preview`", claude_ask)
        codex_ask = next(line for line in codex_part.splitlines() if line.startswith("- **提问**"))
        self.assertIn("request_user_input_async", codex_ask)
        self.assertIn("`title`", codex_ask)
        # 提完问就结束这一轮（卡片这一轮结束了也能点），收尾只写一行、不加【转达】：同一件事不推两次
        self.assertNotIn("不结束这一轮", codex_part)
        asks = codex_part[codex_part.index("- **提问**"):]
        self.assertIn("提完问就结束这一轮，不用为了让提问挂着在前台等", asks)
        self.assertIn("`已提问：<任务标题> <要定什么>。点卡片，或者直接回文字。`不加 `【转达】`", asks)
        feishu = block[block.index("## 飞书消息"):block.index("## 宿主差异")]
        ask = next(line for line in feishu.splitlines() if "有明确选项的用提问工具" in line)
        self.assertIn("不显示 `preview`", ask)
        self.assertIn("之前的文字也不推", ask)

    def test_rendered_block_has_readable_relay_rules(self) -> None:
        """转达要让用户读一遍就能定：转达前先审有第 6 条（没按那几行写、缺来由、代价没查清的打回，不自己补、
        不自己换成大白话再转）；"等你决定"第 6、7 条过了才转，先讲背景、再说每一项、然后是要定的事、最后才是选项，
        要先讲背景的用文字；用户没看懂时不再弹提问框，先回答他问的那一句、再用文字从头讲"""
        self.install_json("--host", "claude", *self.ws_args())
        text = self.agents.read_text()
        block = text[text.index(BEGIN):text.index(END)]
        relay = block[block.index("## 追踪与转达"):block.index("## 派发约定")]
        review = relay[relay.index("- **转达前先审**"):relay.index("- **等你决定**")]
        sixth = next((line for line in review.splitlines() if line.strip().startswith("6. ")), "")
        for phrase in ("用户读一遍能不能定", "来由 / 是什么 / 你要定的就是 / 选项 / 建议 / 答法", "在产品上是什么",
                       "代价没查清", "打回", "不自己补", "换成大白话再转"):
            self.assertIn(phrase, sixth)
        decide = relay[relay.index("- **等你决定**"):relay.index("- **完成**")]
        head = decide.splitlines()[0]
        steps = ("第 6、7 条过了才转", "先背景", "再说每一项是什么", "你要定的就 N 件事", "最后是选项、建议、答法")
        for step in steps:
            self.assertIn(step, head)
        order = [head.index(step) for step in steps]
        self.assertEqual(order, sorted(order))
        as_text = next(line for line in decide.splitlines() if "不用提问工具" in line)
        self.assertIn("要先讲背景才能选", as_text)
        lost = next((line for line in decide.splitlines() if line.strip().startswith("- **用户没看懂**")), "")
        for phrase in ("不再弹提问框", "先直接回答他问的那一句", "用文字从头讲", "`drover prompt`", "不拿自己的推断讲"):
            self.assertIn(phrase, lost)

    def test_rendered_block_has_ask_less_rules(self) -> None:
        """少问：转达前先审有第 7 条"是不是想复杂了"（没先问做不做就给做法的打回；只问做不做的那件不因没列做法打回）；
        编排者建议另起任务的不直接起、先问用户；和原任务没定的决定是同一件事的不另起"""
        self.install_json("--host", "claude", *self.ws_args())
        text = self.agents.read_text()
        block = text[text.index(BEGIN):text.index(END)]
        relay = block[block.index("## 追踪与转达"):block.index("## 派发约定")]
        review = relay[relay.index("- **转达前先审**"):relay.index("- **等你决定**")]
        self.assertIn("再看第 7 件（是不是想复杂了）", review.splitlines()[0])
        seventh = next((line for line in review.splitlines() if line.strip().startswith("7. ")), "")
        for phrase in ("是不是想复杂了", "没先问做不做", "比问题本身重", "把后面那件也一起问了", "引用了别的任务的决定",
                       "打回", "不自己删选项", "不因为没列做法、没列源头改法打回", "只让它改成做不做",
                       "只是其中一段内容跟着变的不算", "写明是哪一样、要它改成什么", "直接写\"这件先只问做不做\"",
                       "拿不准就看这件不做、用户提的目标还算不算做到"):
            self.assertIn(phrase, seventh)
        split = block[block.index("- **后续还是新需求**"):block.index("- **已有任务的后续**")]
        suggest = next(line for line in split.splitlines() if "建议另起任务" in line)
        for phrase in ("不直接起", "先问用户", "用户说起，才照新需求起", "同一件事", "打回编排者",
                       "那件该先问做不做的，照\"转达前先审\"第 7 条只让它改成做不做"):
            self.assertIn(phrase, suggest)
        self.assertNotIn("读到时同样照新需求起", block)
        fresh = next(line for line in split.splitlines() if line.strip().startswith("- 新需求："))
        for phrase in ("同一件事", "不另起"):
            self.assertIn(phrase, fresh)

    def test_rendered_block_has_schema_change_rules(self) -> None:
        """表结构变更先问：转达前先审有第 8 条（rollup 里提到这个任务的表结构变更，用户没点名、"已定"里也没有的打回，
        不当成进度、部署说明转；问的就是它时四样要写全，缺的打回、不自己补；还在问做不做的那件只提一句的不算）；
        首行写明什么时候看第 8 件，原来的"再看第 7 件"和"第 6、7 条过了才转"都还在"""
        self.install_json("--host", "claude", *self.ws_args())
        text = self.agents.read_text()
        block = text[text.index(BEGIN):text.index(END)]
        relay = block[block.index("## 追踪与转达"):block.index("## 派发约定")]
        review = relay[relay.index("- **转达前先审**"):relay.index("- **等你决定**")]
        lines = review.splitlines()
        for phrase in ("再看第 7 件（是不是想复杂了）", "提到表结构变更的再看第 8 件（问过用户没有）", "前五件都过也要看"):
            self.assertIn(phrase, lines[0])
        eighth = next((line for line in lines if line.strip().startswith("8. ")), "")
        for phrase in ("表结构变更问过没有", "这个任务要做或做了的表结构变更", "新增表，加列、改列、删列，加索引", "写在哪一节都算",
                       "\"部署后会自动多一张表\"这种顺带一句也算", "用户原话点名要的", "\"已定\"里有用户定它的那一件", "否则打回",
                       "写成一件决定来问", "dispatch.md 核心原则\"表结构变更先问用户\"", "不当成进度、部署说明转给用户",
                       "为什么要改、不改会怎样、改了存什么、有没有不改表的做法（没有的写了为什么）", "缺的打回，不自己补",
                       "还在问做不做的那件只提到最省的做法要加表的不算（第 7 条）"):
            self.assertIn(phrase, eighth)
        # 排在第 7 条之后、"任何一条不过"之前：不过照样是"不转给用户，打回编排者"
        at = {key: next(i for i, line in enumerate(lines) if line.strip().startswith(key))
              for key in ("7. ", "8. ", "- 任何一条不过")}
        self.assertLess(at["7. "], at["8. "])
        self.assertLess(at["8. "], at["- 任何一条不过"])
        why = next(line for line in lines if line.strip().startswith("- 原因："))
        self.assertIn("没问过的新表要到请用户部署时才顺带出现", why)
        decide = relay[relay.index("- **等你决定**"):relay.index("- **完成**")]
        self.assertIn("第 6、7 条过了才转", decide.splitlines()[0])

    def test_rendered_block_has_final_report_rules(self) -> None:
        """最终汇报固定带两行：转达前先审第 5 条看"完成"的结论里有没有"对外接口变更""数据库变更"（没有的写着"无"），
        缺一行打回、不自己补，原来只看"验证"那几句还在；"完成"、任务收尾、几个任务一起收尾三处列的内容都补上了这两项"""
        self.install_json("--host", "claude", *self.ws_args())
        text = self.agents.read_text()
        block = text[text.index(BEGIN):text.index(END)]
        relay = block[block.index("## 追踪与转达"):block.index("## 派发约定")]
        review = relay[relay.index("- **转达前先审**"):relay.index("- **等你决定**")]
        fifth = next((line for line in review.splitlines() if line.strip().startswith("5. ")), "")
        for phrase in ("状态是完成的，\"结论\"里还要有\"对外接口变更\"\"数据库变更\"两行（没有的写着\"无\"），缺一行就打回，不自己补",
                       "\"验证\"每条都有结果和存档路径", "只看 rollup 这几行，不打开存档和别的文件",
                       "没有\"验证\"、只写一句\"测试通过\"的也算不过"):
            self.assertIn(phrase, fifth)
        rows = {key: next((line for line in relay.splitlines() if line.strip().startswith(key)), "")
                for key in ("- **完成**", "- **任务收尾**", "- 用户一次让几个任务收尾")}
        self.assertIn("精简版的收尾汇总（提交、对外接口变更、数据库变更、配置、上线、清理）", rows["- **完成**"])
        self.assertIn("变更、提交、对外接口变更、数据库变更、配置、上线）", rows["- **任务收尾**"])
        for phrase in ("提交、对外接口变更、数据库变更、配置、上线几行合成一份总表",
                       "对外接口变更（接口、变更、调用方要不要改、来源任务）；数据库变更；配置变更（"):
            self.assertIn(phrase, rows["- 用户一次让几个任务收尾"])

    def rendered_block(self, host: str) -> str:
        """装一遍这个宿主，取渲染进 AGENTS.md 的 drover 区块；先删掉上一次装出来的 AGENTS.md，区块一定是这次渲染的。"""
        self.agents.unlink(missing_ok=True)
        self.install_json("--host", host, *self.ws_args())
        text = self.agents.read_text()
        return text[text.index(BEGIN):text.index(END)]

    def test_rendered_block_relays_as_is_same_for_both_hosts(self) -> None:
        """转达回到"原样转"：完成 / 受阻 / 等你决定第一行是带任务名的抬头【转达】<任务标题>：<状态>，<摘要>（三样照抄
        rollup 的标题、状态、摘要），完成 / 受阻下一行起原样转结论（目标那行原样保留），收尾的完成用同一个抬头、精简版原样转，
        几个一起收尾的总表、建议另起任务各有固定的第一行，提问工具的问题正文开头写任务标题；转给编排者的答复、补充、
        打回先写成任务目录下的文件再 --file；e179ffd 删掉的几条都在
        （指代按刚转的那条对上名字、只转原话和方向、回执带来由、嫌复杂时原话转、warning 时告诉编排者答的是旧版、
        提问工具转时其他待办附在问题正文末尾、"53 分钟里 7 条决定"、发过全文没答的只留一行）；prompt 送达后照返回里的
        待处理清单接着处理下一个任务；没有核对转达那一层（relay、digest、purpose、transcript、agent_session、本地队列）
        和完成的固定字段模板；Claude、Codex 两种宿主渲染出的区块一样"""
        blocks = {host: self.rendered_block(host) for host in ("claude", "codex")}
        self.assertEqual(blocks["claude"], blocks["codex"])
        header = "`【转达】<任务标题>：<状态>，<摘要>`"
        for host, rendered in blocks.items():  # 两种宿主各自渲染出来都是新抬头、都写成文件再 --file
            for phrase in (header, "`【转达】收尾总表：<标题1>、<标题2>…`", "`【转达】<任务标题>：建议另起任务`",
                           "开头写 `<任务标题>：等你决定，<决定名>`，两种宿主一样", "`已提问：<任务标题> <要定什么>。",
                           "一律先写成 `~/.drover/<slug>/` 下的文件", "`drover prompt --name <编排者名> --file <文件>`"):
                self.assertIn(phrase, rendered, host)
            for old in ("`【转达】目标：", "<任务>等你决定：", "`已提问：<任务> ", "Codex 没有短标签", "--file/--text"):
                self.assertNotIn(old, rendered, host)
        block = blocks["codex"]
        relay = block[block.index("## 追踪与转达"):block.index("## 派发约定")]
        rows = {key: next((line for line in relay.splitlines() if line.strip().startswith(key)), "")
                for key in ("- **等你决定**", "- **完成**", "- **受阻**", "- 用户答复后", "- 任何一条不过",
                            "- **一次只发一个任务的决定**", "- **末尾附上其他在等你的**", "- **`【转达】` 标记**")}
        self.assertIn(f"回复第一行是 {header}", rows["- **等你决定**"])
        for phrase in (f"回复第一行是 {header}，下一行起原样转\"结论\"（从\"目标：…\"那行起，目标那行原样保留",
                       "收尾的\"完成\"同样用这个抬头（状态就是\"完成\"），结论就是精简版的收尾汇总", "同样原样转"):
            self.assertIn(phrase, rows["- **完成**"])
        self.assertIn(f"把原因和编排者的建议转给用户，第一行同样是 {header}，下一行起原样转\"结论\"", rows["- **受阻**"])
        for phrase in ("照抄这个任务 rollup 的\"标题：\"\"状态：\"\"摘要：\"三行", "没有\"摘要：\"就不带\"，<摘要>\"",
                       "没有\"标题：\"就用看板\"任务\"列显示的名字", "只看正文认不出是哪个任务",
                       "herdr-oncall src/lib/roles.mjs:319-321", "后面带任务名照样推"):
            self.assertIn(phrase, rows["- **`【转达】` 标记**"])
        self.assertIn("写成 `~/.drover/<slug>/reject-<N>.md`", rows["- 任何一条不过"])
        for phrase in ("写成 `~/.drover/<slug>/answer-<N>.md`",
                       "按你刚转给他的那一条对上名字再转；对不上就问用户一句，不猜（出过用户回\"第2件, 选A\"",
                       "只转原话和方向，不替编排者补替代做法", "给用户的回执里第一次提到的事，和别的转达一样带来由",
                       "嫌复杂时也一样：原话转给编排者，等它的 rollup，不自己拟选项弹提问框",
                       "告诉编排者刚才那句答的是旧版、先别按它做", "返回里的 `pending`", "不只盯刚发的这个"):
            self.assertIn(phrase, rows["- 用户答复后"])
        for phrase in ("轮到的那份以前发过全文、用户没答就跳走了的，只留一行", "53 分钟里 7 条决定转达约 1.4 万字",
                       "其余的先不读，watch 10 分钟后会再报"):
            self.assertIn(phrase, rows["- **一次只发一个任务的决定**"])
        self.assertIn("用提问工具转\"等你决定\"时，附在问题正文的末尾", rows["- **末尾附上其他在等你的**"])
        for gone in ("relay", "digest", "--purpose", "transcript", "agent_session", "queued", "本地队列",
                     "**已读和转达分开**", "**转达关联**", "**中断和版本**", "**并发轮次**", "**转达后的全局回执**",
                     "**主会话实际顺序**", "字段顺序固定", "结果汇总顺序"):
            self.assertNotIn(gone, block)

    def test_rendered_block_wrapup_tab_closed_by_drover(self) -> None:
        """收尾后编排者的 tab 由 drover 在主会话读到收尾的"完成"时关（两种宿主一样），主会话不再 herdr tab close，
        看 drover rollup 输出的第一行：tab 没记的告诉用户自己关、herdr 关失败的再读时再试；"未清理""留 …"的不关；
        换编排者关旧 tab 那步照旧；Codex 说"等着"时不 sleep、不循环跑 board --json"""
        block = self.rendered_block("claude")
        relay = block[block.index("## 追踪与转达"):block.index("## 派发约定")]
        wrap = next(line for line in relay.splitlines() if line.startswith("- **任务收尾**"))
        for phrase in ("编排者所在的 tab 不用你关", "drover 自动关", "看输出的第一行", "tab 没记的要用户自己关",
                       "herdr 关失败的，之后再读这份 rollup 时 drover 会再试",
                       "写\"未清理\"（用户只要汇总）、收尾行写了\"留 …\"的不关"):
            self.assertIn(phrase, wrap)
        marker = next(line for line in relay.splitlines() if "**`【转达】` 标记**" in line)
        self.assertNotIn("关 tab", marker)
        swap = next(line for line in relay.splitlines() if line.strip().startswith("- **需要换编排者**"))
        self.assertIn("herdr tab close <记下的 tab_id>", swap)
        self.assertEqual(block.count("herdr tab close"), 1)  # 只剩换编排者关旧 tab 那一处
        codex_part = block[block.index("### Codex"):]
        wait = next(line for line in codex_part.splitlines() if line.strip().startswith("- 用户说\"等着\""))
        for phrase in ("不用在前台等", "不 sleep", "不循环跑 `board --json`"):
            self.assertIn(phrase, wait)

    def test_rendered_block_has_named_decision_rules(self) -> None:
        """好认：决定和选项都用 rollup 里的名字叫（第 6 条：没有名字、拿字母或"第几件"当称呼的算没写）；
        "你要定的就 N 件事"带名字，提问框的短标签用决定名；答复转给编排者时带决定名和选项名，指代对不上就问用户"""
        self.install_json("--host", "claude", *self.ws_args())
        text = self.agents.read_text()
        block = text[text.index(BEGIN):text.index(END)]
        relay = block[block.index("## 追踪与转达"):block.index("## 派发约定")]
        review = relay[relay.index("- **转达前先审**"):relay.index("- **等你决定**")]
        sixth = next((line for line in review.splitlines() if line.strip().startswith("6. ")), "")
        for phrase in ("每件决定第一行是它的名字", "不超过 8 个字", "每个选项以选项名开头", "拿字母", "\"第几件\"当称呼",
                       "不自己起名字"):
            self.assertIn(phrase, sixth)
        decide = relay[relay.index("- **等你决定**"):relay.index("- **完成**")]
        head = decide.splitlines()[0]
        for phrase in ("用 rollup 里的名字叫", "不用字母，不给它们编号，不说\"第几件\"", "你要定的就 N 件事：<这几件的名字>"):
            self.assertIn(phrase, head)
        ask = next(line for line in decide.splitlines() if "用提问工具（见" in line)
        for phrase in ("短标签用决定名", "选项用选项名"):
            self.assertIn(phrase, ask)
        answered = next(line for line in decide.splitlines() if line.strip().startswith("- 用户答复后"))
        for phrase in ("答的是哪件决定、选了哪个选项", "对不上就问用户一句，不猜"):
            self.assertIn(phrase, answered)

    def test_rendered_block_has_one_task_at_a_time_rules(self) -> None:
        """不挤：一次只发一个任务的决定（别的排着、只留一行"另有"，答完或说"下一个"再发；完成、受阻不排队）；
        改版只讲增量（没变的只留名字，说"重新发"才完整发）；批非破坏性的确认框、没写进 rollup 的初步发现不出文字"""
        self.install_json("--host", "claude", *self.ws_args())
        text = self.agents.read_text()
        block = text[text.index(BEGIN):text.index(END)]
        relay = block[block.index("## 追踪与转达"):block.index("## 派发约定")]
        decide = relay[relay.index("- **等你决定**"):relay.index("- **完成**")]
        self.assertIn("一次只转一个任务的", decide.splitlines()[0])
        queue = next(line for line in decide.splitlines() if line.strip().startswith("- **一次只发一个任务的决定**"))
        for phrase in ("【转达】另有：<任务标题>也有 N 件等你定", "\"下一个\"", "按到的先后发下一份", "一条转达只转一个任务的决定",
                       "完成、受阻不排队", "看板\"等你\"那组", "不猜着重发",
                       "按\"受阻 → 等你决定 → 完成\"的顺序，这一轮只转最靠前的那一类",
                       "有受阻的只转受阻的，没有受阻、有\"等你决定\"的只转决定", "其余的先不读"):
            self.assertIn(phrase, queue)
        self.assertNotIn("这一轮只转决定，完成、受阻的先不读", queue)
        delta = next(line for line in decide.splitlines() if line.strip().startswith("- **改版只讲增量**"))
        for phrase in ("先一行已定的", "内容没变", "上次转给用户的那一版", "\"重新发\""):
            self.assertIn(phrase, delta)
        marker = next(line for line in relay.splitlines() if "**`【转达】` 标记**" in line)
        self.assertNotIn("几个任务一起转达时", marker)
        self.assertIn("\"等你决定\"不和别的任务一起转", marker)
        pending = next(line for line in relay.splitlines() if "**末尾附上其他在等你的**" in line)
        self.assertIn("几个完成一起转时", pending)
        for phrase in ("这一条转的是\"等你决定\"，写\"排着的答完这个我发，想先看哪个说一声\"",
                       "转的是受阻、完成，写\"排着的稍后发，想先看哪个说一声\""):
            self.assertIn(phrase, pending)
        confirm = next(line for line in relay.splitlines() if line.startswith("- **编排者卡在确认框上**"))
        self.assertIn("不向用户出文字", confirm)
        stalled = next(line for line in relay.splitlines() if line.strip().startswith("- **进行中**"))
        self.assertIn("初步发现不转给用户", stalled)
        idle = next(line for line in relay.splitlines() if "只有 `EVENT timeout`" in line)
        self.assertIn("非破坏性的确认框", idle)

    def test_rendered_block_has_board_rules(self) -> None:
        """主会话用 watch --main 追踪（Claude Code 放后台 Bash，Monitor 是退路），rollup 用 drover rollup 读，
        转达末尾附 board --pending，会话开始开看板分屏，问进度 / 飞书"看板"回 drover board，Codex 只在会话刚开始和接上时跑 board --json（之后的消息不先查）；
        不再让主会话自己比 rollup_mtime"""
        self.install_json("--host", "claude", *self.ws_args())
        text = self.agents.read_text()
        block = text[text.index(BEGIN):text.index(END)]
        relay = block[block.index("## 追踪与转达"):block.index("## 派发约定")]
        for event in ("`rollup:<状态>`", "`blocked`", "`api-error`", "`gone`", "`stalled(Nm)`", "`herdr unreachable`"):
            self.assertIn(f"  - {event}", relay)
        idle = next(line for line in relay.splitlines() if "只有 `EVENT timeout`" in line)
        self.assertIn("不输出文字", idle)
        self.assertIn("~/.drover/bin/drover rollup --name <编排者名>", relay)
        self.assertIn("`--slug <slug>`", relay)  # 从看板出发、手里是 slug 的用 --slug
        self.assertNotIn("board --json` 的 `name` / `slug`", relay)  # EVENT 行带编排者名，直接 --name，不用再对照
        self.assertIn("~/.drover/bin/drover board --pending --except <slug>", relay)
        self.assertNotIn("rollup_mtime` 比", block)
        self.assertNotIn("按文件修改时间判断", block)
        feishu = block[block.index("## 飞书消息"):block.index("## 宿主差异")]
        self.assertIn("\"看板\"", feishu)
        claude_part = block[block.index("### Claude Code"):block.index("### Codex")]
        codex_part = block[block.index("### Codex"):]
        self.assertIn("~/.drover/bin/drover board --tab", claude_part)
        self.assertIn("~/.drover/bin/drover board --tab", codex_part)
        self.assertNotIn("board --pane", block)  # 看板挪进同级 tab，会话开始不再开下方分屏
        self.assertIn("`run_in_background` 跑 `~/.drover/bin/drover watch --main --until-event`", claude_part)
        self.assertIn("Monitor 跑 `~/.drover/bin/drover watch --main`", claude_part)
        self.assertIn("~/.drover/bin/drover board --json", codex_part)
        self.assertIn("watch --main --until-event --timeout 600", codex_part)
        # Codex 的追踪挂在后台（watch --main --wake）：只在这个会话还没接上过（第一条消息、拿不准）、看板送来"接上"时
        # 跑 board --json，接上过之后的消息和追踪送来的事件都不先查；每条消息先查只留在退路里
        track = codex_part[codex_part.index("- **追踪**"):codex_part.index("- **提问**")]
        normal, retreat = track[:track.index("  - 退路")], track[track.index("  - 退路"):]
        for phrase in ("先分清这个会话里\"接上\"过没有", "  - 接上（这个会话里还没做过这一步时，处理任何消息之前先做）",
                       "会话刚开始的第一条消息（新开，或者 `/new`、`/clear` 之后）一定没做过",
                       "`drover.wake`：是 `running` 就是追踪挂着", "跑 `~/.drover/bin/drover watch --main --wake`",
                       "  - 接上过之后的消息（用户在终端里说的、`[飞书]` 开头的）：直接处理这条消息，不先跑 `board --json`",
                       "直接把里面每个 `EVENT …` 按上面\"追踪与转达\"逐行处理，不先跑 `board --json`",
                       "  - `[看板] 接上`：追踪断了的信号", "  - 拿不准接上过没有"):
            self.assertIn(phrase, normal)
        self.assertNotIn("每次收到消息", normal)
        self.assertIn("每次收到消息（用户在终端里说的、`[飞书]` 或 `[看板]` 开头的都算），都先把\"接上\"那一步做一遍", retreat)
        self.assertIn("`drover.wake` 还是 `missing` 就再试一次挂追踪", retreat)

    def test_rendered_block_has_one_click_wrapup_rules(self) -> None:
        """一键收尾的口令（全部收尾 / 收尾 <slug>；看板发来的 [看板] 全部收尾：… / [看板] 收尾：…）从
        board --json 的 wrapup_ready 取名单，看板发来的以消息里的 slug 为准再核对，不在里面的说原因（wrapup_reason），
        逐个 drover prompt 带用户原话，全部完成后照"几个都收尾"合总表；[看板] 开头的消息等同用户本人；终端里问进度跑
        drover board（Markdown 表格），飞书"看板"跑 drover board --plain；不再提"要主会话处理"那组"""
        self.install_json("--host", "claude", *self.ws_args())
        text = self.agents.read_text()
        block = text[text.index(BEGIN):text.index(END)]
        relay = block[block.index("## 追踪与转达"):block.index("## 派发约定")]
        wrap = relay[relay.index("**一键收尾**"):]
        for phrase in ("全部收尾", "收尾 <slug>", "`[看板] 全部收尾：<slug1>、<slug2>`", "`[看板] 收尾：<slug>`",
                       "~/.drover/bin/drover board --json", "`wrapup_ready`", "以消息里写的 slug 为准", "核对",
                       "`wrapup_reason`", "drover prompt --name <编排者名> --file <文件>", "用户原话", "几个都收尾",
                       "`【转达】收尾总表：<标题1>、<标题2>…`"):
            self.assertIn(phrase, wrap)
        feishu = block[block.index("## 飞书消息"):block.index("## 宿主差异")]
        # [看板] 开头的有三种来源：只有收尾那种是用户本人点的，接上、追踪事件不是用户的话
        self.assertIn("以 `[看板] ` 开头的消息都是 herdr-oncall 代为送进主会话的", feishu)
        self.assertIn("`[看板] 收尾：<slug>` / `[看板] 全部收尾：…`：用户本人在看板 tab 里点", feishu)
        self.assertIn("`[看板] 接上`：看板自己送的，不是用户的话", feishu)
        self.assertIn("`[看板] 追踪事件（…）：EVENT …`：Codex 主会话挂在后台的追踪送的，不是用户的话", feishu)
        self.assertIn("~/.drover/bin/drover board --plain", feishu)
        progress = next(line for line in relay.splitlines() if line.startswith("- 用户问进度时"))
        self.assertIn("`~/.drover/bin/drover board`", progress)
        self.assertNotIn("--plain", progress)
        self.assertNotIn('"要主会话处理"那组', block)
        claude_part = block[block.index("### Claude Code"):block.index("### Codex")]
        self.assertIn("\"主会话在处理：\"那一行", claude_part)

    def test_rendered_block_says_no_grep_on_watch(self) -> None:
        """Claude Code shell 里的 grep 是内置 ugrep，`--line-buffered -v` 扣住最新一行，
        编排者的 blocked 晚 10 分钟才到主会话；Claude Code 的追踪规则要写明盯 watch 不接 grep、要过滤只用 /usr/bin/grep"""
        self.install_json("--host", "claude", *self.ws_args())
        text = self.agents.read_text()
        block = text[text.index(BEGIN):text.index(END)]
        claude_part = block[block.index("### Claude Code"):block.index("### Codex")]
        rule = next(line for line in claude_part.splitlines() if "不要接 grep" in line)
        self.assertIn("内置的 ugrep", rule)
        self.assertIn("`/usr/bin/grep --line-buffered`", rule)

    def test_rendered_block_has_auto_update_rules(self) -> None:
        """全自动更新：watch --main 报 drover updated 时主会话跑 drover rules 读入新规则、不用 /clear；
        被挡住、连不上各给用户一行；Codex 追踪挂着时靠它送来的 drover updated，跑 board --json 时看 drover 字段；"更新 drover"不再提醒 /clear"""
        self.install_json("--host", "claude", *self.ws_args())
        text = self.agents.read_text()
        block = text[text.index(BEGIN):text.index(END)]
        relay = block[block.index("## 追踪与转达"):block.index("## 派发约定")]
        self.assertIn("`drover updated(<a>..<b>)`", relay)
        self.assertIn("~/.drover/bin/drover rules", relay)
        self.assertIn("`drover update-blocked`", relay)
        self.assertIn("`drover update-unreachable(24h)`", relay)
        update_line = next(line for line in block.splitlines() if "用户说\"更新 drover\"" in line)
        self.assertIn("~/.drover/bin/drover rules", update_line)
        self.assertIn("\"auto_update\": false", update_line)
        self.assertNotIn("提醒用户 `/clear`", update_line)
        codex_part = block[block.index("### Codex"):]
        self.assertIn("`drover.rules_changed`", codex_part)
        self.assertIn("`drover.auto_update.announced`", codex_part)
        # 追踪挂着时不再每条消息看这两个字段：新规则靠追踪送来的 drover updated 事件
        self.assertIn("自动更新后的新规则也是这样进来的：它送来 `EVENT drover updated(…) rules`", codex_part)

    def test_rendered_block_has_session_restart_rules(self) -> None:
        """Claude Code /clear 之后旧的后台 watch 报 drover session-restarted 叫醒新对话，照"会话刚开始"接上、不等用户；
        UserPromptSubmit hook 送进来的规则改动以它为准；Codex /new 之后等用户第一条消息，看板补登记 drover 名字"""
        self.install_json("--host", "claude", *self.ws_args())
        text = self.agents.read_text()
        block = text[text.index(BEGIN):text.index(END)]
        relay = block[block.index("## 追踪与转达"):block.index("## 派发约定")]
        restarted = next(line for line in relay.splitlines() if "`drover session-restarted`" in line)
        self.assertIn("会话刚开始", restarted)
        self.assertIn("不等用户先发消息", restarted)
        claude_part = block[block.index("### Claude Code"):block.index("### Codex")]
        self.assertIn("`drover session-restarted` 叫醒你", claude_part)
        self.assertIn("UserPromptSubmit hook", claude_part)
        codex_part = block[block.index("### Codex"):]
        self.assertIn("`/new` 之后", codex_part)
        self.assertIn("看板会补登记", codex_part)

    def test_rendered_block_has_hook_board_tab_and_watch_reminder(self) -> None:
        """Claude Code："会话刚开始"的 board --tab 写明 SessionStart hook 登记成功后已经在后台开过、这一步是兜底；
        UserPromptSubmit hook 送进来的"主会话的追踪没在跑"提醒，写明先用后台 Bash 挂上再处理这条消息；Codex 没有 hook，
        开看板 tab 还是它自己那一步"""
        self.install_json("--host", "claude", *self.ws_args())
        text = self.agents.read_text()
        block = text[text.index(BEGIN):text.index(END)]
        claude_part = block[block.index("### Claude Code"):block.index("### Codex")]
        board = next(line for line in claude_part.splitlines() if "跑 `~/.drover/bin/drover board --tab`" in line)
        for phrase in ("SessionStart hook 登记成功后已经在后台开过看板 tab", "这一步是兜底", "`reused: true`"):
            self.assertIn(phrase, board)
        reminder = next(line for line in claude_part.splitlines() if "\"主会话的追踪没在跑\"" in line)
        for phrase in ("UserPromptSubmit hook", "不是用户的话", "用后台 Bash 挂上，再处理这条消息", "始终只挂一个"):
            self.assertIn(phrase, reminder)
        codex_part = block[block.index("### Codex"):]
        self.assertIn("Codex 没有 hook 替你开，这一步就是开的时机", codex_part)


class RoutingHostKindTests(InstallTestBase):
    def test_rendered_block_follows_main_session_host(self) -> None:
        """编排者和 worker 默认跟主会话的宿主（主会话是 Codex 时派出的仍是 Claude Code）：第 4 步和"派发约定"都写明，
        不再有"编排者默认跑在 claude 里"；派发新任务照旧带 --request-file；续做旧任务（已有任务的后续、gone、需要换编排者）
        由 drover 自动沿用原来的宿主和 request.md，不再要求显式传 --kind"""
        self.install_json("--host", "claude", *self.ws_args())
        text = self.agents.read_text()
        block = text[text.index(BEGIN):text.index(END)]
        self.assertNotIn("编排者默认跑在 claude 里", block)
        self.assertNotIn("默认都用 claude", block)
        start = next(line for line in block.splitlines() if line.strip().startswith("4. 启动："))
        self.assertIn("[--kind claude|codex]", start)
        self.assertIn("--request-file ~/.drover/<slug>/request.md", start)
        self.assertIn("编排者默认和主会话同一个宿主", start)
        conventions = block[block.index("## 派发约定"):block.index("## 飞书消息")]
        self.assertIn("编排者和 worker 默认跟主会话的宿主", conventions)
        resume = next(line for line in block.splitlines() if line.startswith("- **已有任务的后续**"))
        self.assertIn("drover 自动沿用这个任务原来的宿主和 request.md，不用再传 `--kind`、`--request-file`", resume)
        for key in ("- `gone`", "- **需要换编排者**"):
            row = next(line for line in block.splitlines() if line.strip().startswith(key))
            self.assertIn("drover 自动沿用", row)
        self.assertNotIn("显式传", block)


# ---- 验收工具（crapper、dryer）：假 python、假 uv，工具源是本地仓库，不联网

QUALITY_TOOL_NAMES = ("crapper", "dryer")
PYTHON_NAMES = ("python3.14", "python3.13", "python3.12", "python3.11", "python3")
# 假 python：版本是同目录 python-version.txt 写的；-m venv <目录> 建一个假 .venv（bin/python 是同目录 venv-python 的副本）。
# 同目录有 no-venv 这个文件时照没装 python3-venv 的 Ubuntu：import ensurepip 的探针退出码 1，-m venv 打印那段报错、退出码 1。
NO_VENV_ERROR = """The virtual environment was not created successfully because ensurepip is not
available.  On Debian/Ubuntu systems, you need to install the python3-venv
package using the following command.

    apt install python3.12-venv

You may need to use sudo with that command.  After installing the python3-venv
package, recreate your virtual environment.

Failing command: /tmp/x/.venv/bin/python3.12
"""
FAKE_PYTHON = '''#!{python}
import shutil, sys
from pathlib import Path
HERE = Path(__file__).resolve().parent
args = sys.argv[1:]
no_venv = (HERE / "no-venv").exists()
if args[:1] == ["-c"] and "ensurepip" in args[1]:
    sys.exit(1 if no_venv else 0)
elif args[:1] == ["-c"]:
    print((HERE / "python-version.txt").read_text().strip())
elif args[:2] == ["-m", "venv"] and no_venv:
    print({no_venv_error!r})
    sys.exit(1)
elif args[:2] == ["-m", "venv"]:
    (Path(args[2]) / "bin").mkdir(parents=True)
    shutil.copy2(HERE / "venv-python", Path(args[2]) / "bin" / "python")
else:
    sys.exit(2)
'''.replace("{no_venv_error!r}", repr(NO_VENV_ERROR))
# 两个工具的依赖锁（install.py 的 QUALITY_TOOLS_DEPS），和按锁装时 pip install 的命令
TOOLS_LOCK = {"tree-sitter": "0.26.1", "tree-sitter-language-pack": "1.25.2"}
LOCKED_REQS = " ".join(f"{n}=={v}" for n, v in TOOLS_LOCK.items())
# 没有 uv 时装 drover 私有的那份：钉版本的官方安装脚本（install.py 的 UV_INSTALL_CMD）
UV_PINNED_INSTALL = "curl -LsSf https://astral.sh/uv/0.11.16/install.sh | sh"
# 假 .venv 里的 python。装了什么记在 .venv/installed.json：pip install 按参数写（-e 的目录名当工具名、版本 0.1.0，包==版本照写），
# 版本探针（-c 里带 importlib 的那段）照它回。分析样例照真的来：crapper 是 -c 里带 functions_in_file 的那段，dryer 是
# -m dryer --root <目录>；装着的 tree-sitter-language-pack 是 2.x（没有 download）或设了 FAKE_ANALYZE_FAIL 时报 ImportError、
# 退出码 1（FAKE_ANALYZE_FAIL=download 时报语法包下载超时的 DownloadError），否则 crapper 打印函数和圈复杂度，dryer 往
# <目录>/.metrics/dry.edn 写一对重复。pip install 在设了 FAKE_PIP_FAIL 时
# 失败（值是 1 打印一行报错，别的值原样打印）。调用记进工具目录的 venv-calls.log：-c 的代码不记，只记是哪种探针；分析样例记
# 语法包目录（TREE_SITTER_LANGUAGE_PACK_CACHE_DIR）。
FAKE_VENV_PYTHON = '''#!{python}
import json, os, sys
from pathlib import Path
VENV = Path(__file__).parent.parent
INSTALLED = VENV / "installed.json"
args = [a for a in sys.argv[1:] if a != "-I"]


def log(line):
    with (VENV.parent / "venv-calls.log").open("a") as f:
        f.write(line + "\\n")


def installed():
    return json.loads(INSTALLED.read_text()) if INSTALLED.exists() else {}


def analyze(tool):
    log("analyze " + tool + " grammars=" + os.environ.get("TREE_SITTER_LANGUAGE_PACK_CACHE_DIR", ""))
    if os.environ.get("FAKE_ANALYZE_FAIL") == "download":
        print("Traceback (most recent call last):")
        print("tree_sitter_language_pack.DownloadError: Download error: Failed to read download body: timeout: global")
        sys.exit(1)
    if (installed().get("tree-sitter-language-pack") or "").startswith("2.") or os.environ.get("FAKE_ANALYZE_FAIL"):
        print("Traceback (most recent call last):")
        print("ImportError: cannot import name 'download' from 'tree_sitter_language_pack'")
        sys.exit(1)


if args[:3] == ["-m", "pip", "install"]:
    log(" ".join(args))
    fail = os.environ.get("FAKE_PIP_FAIL")
    if fail:
        print("ERROR: No matching distribution found for setuptools>=68" if fail == "1" else fail)
        sys.exit(1)
    pins = dict(a.split("==", 1) for a in args if "==" in a)
    INSTALLED.write_text(json.dumps({Path(args[args.index("-e") + 1]).name: "0.1.0", **pins}))
elif args[:3] == ["-m", "pip", "check"]:
    log(" ".join(args))
    print("No broken requirements found.")
elif args[:1] == ["-c"] and "importlib" in args[1]:
    log("versions " + " ".join(args[2:]))
    have = installed()
    print(json.dumps({n: have.get(n) for n in args[2:]}))
elif args[:1] == ["-c"] and "functions_in_file" in args[1]:
    analyze("crapper")
    print(json.dumps([["total_price", 3], ["total_weight", 3]]))
elif args[:2] == ["-m", "dryer"]:
    analyze("dryer")
    metrics = Path(args[args.index("--root") + 1]) / ".metrics"
    metrics.mkdir(parents=True, exist_ok=True)
    (metrics / "dry.edn").write_text('{:candidates [\\n {:score 1.0\\n  :language "python"}\\n]}\\n')
else:
    sys.exit(2)
'''
# 假 uv：python find 找 $UV_PYTHON_INSTALL_DIR/cpython-fake/bin/python3.12（没有退出码 2）；python install 把 $FAKE_PY_SRC 里的
# 假 python 放进 --install-dir（版本 3.12）。调用记进 $FAKE_UV_LOG。
FAKE_UV = '''#!{python}
import os, shutil, sys
from pathlib import Path
args = sys.argv[1:]
with open(os.environ["FAKE_UV_LOG"], "a") as f:
    f.write(" ".join(args) + " | UV_PYTHON_INSTALL_DIR=" + os.environ.get("UV_PYTHON_INSTALL_DIR", "") + "\\n")
if args[:2] == ["python", "find"]:
    exe = Path(os.environ.get("UV_PYTHON_INSTALL_DIR", "/nonexistent")) / "cpython-fake" / "bin" / "python3.12"
    if not exe.exists():
        print("error: No interpreter found", file=sys.stderr)
        sys.exit(2)
    print(exe)
elif args[:2] == ["python", "install"]:
    d = Path(args[args.index("--install-dir") + 1]) / "cpython-fake" / "bin"
    d.mkdir(parents=True)
    src = Path(os.environ["FAKE_PY_SRC"])
    shutil.copy2(src / "python3.11", d / "python3.12")
    shutil.copy2(src / "venv-python", d / "venv-python")
    (d / "python-version.txt").write_text("3.12\\n")
else:
    sys.exit(2)
'''


class QualityToolsTests(InstallTestBase):
    """验收工具默认装进 ~/.drover/tools：按锁的依赖版本装、装完真分析一段样例（分析不了算没装上）、已装的依赖版本不对判为要重装、
    装失败只记警告（install 退出码不变）、卸载删掉、--check 只提示、开关关掉不装；本机没有 Python 3.11+ 时装一份 drover 私有的
    uv（钉版本）、再用它装 Python。"""

    def setUp(self) -> None:
        super().setUp()
        self.env.pop(QUALITY_SWITCH_ENV)
        self.tools = self.state_home / "tools"
        # PATH 最前面放假的 python3.14 … python3（盖住机器上真的），版本由 set_python 定。
        self.pybin = self.tmp / "pybin"
        self.pybin.mkdir()
        for name in PYTHON_NAMES:
            place_fake(self.pybin / name, FAKE_PYTHON.replace("{python}", sys.executable))
        place_fake(self.pybin / "venv-python", FAKE_VENV_PYTHON.replace("{python}", sys.executable))
        self.set_python("3.11")
        self.env["PATH"] = f"{self.pybin}{os.pathsep}{self.env['PATH']}"
        # 工具源：本地仓库，钉的提交是它们的 HEAD
        self.pins = {}
        git_env = {**self.env, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
                   "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid"}
        for name in QUALITY_TOOL_NAMES:
            repo = self.tmp / "tool-src" / name
            self.write(repo / "pyproject.toml", f'[project]\nname = "{name}"\n')
            for args in (["init", "-q"], ["add", "-A"], ["commit", "-q", "-m", "init"]):
                subprocess.run(["git", "-C", str(repo), *args], env=git_env, check=True, capture_output=True)
            sha = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], env=git_env, check=True,
                                 capture_output=True, text=True).stdout.strip()
            self.pins[name] = [str(repo), sha]
        self.env[QUALITY_SOURCE_ENV] = json.dumps(self.pins)

    def set_python(self, version: str) -> None:
        (self.pybin / "python-version.txt").write_text(version + "\n")

    def head(self, name: str) -> str:
        return subprocess.run(["git", "-C", str(self.tools / name), "rev-parse", "HEAD"], capture_output=True,
                              text=True).stdout.strip()

    def venv_calls(self, name: str) -> list:
        log = self.tools / name / "venv-calls.log"
        return log.read_text().splitlines() if log.exists() else []

    def installed(self, name: str) -> dict:
        """假 .venv 里装着的包（假 pip install 写的）：{包名: 版本}。"""
        return json.loads((self.tools / name / ".venv" / "installed.json").read_text())

    def assert_installed_locked(self, name: str) -> None:
        """按锁装、装完真分析了一段样例：pip install --no-deps 只装工具和锁里的版本，pip check，再照 drover 的调用方式分析
        （crapper 走 functions_in_file，dryer 走命令行），语法包放 ~/.drover/tools/grammars。"""
        calls = self.venv_calls(name)
        self.assertEqual(calls[-3:], [f"-m pip install --quiet --no-deps -e {self.tools / name} {LOCKED_REQS}",
                                      "-m pip check", f"analyze {name} grammars={self.tools / 'grammars'}"])
        self.assertEqual(self.installed(name), {name: "0.1.0", **TOOLS_LOCK})

    def install(self, *args: str, rc: int = 0, env: dict = None) -> dict:
        return self.install_json("--host", "claude", *self.ws_args(), *args, rc=rc, env=env)

    def no_python_env(self, version: str = "3.9") -> dict:
        """机器上没有能用的 3.11+（假 python 都报 version，默认 3.9）也没有 uv；假 uv 的源和日志。"""
        self.set_python(version)
        dirs = [d for d in self.env["PATH"].split(os.pathsep) if d and not os.path.exists(os.path.join(d, "uv"))]
        env = {**self.env, "PATH": os.pathsep.join(dirs), "FAKE_UV_LOG": str(self.tmp / "uv.log"),
               "FAKE_PY_SRC": str(self.pybin)}
        self.assertIsNone(shutil.which("uv", path=env["PATH"]))
        return env

    def with_fake_uv_installer(self, env: dict) -> Path:
        """把 uv 的安装命令换成假的（往 $UV_INSTALL_DIR 放一份假 uv），返回它记 UV_INSTALL_DIR、UV_NO_MODIFY_PATH 的日志。"""
        installer_log = self.tmp / "uv-installer.log"
        uv_src = self.tmp / "uv-src" / "uv"
        uv_src.parent.mkdir()
        uv_src.write_text(FAKE_UV.replace("{python}", sys.executable))
        uv_src.chmod(0o755)
        env[UV_INSTALLER_ENV] = (f'mkdir -p "$UV_INSTALL_DIR" && cp \'{uv_src}\' "$UV_INSTALL_DIR/uv" && '
                                 f'echo "$UV_INSTALL_DIR $UV_NO_MODIFY_PATH" >> \'{installer_log}\'')
        return installer_log

    def assert_private_python_used(self, out: dict) -> None:
        """验收工具用的是 uv 装进 ~/.drover/tools/python 的那份 3.12，两个工具都装上了。"""
        self.assertTrue(out["ok"], out)
        self.assertIn(f"python install 3.12 --install-dir {self.tools / 'python'} --no-bin",
                      (self.tmp / "uv.log").read_text())
        self.assertTrue(self.step(out, "tools-python")["result"].startswith("完成：Python 3.12"), out)
        for name in QUALITY_TOOL_NAMES:
            self.assertTrue(self.step(out, f"tool-{name}")["result"].startswith("完成"), out)

    def test_install_check_rerun_uninstall(self) -> None:
        """装成功：clone、切到钉的提交、建 .venv、按锁的版本 pip install -e、pip check、真分析一段样例；重跑什么都不动（计划只读
        .venv 里装着的版本，不再分析）；--check 是 ✓；卸载删掉 ~/.drover/tools"""
        out = self.install()
        self.assertTrue(out["ok"], out)
        self.assertEqual(self.step(out, "tools-python")["state"], "Python 3.11")
        for name in QUALITY_TOOL_NAMES:
            step = self.step(out, f"tool-{name}")
            self.assertTrue(step["result"].startswith("完成"), out)
            self.assertIn("分析样例", step["result"])
            self.assertEqual(self.head(name), self.pins[name][1])
            self.assertTrue((self.tools / name / ".venv" / "bin" / "python").is_file())
            self.assertEqual(len(self.venv_calls(name)), 3)
            self.assert_installed_locked(name)
        again = self.install()
        for name in QUALITY_TOOL_NAMES:
            step = self.step(again, f"tool-{name}")
            self.assertEqual((step["changes"], step["state"]), (False, f"已装 {self.pins[name][1][:12]}"))
            self.assertEqual(self.venv_calls(name)[3:], [f"versions {name} {' '.join(TOOLS_LOCK)}"])
        self.assertEqual(self.step(again, "tools-python")["state"], "用不着（两个工具都装好了）")
        check = self.install_json("--check")
        verdicts = dict(zip([s["key"] for s in check["steps"]], check["verdicts"]))
        self.assertEqual([verdicts[f"tool-{n}"] for n in QUALITY_TOOL_NAMES], ["ok", "ok"])
        un = self.install_json("--uninstall")
        self.assertTrue(self.step(un, "quality-tools")["result"].startswith("完成"), un)
        self.assertFalse(self.tools.exists())

    def test_failure_only_warns(self) -> None:
        """pip install 失败：只记警告、退出码 0（汇总写"只记警告"），半截的 .venv 删掉，提示里有原因和怎么补；--check 只提示（!），
        修好后重跑就装上"""
        env = {**self.env, "FAKE_PIP_FAIL": "1"}
        p = self.run_install("--host", "claude", *self.ws_args(), env=env)
        self.assertIn(f"只记警告 {len(QUALITY_TOOL_NAMES)} 项", p.stdout)
        self.assertNotIn("有失败项", p.stdout)
        out = self.install(env=env)
        self.assertTrue(out["ok"], out)
        for name in QUALITY_TOOL_NAMES:
            step = self.step(out, f"tool-{name}")
            self.assertTrue(step["result"].startswith("警告"), step)
            self.assertIn("pip install -e 退出码 1", step["note"])
            self.assertIn("No matching distribution", step["note"])
            self.assertIn(f"重跑 {RERUN}{COPY_NOTE}会按钉的版本补装", step["note"])
            self.assertFalse((self.tools / name / ".venv").exists())
        self.assertTrue(any("验收工具 crapper：" in n for n in out["notes"]), out["notes"])
        check = self.install_json("--check")
        verdicts = dict(zip([s["key"] for s in check["steps"]], check["verdicts"]))
        self.assertEqual(verdicts["tool-crapper"], "warn")
        self.assertTrue(check["ok"])
        fixed = self.install()
        self.assertTrue(all(self.step(fixed, f"tool-{n}")["result"].startswith("完成") for n in QUALITY_TOOL_NAMES), fixed)

    def test_analysis_failure_is_not_installed(self) -> None:
        """装完真分析样例失败（比如依赖的新版去掉了工具要的接口，--help 照样跑得通）：算没装上——只记警告、删掉 .venv、提示里
        有分析的报错；--check 只提示；分析好了重跑就装上"""
        env = {**self.env, "FAKE_ANALYZE_FAIL": "1"}
        out = self.install(env=env)
        self.assertTrue(out["ok"], out)
        for name in QUALITY_TOOL_NAMES:
            step = self.step(out, f"tool-{name}")
            self.assertTrue(step["result"].startswith("警告"), step)
            self.assertIn(f"{name} 没装上：{name} 分析样例代码 退出码 1", step["note"])
            self.assertIn("ImportError: cannot import name 'download'", step["note"])
            self.assertFalse((self.tools / name / ".venv").exists())
        check = self.install_json("--check")
        verdicts = dict(zip([s["key"] for s in check["steps"]], check["verdicts"]))
        self.assertEqual([verdicts[f"tool-{n}"] for n in QUALITY_TOOL_NAMES], ["warn", "warn"])
        fixed = self.install()
        for name in QUALITY_TOOL_NAMES:
            self.assertTrue(self.step(fixed, f"tool-{name}")["result"].startswith("完成"), fixed)
            self.assert_installed_locked(name)

    def test_grammar_download_failure_keeps_venv(self) -> None:
        """装完自检时语法包从 GitHub 下不来（语法包库自己的下载超时，DownloadError）：是网络的事，不是装坏了——.venv 留着
        （依赖是锁的版本），只记警告、写明验收第一次分析时会再下；之后的计划认它已装好，不再重装"""
        env = {**self.env, "FAKE_ANALYZE_FAIL": "download"}
        out = self.install(env=env)
        self.assertTrue(out["ok"], out)
        for name in QUALITY_TOOL_NAMES:
            step = self.step(out, f"tool-{name}")
            self.assertTrue(step["result"].startswith("警告"), step)
            for words in ("语法包没从 GitHub 下下来", "DownloadError", "验收第一次分析时会再下"):
                self.assertIn(words, step["note"])
            self.assertNotIn("没装上", step["note"])
            self.assertEqual(self.installed(name), {name: "0.1.0", **TOOLS_LOCK})
        again = self.install()
        for name in QUALITY_TOOL_NAMES:
            self.assertFalse(self.step(again, f"tool-{name}")["changes"], again)

    def test_wrong_dep_versions_reinstall(self) -> None:
        """已经装坏的机器（以前不锁版本，.venv 里是 tree-sitter 0.27.0、tree-sitter-language-pack 2.1.1，HEAD 是钉的提交、
        --help 也跑得通）：计划判为要重装、写明哪个版本不对；--check 只读 .venv 里装着的版本（不分析、不联网），是提示；
        重跑 install（drover update 也是重跑它）按锁的版本重装，装完分析得了；没坏的那个不动"""
        self.assertTrue(self.install()["ok"])
        broken = {"crapper": "0.1.0", "tree-sitter": "0.27.0", "tree-sitter-language-pack": "2.1.1"}
        (self.tools / "crapper" / ".venv" / "installed.json").write_text(json.dumps(broken))
        calls_before = len(self.venv_calls("crapper"))
        check = self.install_json("--check")
        verdicts = dict(zip([s["key"] for s in check["steps"]], check["verdicts"]))
        self.assertEqual((verdicts["tool-crapper"], verdicts["tool-dryer"]), ("warn", "ok"))
        state = self.step(check, "tool-crapper")["state"]
        for words in ("依赖版本不对", "tree-sitter 是 0.27.0，要 0.26.1", "tree-sitter-language-pack 是 2.1.1，要 1.25.2"):
            self.assertIn(words, state)
        self.assertEqual(self.venv_calls("crapper")[calls_before:], [f"versions crapper {' '.join(TOOLS_LOCK)}"])
        plan = self.step(self.install("--dry-run"), "tool-crapper")
        self.assertTrue(plan["changes"])
        self.assertIn("依赖版本不对", plan["state"])
        out = self.install()
        self.assertTrue(out["ok"], out)
        self.assertTrue(self.step(out, "tool-crapper")["result"].startswith("完成"), out)
        self.assert_installed_locked("crapper")
        self.assertFalse(self.step(out, "tool-dryer")["changes"])

    def test_no_python311_installs_private_uv(self) -> None:
        """本机没有 3.11+、也没有 uv：用 uv 官方脚本（钉版本的地址；这里换成假的）装一份到 ~/.drover/tools/bin
        （UV_NO_MODIFY_PATH=1），再 uv python install 3.12 进 ~/.drover/tools/python（--no-bin），用它给两个工具建 .venv；
        ~/.local/bin 不碰"""
        env = self.no_python_env()
        official = {k: v for k, v in env.items() if k != UV_INSTALLER_ENV}  # 只 dry-run，不真装
        plan = self.step(self.install("--dry-run", env=official), "tools-python")
        self.assertIn(f"先装 uv：{UV_PINNED_INSTALL}", plan["action"])
        installer_log = self.with_fake_uv_installer(env)
        out = self.install(env=env)
        self.assert_private_python_used(out)
        self.assertEqual(installer_log.read_text().split(), [str(self.tools / "bin"), "1"])
        self.assertFalse((self.home / ".local" / "bin").exists())

    def test_python_that_cannot_make_venv_goes_uv(self) -> None:
        """PATH 上的 python 版本够（3.12）但建不了 venv（没装 python3-venv 的 Ubuntu：没有 ensurepip）：不选它，走 uv 那条路
        装一份 Python 进 ~/.drover/tools/python，两个工具装得上；计划里写明跳过了哪个、为什么"""
        env = self.no_python_env("3.12")
        (self.pybin / "no-venv").write_text("")
        self.with_fake_uv_installer(env)
        plan = self.step(self.install("--dry-run", env=env), "tools-python")
        self.assertTrue(plan["changes"])
        for words in (str(self.pybin / "python3.14"), "建不了 venv", "python3-venv", "uv python install 3.12"):
            self.assertIn(words, plan["state"] + plan["action"])
        out = self.install(env=env)
        self.assert_private_python_used(out)
        for name in QUALITY_TOOL_NAMES:  # .venv 是用 uv 装的那份建的，不是 PATH 上那个
            self.assertTrue((self.tools / name / ".venv" / "bin" / "python").is_file())

    def test_error_keeps_the_line_that_says_what_to_do(self) -> None:
        """失败的报错不把关键那一行截掉：十来行以内的整段留（关键行在中间也在）、去掉终端颜色码；很长的只留末尾，
        写明前面还有几行"""
        env = {**self.env, "FAKE_PIP_FAIL": "\x1b[31m" + NO_VENV_ERROR + "\x1b[0m"}
        note = self.step(self.install(env=env), "tool-crapper")["note"]
        for words in ("ensurepip is not", "apt install python3.12-venv", "Failing command: /tmp/x/.venv/bin/python3.12"):
            self.assertIn(words, note)
        self.assertNotIn("\x1b", note)
        self.assertNotIn("没列出", note)
        env["FAKE_PIP_FAIL"] = "\n".join(f"build line {i}" for i in range(1, 41))
        note = self.step(self.install(env=env), "tool-crapper")["note"]
        self.assertIn("pip install -e 退出码 1：（前面还有 28 行没列出）build line 29；", note)
        self.assertIn("build line 40", note)
        self.assertNotIn("build line 28；", note)

    def test_no_python311_and_uv_fails(self) -> None:
        """没有 3.11+、装 uv 也失败：Python 那一项和两个工具都只记警告，退出码 0，不 clone、不建 .venv"""
        env = {**self.no_python_env(), UV_INSTALLER_ENV: "echo no network; exit 7"}
        out = self.install(env=env)
        self.assertTrue(out["ok"], out)
        py = self.step(out, "tools-python")
        self.assertTrue(py["result"].startswith("警告"), py)
        self.assertIn("退出码 7", py["note"])
        self.assertIn("python@3.12", py["note"])
        for name in QUALITY_TOOL_NAMES:
            self.assertIn("没有 Python 3.11+", self.step(out, f"tool-{name}")["note"])
        self.assertFalse(self.tools.joinpath("crapper").exists())

    def test_dry_run_and_switch_off(self) -> None:
        """--dry-run 列出要做的（clone、切提交、按锁的版本装、真分析样例）但不建目录；config.json 写 quality_tools: false 就不装、
        --check 不提示"""
        out = self.install("--dry-run")
        step = self.step(out, "tool-crapper")
        self.assertTrue(step["changes"])
        self.assertIn(f"clone {self.pins['crapper'][0]}", step["action"])
        self.assertIn(LOCKED_REQS, step["action"])
        self.assertIn("真分析一段样例代码", step["action"])
        self.assertFalse(self.tools.exists())
        self.write_json(self.config, {"workspace": str(self.ws), "repo_dirs": [str(self.ws)], "quality_tools": False})
        out = self.install_json("--host", "claude")
        self.assertTrue(out["ok"], out)
        for key in ("tools-python", "tool-crapper", "tool-dryer"):
            self.assertFalse(self.step(out, key)["changes"])
            self.assertIn("quality_tools", self.step(out, key)["state"])
        self.assertFalse(self.tools.exists())
        check = self.install_json("--check")
        verdicts = dict(zip([s["key"] for s in check["steps"]], check["verdicts"]))
        self.assertEqual(verdicts["tool-crapper"], "ok")

    def test_tools_last_in_plan(self) -> None:
        """验收工具这几项排在整个计划的最后、安装记录之后（按计划顺序执行）：最慢、装不上也只是警告，被打断时 drover 自己的各项
        （包、CLI 入口、config、settings、hook、飞书插件、路由区块、安装记录）已经装好；--check 里同样排在最后"""
        tools = ["tools-python", *(f"tool-{n}" for n in QUALITY_TOOL_NAMES)]
        out = self.install()
        self.assertTrue(out["ok"], out)
        keys = [s["key"] for s in out["steps"]]
        self.assertEqual(keys[-len(tools) - 1:], ["state", *tools])
        for own in ("pkg", "bin", "config", "claude-settings", "claude-hook", "oncall-plugin", "routing"):
            self.assertLess(keys.index(own), keys.index("state"), own)
        self.assertTrue(self.step(out, "state")["result"].startswith("完成"), out)
        check = [s["key"] for s in self.install_json("--check")["steps"]]
        self.assertEqual(check[-len(tools):], tools)


# ---------------------------------------------------------------- 发布包（release 模式）


RELEASE_PARTS = ("bin", "flow", "hooks", "codex", "profiles")  # 假包里带的目录（包里实际带的更多，install 用到的是这些）
RELEASES_UNUSED = "~/.drover/releases 不再使用，可以删"
CHANNEL_MAIN = '"update_channel": "main"'


class ReleasePkgMixin:
    """造假发布包、跑包里那份 install.py 的工具（ReleaseInstallTests、BundledHerdrTests 共用）。假包是把仓库里包要带的文件
    复制过去再写一个 RELEASE.json。"""

    def release_dir(self, version: str) -> Path:
        return self.state_home / "releases" / version

    def put_package(self, root: Path, marker: str) -> None:
        """root 下放一份 drover 包的文件；dispatch.md 末尾加一行 marker，每一份的内容都不一样（和真的各个版本一样）。"""
        root.mkdir(parents=True)
        shutil.copy2(INSTALL, root / "install.py")
        for part in RELEASE_PARTS:
            shutil.copytree(PKG / part, root / part, ignore=shutil.ignore_patterns("__pycache__"))
        with (root / "flow" / "dispatch.md").open("a") as f:
            f.write(f"\n<!-- {marker} -->\n")

    def make_release(self, version: str, commit: str, root: Path = None, herdr: dict = None) -> Path:
        """解开的假包，默认解在 ~/.drover/releases/<版本>/（root：解在别处）。返回解析后的包目录：install 写进软链、记进安装记录
        的是它（临时目录在 macOS 上本身经过一层软链）。herdr：RELEASE.json 里钉的 herdr 那一段，默认不带任何系统的校验值
        （PATH 上有自己的 herdr 的用例用不到它）。"""
        root = root or self.release_dir(version)
        self.put_package(root, version)
        self.write_json(root / "RELEASE.json", {
            "schema": 1, "version": version, "commit": commit, "built_at": "2026-12-11T03:00:00Z", "platform": "any",
            "herdr": herdr or {"version": "0.9.5", "protocol": 22, "sha256": {}},
            "history": [{"version": version, "commit": commit, "titles": ["假包"]}]})
        return root.resolve()

    def make_clone(self) -> Path:
        """临时 HOME 下的一个 git clone（有一个提交），用来看"换成发布包之后它原样还在"。"""
        clone = self.home / "src" / "drover"
        self.put_package(clone, "clone")
        env = dict(self.env, GIT_CONFIG_NOSYSTEM="1")
        for args in (["init", "-q"], ["add", "-A"],
                     ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "-m", "seed"]):
            subprocess.run(["git", "-C", str(clone), *args], env=env, check=True, capture_output=True, timeout=60)
        return clone

    def pkg(self, root: Path, *args: str, rc: int = 0, env: dict = None) -> dict:
        """跑 root 这份包（或 clone）里的 install.py --json。"""
        return self.install_json(*args, rc=rc, env=env, script=root / "install.py")

    def record(self) -> tuple:
        data = self.load(self.state)
        return data.get("mode"), data.get("source"), data.get("installed_commit")

    def leftovers(self) -> list:
        """状态目录下换软链留下的东西：pkg 的备份、没清掉的临时软链。"""
        return sorted(p.name for p in self.state_home.iterdir() if p.name.startswith(("pkg.bak-", ".pkg")))


class ReleaseInstallTests(ReleasePkgMixin, InstallTestBase):
    """发布包：包根有 RELEASE.json，由入口脚本解在 ~/.drover/releases/<版本>/，装是跑包里的 install.py（固定 release 模式）。
    用例用子进程跑假包里的那份 install.py。"""

    def test_install_from_package_then_same_version_again(self) -> None:
        v1 = self.make_release("v0.4.0", "1" * 40)
        out = self.pkg(v1, "--mode", "release", "--host", "claude", *self.ws_args())
        self.assertTrue(out["ok"], dump_steps(out))
        self.assertEqual(out["mode"], "release")
        self.assert_link(self.pkg_dir, v1)
        self.assert_link(self.bin, self.pkg_dir / "bin" / "drover")
        self.assertEqual(self.bin.resolve(), v1 / "bin" / "drover")
        self.assert_link(self.command, self.pkg_dir / "flow" / "dispatch.md")
        self.assertEqual(self.record(), ("release", str(v1), "1" * 40))  # installed_commit 取自 RELEASE.json（包里没有 .git）
        # 同一版重装，不传 --mode（包形态下和传 --mode release 是一回事）：什么都不改，不留备份
        again = self.pkg(v1, "--host", "claude")
        self.assertEqual(again["mode"], "release")
        self.assertEqual([s["key"] for s in again["steps"] if s["changes"]], [])
        self.assert_link(self.pkg_dir, v1)
        self.assertEqual(self.leftovers(), [])
        self.assertEqual(self.all_backups(), [])

    def test_second_version_swaps_link_and_keeps_old_version(self) -> None:
        v1, v2 = self.make_release("v0.4.0", "1" * 40), self.make_release("v0.4.1", "2" * 40)
        self.pkg(v1, "--host", "claude", *self.ws_args())
        old = self.snapshot_of(self.release_dir("v0.4.0"))
        out = self.pkg(v2, "--mode", "release", "--host", "claude")
        self.assertTrue(out["ok"], dump_steps(out))
        step = self.step(out, "pkg")
        self.assertTrue(step["changes"])
        self.assertIsNone(step["backup"])
        self.assert_link(self.pkg_dir, v2)
        self.assertEqual(self.bin.resolve(), v2 / "bin" / "drover")  # 入口经 ~/.drover/pkg 落到新版本
        self.assertEqual(self.record(), ("release", str(v2), "2" * 40))
        self.assertEqual(self.leftovers(), [])  # 每次更新都换一次指向：不留 pkg.bak-*
        self.assertEqual(self.all_backups(), [])
        self.assertEqual(self.snapshot_of(self.release_dir("v0.4.0")), old)  # 旧版本目录原样还在（留几版归更新管）

    def test_switch_from_clone_keeps_clone(self) -> None:
        clone = self.make_clone()
        first = self.pkg(clone, "--host", "claude", *self.ws_args())
        self.assertEqual(self.step(first, "pkg")["note"], "")  # 普通的 clone 安装没有"改回 git 形态"的提示
        self.assert_link(self.pkg_dir, clone.resolve())
        self.assertEqual(self.record()[0], "link")
        before = self.snapshot_of(clone)
        v1 = self.make_release("v0.4.0", "1" * 40)
        out = self.pkg(v1, "--mode", "release", "--host", "claude")
        self.assertTrue(out["ok"], dump_steps(out))
        self.assertIsNone(self.step(out, "pkg")["backup"])
        self.assert_link(self.pkg_dir, v1)
        self.assertEqual(self.record(), ("release", str(v1), "1" * 40))
        self.assertEqual(self.snapshot_of(clone), before)  # clone（含 .git）一个文件都没动
        self.assertEqual(self.leftovers(), [])

    def test_copy_install_replaced_by_package(self) -> None:
        self.install_json("--host", "claude", "--mode", "copy", *self.ws_args())
        self.assertTrue((self.pkg_dir / ".drover-copy").is_file())
        v1 = self.make_release("v0.4.0", "1" * 40)
        out = self.pkg(v1, "--host", "claude")
        self.assertTrue(out["ok"], dump_steps(out))
        self.assert_link(self.pkg_dir, v1)  # drover 自己复制的副本直接换掉
        self.assertEqual(self.record(), ("release", str(v1), "1" * 40))
        self.assertEqual(self.leftovers(), [])

    def test_foreign_dir_at_pkg_is_backed_up_not_deleted(self) -> None:
        self.write(self.pkg_dir / "mine.txt", "不是 drover 的东西\n")
        v1 = self.make_release("v0.4.0", "1" * 40)
        out = self.pkg(v1, "--host", "claude", *self.ws_args())
        self.assertTrue(out["ok"], dump_steps(out))
        self.assert_link(self.pkg_dir, v1)
        self.assertEqual(self.record()[0], "release")
        kept = self.backups(self.state_home, "pkg")
        self.assertEqual(len(kept), 1)
        self.assertEqual((kept[0] / "mine.txt").read_text(), "不是 drover 的东西\n")

    def test_package_unpacked_at_install_root_is_refused(self) -> None:
        """包直接解在 ~/.drover/pkg（实体目录）上：不能把它换成指向自己的软链（那会先把正在运行的这份删掉），报没法处理。"""
        v1 = self.make_release("v0.4.0", "1" * 40)
        shutil.move(str(v1), str(self.pkg_dir))
        out = self.pkg(self.pkg_dir, "--host", "claude", *self.ws_args(), rc=1)
        step = self.step(out, "pkg")
        self.assertEqual((step["level"], step["changes"]), ("fail", False))
        self.assertIn("~/.drover/releases/<版本>", step["action"])
        self.assertFalse(self.pkg_dir.is_symlink())
        self.assertTrue((self.pkg_dir / "install.py").is_file())
        self.assertNotIn("installed_commit", self.load(self.state))  # 有一项没装好：不记装好的提交

    def test_check_in_package_form(self) -> None:
        v1 = self.make_release("v0.4.0", "1" * 40)
        self.pkg(v1, "--host", "claude", *self.ws_args())
        # 更新那条的调法：跑装好的那份 ~/.drover/pkg/install.py --check --json
        out = self.pkg(self.pkg_dir, "--check")
        self.assertTrue(out["ok"], dump_steps(out))
        self.assertEqual(out["mode"], "release")
        self.assertNotIn("fail", out["verdicts"])
        self.assertEqual(self.step(out, "pkg")["level"], "ok")
        self.assertEqual(self.step(out, "chain")["level"], "ok")
        self.assertIn("release 模式", self.run_install("--check", script=v1 / "install.py").stdout)
        # 从别的地方（一份 clone）查这台机器：记录是 release，pkg 指向一份 drover 包就算对，提示不是当前运行的这份
        other = self.install_json("--check")
        self.assertEqual(other["mode"], "release")
        self.assertEqual(self.step(other, "pkg")["level"], "ok")
        self.assertIn("指向的不是当前运行的这份包", self.step(other, "pkg")["note"])
        self.pkg_dir.unlink()
        bad = self.pkg(v1, "--check", rc=1)
        failed = [s["key"] for s, v in zip(bad["steps"], bad["verdicts"]) if v == "fail"]
        self.assertIn("pkg", failed)

    def test_mode_that_does_not_fit_the_package_is_usage_error(self) -> None:
        v1 = self.make_release("v0.4.0", "1" * 40)
        before = self.snapshot()
        for mode in ("link", "copy"):
            out = self.pkg(v1, "--mode", mode, "--host", "claude", *self.ws_args(), rc=2)
            self.assertFalse(out["ok"])
            self.assertIn(f"--mode {mode}", out["error"])
            self.assertIn("发布包", out["error"])
        self.assertEqual(self.pkg(v1, "--check", "--mode", "link", rc=2)["ok"], False)
        p = self.run_install("--mode", "link", "--host", "claude", *self.ws_args(), rc=2, script=v1 / "install.py")
        self.assertIn("install.py：--mode link", p.stderr)
        # 反过来：git clone 里传 --mode release
        out = self.install_json("--mode", "release", "--host", "claude", *self.ws_args(), rc=2)
        self.assertIn("--mode release", out["error"])
        self.assertIn("git clone", out["error"])
        self.assertEqual(self.snapshot(), before)  # 参数错误：什么都没写

    def test_release_file_without_commit_is_incomplete_package(self) -> None:
        v1 = self.make_release("v0.4.0", "1" * 40)
        before = self.snapshot_of(self.claude, self.ws)
        for broken in ('{"schema": 1, "version": "v0.4.0"}\n', "不是 JSON\n"):
            (v1 / "RELEASE.json").write_text(broken)
            out = self.pkg(v1, "--host", "claude", *self.ws_args(), rc=2)
            self.assertIn("包不完整", out["error"])
            self.assertIn("RELEASE.json", out["error"])
        self.assertFalse(self.pkg_dir.is_symlink() or self.pkg_dir.exists())
        self.assertFalse(self.state.exists())
        self.assertEqual(self.snapshot_of(self.claude, self.ws), before)

    def test_uninstall_removes_releases_and_downloads(self) -> None:
        v1, v2 = self.make_release("v0.4.0", "1" * 40), self.make_release("v0.4.1", "2" * 40)
        self.pkg(v1, "--host", "claude", *self.ws_args())
        self.pkg(v2, "--host", "claude")
        self.write(self.state_home / "downloads" / "drover.tar.gz.part", "下到一半\n")
        task = self.state_home / "some-task" / "dispatch.md"
        self.write(task, "# dispatch: some-task\n")
        before = self.snapshot()
        dry = self.pkg(self.pkg_dir, "--uninstall", "--dry-run")
        self.assertTrue(self.step(dry, "releases")["changes"])
        # "包目录"这一项说的是实际会发生的：软链指向的发布包在 releases/ 里，随紧跟着的那一项一起删；这台机器上没有 clone，不提它
        action = self.step(dry, "pkg")["action"]
        self.assertIn("~/.drover/releases 里，随下一项整个删", action)
        self.assertNotIn("clone", action)
        self.assertNotIn("不动", action)
        keys = [s["key"] for s in dry["steps"]]
        self.assertEqual(keys.index("releases"), keys.index("pkg") + 1)
        self.assertEqual(self.snapshot(), before)  # dry-run 什么都不删
        # 包形态的机器上没有 clone：卸载就是从装好的包里跑，正在运行的这一份也一起删
        out = self.pkg(self.pkg_dir, "--uninstall")
        self.assertTrue(out["ok"], dump_steps(out))
        for gone in [self.state_home / "releases", self.state_home / "downloads", self.pkg_dir, self.bin, self.command,
                     self.state]:
            self.assertFalse(gone.exists() or gone.is_symlink(), f"{gone} 应该被删掉")
        self.assertTrue(self.config.is_file())
        self.assertEqual(task.read_text(), "# dispatch: some-task\n")  # 任务记录不动
        again = self.install_json("--uninstall")
        self.assertFalse(self.step(again, "releases")["changes"])  # 没有这两个目录：这一项不用动

    def test_uninstall_keeps_package_unpacked_elsewhere(self) -> None:
        """发布包解在 ~/.drover/releases 以外也能装；卸载只删软链，"包目录"这一项说指向的目录不动，那个目录确实原样还在。"""
        elsewhere = self.home / "opt" / "drover-v0.4.0"
        v1 = self.make_release("v0.4.0", "1" * 40, root=elsewhere)
        self.pkg(v1, "--host", "claude", *self.ws_args())
        self.assert_link(self.pkg_dir, v1)
        before = self.snapshot_of(elsewhere)
        self.assertIn(str(elsewhere / "RELEASE.json"), before)
        out = self.pkg(self.pkg_dir, "--uninstall")
        self.assertTrue(out["ok"], dump_steps(out))
        action = self.step(out, "pkg")["action"]
        self.assertIn(PKG_DIR_KEPT, action)
        self.assertNotIn("clone", action)
        self.assertFalse(self.pkg_dir.exists() or self.pkg_dir.is_symlink())
        self.assertFalse(self.step(out, "releases")["changes"])  # 没有 releases/、downloads/：那一项没东西可删
        self.assertEqual(self.snapshot_of(elsewhere), before)

    def test_uninstall_keeps_packages_behind_symlinked_releases_dir(self) -> None:
        """~/.drover/releases 本身是软链（放到了别的盘上）：卸载只删这个软链，里面的发布包还在，"包目录"这一项也就不说它会被删。"""
        real = self.home / "disk2" / "releases"
        real.mkdir(parents=True)
        self.state_home.mkdir(parents=True)
        os.symlink(str(real), str(self.state_home / "releases"))
        v1 = self.make_release("v0.4.0", "1" * 40)
        self.pkg(v1, "--host", "claude", *self.ws_args())
        before = self.snapshot_of(real)
        self.assertIn(str(real / "v0.4.0" / "RELEASE.json"), before)
        out = self.pkg(self.pkg_dir, "--uninstall")
        self.assertTrue(out["ok"], dump_steps(out))
        self.assertIn(PKG_DIR_KEPT, self.step(out, "pkg")["action"])
        action = self.step(out, "releases")["action"]  # 说的和做的一样：只删软链，不是"删除整个目录"
        self.assertIn("删除软链 ~/.drover/releases（指向的目录不动）", action)
        self.assertNotIn("整个目录", action)
        for gone in (self.pkg_dir, self.state_home / "releases"):
            self.assertFalse(gone.exists() or gone.is_symlink(), f"{gone} 应该被删掉")
        self.assertEqual(self.snapshot_of(real), before)

    def test_back_to_clone_from_package(self) -> None:
        """包形态改回 git 形态：从 clone 装（link），pkg 原来指向发布包就直接换、不备份；releases/ 留着，提示里说它可以删、
        更新通道不是 main 的话之后的更新可能再换回发布包（换不换由更新那边按当时的情况定，提示不打包票）。"""
        v1 = self.make_release("v0.4.0", "1" * 40)
        self.pkg(v1, "--host", "claude", *self.ws_args())
        out = self.install_json("--host", "claude")
        self.assertTrue(out["ok"], dump_steps(out))
        step = self.step(out, "pkg")
        self.assertTrue(step["changes"])
        self.assertIsNone(step["backup"])
        self.assert_link(self.pkg_dir, PKG)
        self.assertEqual(self.record(), ("link", str(PKG), InstalledCommitTests.pkg_head()))
        self.assertEqual(self.leftovers(), [])
        self.assertEqual(self.all_backups(), [])
        self.assertTrue((self.release_dir("v0.4.0") / "RELEASE.json").is_file())  # releases/ 不删
        for words in (RELEASES_UNUSED, "之后的更新可能把安装再换回发布包", f"~/.drover/config.json 写 {CHANNEL_MAIN}"):
            self.assertIn(words, step["note"])
        self.assertNotIn("下次更新会", step["note"])  # 更新只在条件满足时才换，这里不说一定会换
        self.assertTrue(any(RELEASES_UNUSED in n for n in out["notes"]), out["notes"])  # update 读的是 notes
        again = self.install_json("--host", "claude")  # 已经是 git 形态：重装没有这两句
        self.assertEqual(self.step(again, "pkg")["note"], "")

    def test_back_to_clone_with_main_channel_and_copy_mode(self) -> None:
        """config.json 写了 main 通道：没有通道那一句。copy 模式从 clone 装也一样直接换、不备份。"""
        v1 = self.make_release("v0.4.0", "1" * 40)
        self.pkg(v1, "--host", "claude", *self.ws_args())
        self.write_json(self.config, {**self.load(self.config), "update_channel": "main"})
        dry = self.run_install("--host", "claude", "--dry-run").stdout
        self.assertIn(RELEASES_UNUSED, dry)
        self.assertNotIn("update_channel", dry)
        out = self.install_json("--host", "claude", "--mode", "copy")
        self.assertTrue(out["ok"], dump_steps(out))
        step = self.step(out, "pkg")
        self.assertIsNone(step["backup"])
        self.assertIn(RELEASES_UNUSED, step["note"])
        self.assertNotIn("update_channel", step["note"])
        self.assertTrue((self.pkg_dir / ".drover-copy").is_file())
        self.assertEqual(self.record()[0], "copy")
        self.assertEqual(self.leftovers(), [])
        self.assertTrue((self.release_dir("v0.4.0") / "RELEASE.json").is_file())
        self.assertEqual(self.load(self.config)["update_channel"], "main")  # 只读这个键，不改 config


# ---------------------------------------------------------------- 发布包自带的 herdr（~/.drover/tools/herdr）

HERDR_PIN = "0.9.5"  # 假包的 RELEASE.json 里钉的 herdr 版本
# RELEASE.json 的 herdr.sha256 按"系统-CPU"分（叫法同 herdr 官方和入口脚本）：跑测试的这台机器是哪一个。
HERDR_PLATFORM = "-".join([{"Darwin": "macos", "Linux": "linux"}.get(platform.system(), platform.system()),
                           {"arm64": "aarch64", "amd64": "x86_64"}.get(platform.machine(), platform.machine())])
HERDR_STOP_FULL = "~/.drover/tools/herdr/bin/herdr server stop"  # "下一步"里按名字敲不到 herdr 时给的写法
# 假入口（假包里的 install.sh）：只认 install.py 回头调的 --fetch。记下参数和状态目录；规矩照真入口——钉的那个 herdr 在就
# 不动，不在才放（放的是 $FAKE_ENTRY_SOURCE）；$FAKE_ENTRY_RC 不是 0 就按它失败，标准错误最后一行是原因。
FAKE_ENTRY = """#!/bin/sh
echo "$* | state=${DROVER_STATE_DIR:-} | base=${DROVER_RELEASE_BASE:-}" >> "$FAKE_ENTRY_LOG"
if [ "${FAKE_ENTRY_RC:-0}" != 0 ]; then
  echo "install.sh：连不上发布页（假入口）" >&2
  exit "$FAKE_ENTRY_RC"
fi
dest=$DROVER_STATE_DIR/tools/herdr/{version}/herdr
if [ ! -f "$dest" ]; then
  mkdir -p "${dest%/*}" && cp "$FAKE_ENTRY_SOURCE" "$dest" && chmod 755 "$dest" || exit 1
fi
echo "$DROVER_STATE_DIR/releases/$3"
"""


class BundledHerdrTests(ReleasePkgMixin, NoHerdrBase):
    """PATH 上没有 herdr 的机器用发布包自带的那份：入口脚本把钉的版本放在 ~/.drover/tools/herdr/<版本>/herdr，install.py 只
    核对（RELEASE.json 里这个系统的 sha256），不在或对不上就挪开、回头调入口去取；正在用的那一份是软链
    ~/.drover/tools/herdr/bin/herdr。假 herdr 的字节当"官方原字节"；对不上的那份是一个一执行就留记号的脚本，任何用例里它
    都不能被执行。"""

    def setUp(self) -> None:
        super().setUp()
        self.herdr_home = self.state_home / "tools" / "herdr"
        self.pinned = self.herdr_home / HERDR_PIN / "herdr"
        self.herdr_link = self.herdr_home / "bin" / "herdr"
        self.good = (self.fakebin / "herdr").read_bytes()
        self.ran_bad = self.tmp / "bad-herdr-ran"
        self.bad = f"#!/bin/sh\necho ran >> '{self.ran_bad}'\nexit 0\n".encode()
        self.entry_log = self.tmp / "entry.log"
        self.entry_vars = {"FAKE_ENTRY_LOG": str(self.entry_log), "FAKE_ENTRY_SOURCE": str(self.fakebin / "herdr")}
        self.entry_env = dict(self.noherdr_env, **self.entry_vars)
        self.addCleanup(lambda: self.assertFalse(self.ran_bad.exists(), "校验值对不上的 herdr 不能被执行"))

    def make_pkg(self, sums: dict = None) -> Path:
        """假包：RELEASE.json 钉着 herdr（默认带这个系统的校验值），包里的 install.sh 是假入口。"""
        sums = {HERDR_PLATFORM: hashlib.sha256(self.good).hexdigest()} if sums is None else sums
        v1 = self.make_release("v0.4.0", "1" * 40, herdr={"version": HERDR_PIN, "protocol": 22, "sha256": sums})
        self.write(v1 / "install.sh", FAKE_ENTRY.replace("{version}", HERDR_PIN))
        return v1

    def put_bundled(self, body: bytes = None) -> None:
        """入口放好的样子：钉的版本目录里有 herdr 程序（body 是 None 时只有目录，程序不在）。假 herdr 的状态文件在它旁边。"""
        self.pinned.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(self.fakebin / "herdr-state.json", self.pinned.parent / "herdr-state.json")
        if body is not None:
            self.pinned.write_bytes(body)
            self.pinned.chmod(0o755)

    def install(self, root: Path, *args: str, rc: int = 0, env: dict = None) -> dict:
        return self.pkg(root, "--host", "claude", *self.ws_args(), *args, rc=rc, env=env or self.entry_env)

    def entry_calls(self) -> list:
        return self.entry_log.read_text().splitlines() if self.entry_log.exists() else []

    def assert_link_made(self) -> None:
        self.assert_link(self.herdr_link, Path("..") / HERDR_PIN / "herdr")
        self.assertEqual(self.herdr_link.read_bytes(), self.good)

    @staticmethod
    def herdr_row(out: dict) -> dict:
        return next(d for d in out["deps"] if d["name"] == "herdr")

    def linked_env(self, base: dict = None) -> dict:
        """装完之后的常态：自带那份的软链所在的目录在 PATH 末尾（shell 配置里 drover 那一段生效了，或者在 herdr 的窗口里），
        按名字找得到的 herdr 就是这个软链。base 默认是 PATH 上没有别的 herdr 的环境。"""
        base = base or self.entry_env
        return dict(base, PATH=os.pathsep.join([base["PATH"], str(self.herdr_link.parent)]))

    def put_other_version(self, version: str) -> Path:
        """版本目录里再放一份别的版本（内容同假 herdr），返回那个程序文件。"""
        other = self.herdr_home / version / "herdr"
        other.parent.mkdir(parents=True)
        shutil.copy2(self.fakebin / "herdr-state.json", other.parent / "herdr-state.json")
        other.write_bytes(self.good)
        other.chmod(0o755)
        return other

    def point_link(self, version: str) -> Path:
        """把软链指到某个版本（不管那个版本的程序在不在），返回软链里写的目标。"""
        target = Path("..") / version / "herdr"
        self.herdr_link.parent.mkdir(parents=True, exist_ok=True)
        os.symlink(target, self.herdr_link)
        return target

    def test_bundled_link_dir_on_path_still_counts_as_bundled(self) -> None:
        """PATH 上按名字找到的 herdr 就是自带那份的软链（没有别的 herdr）：它还是自带的，不算"用户自己装的"——钉的那份照样
        核对，install、--check 都过，不调入口。"""
        v1 = self.make_pkg()
        self.put_bundled(self.good)
        self.install(v1)
        env = self.linked_env()
        self.assertEqual(shutil.which("herdr", path=env["PATH"]), str(self.herdr_link))
        out = self.install(v1, env=env)
        self.assertTrue(out["ok"], dump_steps(out))
        step = self.step(out, "herdr")
        self.assertFalse(step["changes"])
        for words in ("自带", "校验值对得上"):
            self.assertIn(words, step["state"])
        chk = self.pkg(v1, "--check", env=env)
        self.assertTrue(chk["ok"], dump_steps(chk))
        self.assertEqual(self.herdr_row(chk)["path"], str(self.herdr_link))
        self.assertEqual(self.entry_calls(), [])

    def test_replaced_bundled_herdr_on_path_is_still_verified(self) -> None:
        """同上的环境里钉的那份被换过：--check 报缺、不执行它；重跑 install 照样把它挪到旁边、回头调入口取回，再核对通过。
        对不上的那份全程没被执行（setUp 里的收尾检查）。"""
        v1 = self.make_pkg()
        self.put_bundled(self.good)
        self.install(v1)
        self.pinned.write_bytes(self.bad)
        env = self.linked_env()
        chk = self.pkg(v1, "--check", rc=1, env=env)
        row = self.herdr_row(chk)
        self.assertIsNone(row["path"])
        self.assertIn("校验值", row["hint"])
        self.assertEqual(self.entry_calls(), [])
        out = self.install(v1, env=env)
        self.assertTrue(out["ok"], dump_steps(out))
        self.assertEqual(self.entry_calls(), [f"--fetch --version v0.4.0 | state={self.state_home} | base="])
        self.assertEqual([p.read_bytes() for p in self.backups(self.pinned.parent, "herdr")], [self.bad])
        self.assert_link_made()
        self.assertTrue(self.pkg(v1, "--check", env=env)["ok"])

    def test_bundled_link_dir_on_path_keeps_path_block(self) -> None:
        """shell 配置里 drover 那一段加过自带 herdr 的目录、这个终端里它已经生效（按名字找得到 herdr 了）：重跑 install 这一段
        一个字节不变，目录不会从启动文件里拿掉。"""
        v1 = self.make_pkg()
        self.put_bundled(self.good)
        self.install(v1, "--install-deps")
        zshrc = self.home / ".zshrc"
        text = zshrc.read_text()
        self.assertIn('export PATH="$PATH:$HOME/.drover/tools/herdr/bin"', text)
        again = self.install(v1, "--install-deps", env=self.linked_env())
        self.assertTrue(again["ok"], dump_steps(again))
        self.assertFalse(self.step(again, "shell-path")["changes"])
        self.assertEqual(zshrc.read_text(), text)
        self.assertEqual(self.backups(self.home, ".zshrc"), [])

    def test_own_herdr_ahead_of_bundled_dir_on_path_is_still_own(self) -> None:
        """PATH 上排在前面的是用户自己的 herdr、自带那份的软链目录排在后面：照旧用自己的，自带那份不核对（对不上也不管）、
        不挪、不取，软链不动。"""
        v1 = self.make_pkg()
        self.put_bundled(self.bad)
        target = self.point_link(HERDR_PIN)
        out = self.install(v1, env=self.linked_env(dict(self.env, **self.entry_vars)))
        self.assertTrue(out["ok"], dump_steps(out))
        step = self.step(out, "herdr")
        self.assertEqual(step["path"], str(self.fakebin / "herdr"))
        self.assertNotIn("自带", step["state"])
        self.assertEqual(self.entry_calls(), [])
        self.assertEqual(self.pinned.read_bytes(), self.bad)
        self.assertEqual(self.backups(self.pinned.parent, "herdr"), [])
        self.assert_link(self.herdr_link, target)

    def test_unusable_pinned_version_counts_as_not_pinned(self) -> None:
        """RELEASE.json 的 herdr.version 缺了、或者不是像样的版本号（要拿来拼路径：bin 拼出来就是软链自己，../x 跑到目录
        外面，末尾带换行的也不认）：按"没钉版本"失败，不拼路径、不调入口、不建软链。"""
        v1 = self.make_pkg()
        self.put_bundled(self.good)
        manifest = self.load(v1 / "RELEASE.json")
        for version in (None, "bin", "../x", HERDR_PIN + "\n"):
            with self.subTest(version=version):
                if self.entry_log.exists():
                    self.entry_log.unlink()  # 每一轮各看各的：上一轮调过入口不算到这一轮头上
                herdr = {k: v for k, v in manifest["herdr"].items() if k != "version"}
                self.write_json(v1 / "RELEASE.json",
                                dict(manifest, herdr=herdr if version is None else dict(herdr, version=version)))
                out = self.install(v1, rc=1)
                step = self.step(out, "herdr")
                self.assertIn("没有钉 herdr 的版本", step["state"])
                self.assertFalse(step["changes"])
                self.assertEqual(self.entry_calls(), [])
                self.assertFalse(os.path.lexists(self.herdr_link))
                self.assertEqual(sorted(p.name for p in self.herdr_home.iterdir()), [HERDR_PIN])

    def test_link_to_another_version_is_kept_until_it_breaks(self) -> None:
        """软链已经指向别的版本、那个文件还在：install 不动它（换版本归 drover start）。那个文件没了（软链断了）、钉的那份
        好：install 把软链重建到钉的版本。两种都不调入口。"""
        v1 = self.make_pkg()
        self.put_bundled(self.good)
        other = self.put_other_version("0.9.4")
        target = self.point_link("0.9.4")
        out = self.install(v1)
        self.assertTrue(out["ok"], dump_steps(out))
        self.assertFalse(self.step(out, "herdr")["changes"])
        self.assert_link(self.herdr_link, target)
        shutil.rmtree(other.parent)
        self.assertTrue(self.herdr_link.is_symlink() and not self.herdr_link.exists())
        out = self.install(v1)
        self.assertTrue(out["ok"], dump_steps(out))
        self.assert_link_made()
        self.assertEqual(self.entry_calls(), [])

    def test_check_and_dry_run_leave_mismatched_herdr_in_place(self) -> None:
        """--check 和 --dry-run 遇到校验值对不上的那份只看不动：文件还在原处、内容没变，旁边没有多出挪开的备份，不调入口。"""
        v1 = self.make_pkg()
        self.put_bundled(self.good)
        self.install(v1)
        self.pinned.write_bytes(self.bad)
        names = sorted(p.name for p in self.pinned.parent.iterdir())
        self.pkg(v1, "--check", rc=1, env=self.entry_env)
        dry = self.install(v1, "--dry-run")
        step = self.step(dry, "herdr")
        self.assertTrue(step["changes"])
        self.assertIn("挪到旁边", step["action"])
        self.assertEqual(self.pinned.read_bytes(), self.bad)
        self.assertEqual(self.backups(self.pinned.parent, "herdr"), [])
        self.assertEqual(sorted(p.name for p in self.pinned.parent.iterdir()), names)
        self.assertEqual(self.entry_calls(), [])

    def test_uninstall_with_unused_bundled_herdr_only_says_rm(self) -> None:
        """一直用自己的 herdr、自带那份没用过（软链不在）时卸载：自带那份照样留着，但手动删法只有 rm 那一步——
        ~/.drover/tools/herdr/bin/herdr 这条命令不存在；原因也不说删了会断掉正在跑的会话（没有会话是它起的）。"""
        v1 = self.make_pkg()
        self.put_bundled(self.good)
        env = dict(self.env, **self.entry_vars)
        self.install(v1, env=env)
        self.assertFalse(os.path.lexists(self.herdr_link))
        text = self.run_install("--uninstall", "--dry-run", env=env, script=self.pkg_dir / "install.py").stdout
        self.assertIn("herdr（drover 自带的那份）（~/.drover/tools/herdr）：rm -rf ~/.drover/tools/herdr", text)
        for words in ("server stop", "断掉正在跑的会话"):
            self.assertNotIn(words, text)
        out = self.pkg(self.pkg_dir, "--uninstall", env=env)
        self.assertTrue(out["ok"], dump_steps(out))
        kept = [d["remove"] for d in out["kept_deps"] if d["path"] == "~/.drover/tools/herdr"]
        self.assertEqual(kept, ["rm -rf ~/.drover/tools/herdr"])
        self.assertNotIn("断掉", self.step(out, "quality-tools")["action"])
        self.assertTrue(self.pinned.is_file())

    def test_only_bundled_herdr_installs_and_checks(self) -> None:
        """只有自带的那份：装得上（退出码 0）、--check 过、安装记录有 installed_commit；不调入口，不跑官方安装脚本。"""
        v1 = self.make_pkg()
        self.put_bundled(self.good)
        out = self.install(v1)
        self.assertTrue(out["ok"], dump_steps(out))
        step = self.step(out, "herdr")
        self.assertIn("自带", step["state"])
        self.assertNotIn("失败", step["result"])
        self.assert_link_made()
        self.assertEqual(self.record(), ("release", str(v1), "1" * 40))
        self.assertEqual(self.entry_calls(), [])
        # 用 herdr 的几项是拿自带那份做成的
        self.assertEqual(self.claude_skill.read_text(), FAKE_SKILL)
        self.assertTrue(self.load(self.pinned.parent / "herdr-state.json")["claude"].startswith("current"))
        # 非交互、没带 --install-deps：PATH 那一段不加，也不算警告；"下一步"里按名字敲不到 herdr，给完整路径
        path_step = self.step(out, "shell-path")
        self.assertEqual((path_step["level"], path_step["note"]), ("ok", ""))
        self.assertFalse((self.home / ".zshrc").exists())
        self.assertIn(HERDR_STOP_FULL, "\n".join(out["next_steps"]))
        self.assertIn(f"  4. {RERUN} --check 检查安装状态和依赖", out["next_steps"])
        self.assertNotIn("install.sh", "\n".join(out["next_steps"]))
        chk = self.pkg(v1, "--check", env=self.entry_env)
        self.assertTrue(chk["ok"], dump_steps(chk))
        self.assertEqual(self.herdr_row(chk)["path"], str(self.herdr_link))
        again = self.install(v1)
        self.assertFalse(self.step(again, "herdr")["changes"])
        self.assertEqual(self.entry_calls(), [])

    def test_replaced_bundled_herdr_is_moved_aside_and_fetched_again(self) -> None:
        """装好之后自带那份被换掉（比如手工跑了 herdr update）：--check 报缺、不取；重跑 install 把它挪到旁边、回头调入口
        取回钉的那份，再核对通过。"""
        v1 = self.make_pkg()
        self.put_bundled(self.good)
        self.install(v1)
        self.pinned.write_bytes(self.bad)
        chk = self.pkg(v1, "--check", rc=1, env=self.entry_env)
        row = self.herdr_row(chk)
        self.assertIsNone(row["path"])
        self.assertIn("校验值", row["hint"])
        self.assertIn(f"重跑 install（{RERUN}，或 ~/.drover/bin/drover update）", row["hint"])
        self.assertEqual(self.entry_calls(), [])  # --check 只看，不取
        # 用 herdr 的项查不了 herdr：原因里写发布包怎么补（完整命令，发布包固定 release 模式，不带 copy 那句），
        # 要做里写装好后怎么重跑
        missing = [s for s in chk["steps"] if "找不到 herdr" in s["state"]]
        self.assertTrue(missing, dump_steps(chk))
        for s in missing:
            self.assertIn(f"重跑 {RERUN}：它会核对发布包自带的那份", s["state"])
            self.assertIn(f"装好 herdr 后重跑 {RERUN}", s["action"])
        verdict = [line for line in self.run_install("--check", rc=1, env=self.entry_env, script=v1 / "install.py")
                   .stdout.splitlines() if line.startswith("结果：")]
        self.assertEqual(len(verdict), 1)
        self.assertTrue(verdict[0].endswith(f"或重跑 {RERUN}{COPY_NOTE}。"), verdict)
        # config.json 写了发布页前缀（镜像）：入口不读 config，调它时由 install 放进环境（环境里已经设了的不覆盖）
        mirror = "https://mirror.example.invalid/releases"
        self.write_json(self.config, dict(self.load(self.config), release_base=mirror))
        out = self.install(v1)
        self.assertTrue(out["ok"], dump_steps(out))
        self.assertEqual(self.entry_calls(), [f"--fetch --version v0.4.0 | state={self.state_home} | base={mirror}"])
        self.assertEqual([p.read_bytes() for p in self.backups(self.pinned.parent, "herdr")], [self.bad])
        self.assert_link_made()
        self.assertEqual(self.record()[2], "1" * 40)
        self.assertTrue(self.pkg(v1, "--check", env=self.entry_env)["ok"])

    def test_missing_bundled_herdr_is_fetched(self) -> None:
        """钉的那份不在（没有坏的可挪）：dry-run 写清要回头调入口，不真调；正式装时调一次，取回来核对通过。"""
        v1 = self.make_pkg()
        self.put_bundled()
        dry = self.install(v1, "--dry-run")
        step = self.step(dry, "herdr")
        self.assertTrue(step["changes"])
        self.assertIn("install.sh --fetch --version v0.4.0", step["action"])
        self.assertEqual(self.entry_calls(), [])
        out = self.install(v1)
        self.assertTrue(out["ok"], dump_steps(out))
        self.assertEqual(self.entry_calls(), [f"--fetch --version v0.4.0 | state={self.state_home} | base="])
        self.assertEqual(self.backups(self.pinned.parent, "herdr"), [])
        self.assert_link_made()
        self.assertEqual(self.record()[2], "1" * 40)
        # 环境里设了发布页前缀：原样传下去，config.json 里的不盖它
        self.pinned.unlink()
        self.write_json(self.config, dict(self.load(self.config), release_base="https://mirror.example.invalid/releases"))
        self.install(v1, env=dict(self.entry_env, DROVER_RELEASE_BASE="file:///srv/drover"))
        self.assertEqual(self.entry_calls()[1:], [f"--fetch --version v0.4.0 | state={self.state_home} | base=file:///srv/drover"])

    def test_fetch_that_does_not_fix_it_fails_the_step(self) -> None:
        """取回来的还是对不上、入口自己失败：herdr 这一项失败（退出码 1），不给对不上的那份建软链，不记 installed_commit，
        drover 自己的入口照样装；发布页好了以后重跑接得上。"""
        v1 = self.make_pkg()
        self.put_bundled(self.bad)
        still_bad = self.tmp / "still-bad-herdr"
        still_bad.write_bytes(self.bad + b"# again\n")
        out = self.install(v1, rc=1, env=dict(self.entry_env, FAKE_ENTRY_SOURCE=str(still_bad)))
        result = self.step(out, "herdr")["result"]
        self.assertTrue(result.startswith("失败"), result)
        self.assertIn("校验值", result)
        self.assertFalse(self.herdr_link.exists() or self.herdr_link.is_symlink())
        self.assertIsNone(self.record()[2])
        self.assert_link(self.pkg_dir, v1)
        out = self.install(v1, rc=1, env=dict(self.entry_env, FAKE_ENTRY_RC="4"))
        self.assertIn("连不上发布页", self.step(out, "herdr")["result"])
        self.assertIn(f"网络好了用同样的参数重跑一次 {RERUN}", self.step(out, "herdr")["note"])
        self.assertIsNone(self.record()[2])
        out = self.install(v1)
        self.assertTrue(out["ok"], dump_steps(out))
        self.assert_link_made()
        self.assertEqual(self.record()[2], "1" * 40)

    def test_package_without_checksum_for_this_system_fails_the_step(self) -> None:
        """RELEASE.json 里没有这个系统的校验值：核对不了，herdr 这一项失败；不调入口，也不回落到官方安装脚本。"""
        v1 = self.make_pkg(sums={"plan9-mips": "0" * 64})
        self.put_bundled(self.good)
        out = self.install(v1, rc=1)
        step = self.step(out, "herdr")
        self.assertFalse(step["changes"])
        self.assertIn(HERDR_PLATFORM, step["state"])
        self.assertTrue(step["action"].endswith(f"再重跑 {RERUN}"), step["action"])  # 发布包固定 release：不带 copy 那句
        # --check 依赖栏：发布包不跑官方安装脚本，不说"加 --install-deps 会替你装"
        hint = self.herdr_row(self.pkg(v1, "--check", rc=1, env=self.entry_env))["hint"]
        self.assertIn("自己装一份命令行版", hint)
        self.assertNotIn("--install-deps", hint)
        self.assertEqual(self.entry_calls(), [])
        self.assertFalse(self.herdr_link.exists() or self.herdr_link.is_symlink())

    def check_deps_text(self, root: Path) -> str:
        """跑 root 这份包里的 install.py --check（缺 herdr，退出码 1），返回文字输出里"依赖："那一栏。"""
        text = self.run_install("--check", rc=1, env=self.entry_env, script=root / "install.py").stdout
        return text.split("依赖：\n", 1)[1].split("\n\n", 1)[0]

    def test_check_with_desktop_app_does_not_say_install_cli_herdr(self) -> None:
        """机器上有桌面版 Herdr、自带那份核对不过（被换过、不在）时 --check：依赖栏 herdr 那一行不叫人另装命令行版——发布包
        的 herdr 跟着包走，装法那一行给完整的重跑命令；提示照旧说明桌面版和命令行版是两个程序（同计划里 herdr 那一项）。
        清单核对不了（没有这个系统的校验值）时装法说自己装一份，提示同样不说另装。"""
        v1 = self.make_pkg()
        self.put_bundled(self.good)
        self.install(v1)
        (self.home / "Applications" / "Herdr.app").mkdir(parents=True)
        self.pinned.write_bytes(self.bad)
        replaced = self.check_deps_text(v1)
        self.pinned.unlink()
        for deps in (replaced, self.check_deps_text(v1)):
            self.assertIn("提示：这台机器上有桌面版 Herdr（~/Applications/Herdr.app）", deps)
            for words in DESKTOP_WORDS:
                self.assertIn(words, deps)
            self.assertNotIn("另装", deps)
            self.assertIn(f"重跑 install（{RERUN}，或 ~/.drover/bin/drover update）会处理", deps)
        manifest = self.load(v1 / "RELEASE.json")
        self.write_json(v1 / "RELEASE.json", dict(manifest, herdr=dict(manifest["herdr"], sha256={})))
        unpinned = self.check_deps_text(v1)
        self.assertIn("自己装一份命令行版", unpinned)
        self.assertNotIn("另装", unpinned)
        self.assertEqual(self.entry_calls(), [])

    def test_own_herdr_on_path_leaves_bundled_alone(self) -> None:
        """PATH 上有自己的 herdr：用它；自带那份不核对（对不上也不管）、不建软链、目录不进 PATH。"""
        v1 = self.make_pkg()
        self.put_bundled(self.bad)
        out = self.install(v1, env=dict(self.env, **self.entry_vars))
        self.assertTrue(out["ok"], dump_steps(out))
        self.assertNotIn("自带", self.step(out, "herdr")["state"])
        self.assertEqual(self.entry_calls(), [])
        self.assertEqual(self.pinned.read_bytes(), self.bad)
        self.assertEqual(self.backups(self.pinned.parent, "herdr"), [])
        self.assertFalse(self.herdr_link.exists() or self.herdr_link.is_symlink())
        self.assertFalse((self.home / ".zshrc").exists())
        steps = "\n".join(out["next_steps"])
        self.assertIn("herdr server stop", steps)
        self.assertNotIn(HERDR_STOP_FULL, steps)

    def test_path_block_puts_bundled_dir_last(self) -> None:
        """同意往 shell 配置加 PATH 时：自带 herdr 的目录加在 PATH 末尾（以后自己装了 herdr，敲到的是自己那份），别的目录
        照旧加在最前；不再为 herdr 加官方安装目录；重跑不重复加。加了之后"下一步"里 herdr 按名字敲。"""
        v1 = self.make_pkg()
        self.put_bundled(self.good)
        out = self.install(v1, "--install-deps")
        self.assertTrue(out["ok"], dump_steps(out))
        text = (self.home / ".zshrc").read_text()
        self.assertIn('*) export PATH="$PATH:$HOME/.drover/tools/herdr/bin" ;;', text)
        self.assertIn('*) export PATH="$HOME/.drover/bin:$PATH" ;;', text)
        self.assertNotIn(".local/bin", text)
        self.assertNotIn(HERDR_STOP_FULL, "\n".join(out["next_steps"]))
        again = self.install(v1, "--install-deps")
        self.assertFalse(self.step(again, "shell-path")["changes"])
        self.assertEqual((self.home / ".zshrc").read_text(), text)

    def test_uninstall_keeps_bundled_herdr(self) -> None:
        """卸载：~/.drover/tools 里别的都删，自带的 herdr 留着（删了会断掉正在跑的会话），和手动删法一起列在没删的工具里。"""
        v1 = self.make_pkg()
        self.put_bundled(self.good)
        self.install(v1)
        self.write(self.state_home / "tools" / "crapper" / "README", "假的验收工具\n")
        out = self.pkg(self.pkg_dir, "--uninstall", env=self.entry_env)
        self.assertTrue(out["ok"], dump_steps(out))
        self.assertEqual([p.name for p in (self.state_home / "tools").iterdir()], ["herdr"])
        self.assert_link_made()
        self.assertIn("herdr", self.step(out, "quality-tools")["action"])
        kept = [d for d in out["kept_deps"] if d["path"] == "~/.drover/tools/herdr"]
        self.assertEqual(len(kept), 1, out["kept_deps"])
        self.assertIn(HERDR_STOP_FULL, kept[0]["remove"])
        self.assertIn("rm -rf ~/.drover/tools/herdr", kept[0]["remove"])

    def test_git_form_uses_leftover_bundled_link(self) -> None:
        """git 形态（从发布包改回来的机器）：软链 ~/.drover/tools/herdr/bin/herdr 在就算有 herdr，只认不核对，不跑官方安装脚本。"""
        self.put_bundled(self.good)
        self.herdr_link.parent.mkdir()
        os.symlink(Path("..") / HERDR_PIN / "herdr", self.herdr_link)
        out = self.install_json("--host", "claude", *self.ws_args(), env=self.noherdr_env)
        self.assertTrue(out["ok"], dump_steps(out))
        self.assertFalse(self.step(out, "herdr")["changes"])
        self.assertEqual(self.claude_skill.read_text(), FAKE_SKILL)
        self.assertEqual(self.record()[2], InstalledCommitTests.pkg_head())
        self.assertTrue(self.install_json("--check", env=self.noherdr_env)["ok"])

    def test_git_form_without_the_link_still_plans_official_installer(self) -> None:
        """git 形态、没有 herdr（版本目录里有程序但软链不在，也不算）：和原来一样，计划里是官方安装命令；非交互又没带
        --install-deps 只给命令，这一项算没装上（退出码 1）。"""
        self.put_bundled(self.good)
        dry = self.install_json("--dry-run", "--host", "claude", *self.ws_args(), rc=1, env=self.official_env())
        step = self.step(dry, "herdr")
        self.assertIn("https://herdr.dev/install.sh", step["action"] + step["note"])
        self.assertFalse(self.herdr_link.exists() or self.herdr_link.is_symlink())


# ---------------------------------------------------------------- relink：换软链的指向


# 子进程里把 install.py 当模块载入、直接调 relink 的脚本开头。参数：install.py、软链、两个目标目录；开头先把软链指向第一个。
RELINK_PROBE_HEAD = '''import importlib.machinery, importlib.util, json, os, sys, threading
from pathlib import Path

loader = importlib.machinery.SourceFileLoader("drover_install_probe", sys.argv[1])
spec = importlib.util.spec_from_loader("drover_install_probe", loader)
inst = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = inst  # install.py 里有 dataclass，加载时要能从 sys.modules 找到自己
loader.exec_module(inst)
dest, a, b = (Path(p) for p in sys.argv[2:5])
inst.relink(dest, a)
'''

# 一个线程不停地经软链 os.stat，主线程用 relink 在两个目标之间来回换（第 5 个参数是几轮，一轮换两次）。
RELINK_RACE_PROBE = RELINK_PROBE_HEAD + '''
names = {os.stat(p).st_ino: p.name for p in (a, b)}
out = {"reads": 0, "missing": 0}
seen, reading, done = set(), threading.Event(), threading.Event()


def read():
    reading.set()
    while not done.is_set():
        try:
            seen.add(str(names.get(os.stat(dest).st_ino)))
        except FileNotFoundError:
            out["missing"] += 1
        out["reads"] += 1


reader = threading.Thread(target=read)
reader.start()
reading.wait()
for _ in range(int(sys.argv[5])):
    inst.relink(dest, b)
    inst.relink(dest, a)
done.set()
reader.join()
print(json.dumps(dict(out, seen=sorted(seen), left=sorted(p.name for p in dest.parent.iterdir()))))
'''

# 把临时软链盖到原位置的那一步被系统拒绝（改名的两个系统调用都换成报错的）。
RELINK_REFUSED_PROBE = RELINK_PROBE_HEAD + '''
def refuse(src, dst):
    raise OSError("injected: rename refused")


os.replace = os.rename = refuse
try:
    inst.relink(dest, b)
    error = None
except OSError as exc:
    error = str(exc)
print(json.dumps({"error": error, "points_to": os.readlink(dest), "left": sorted(p.name for p in dest.parent.iterdir())}))
'''


class RelinkTests(InstallTestBase):
    """install.py 的 relink 本身：~/.drover/pkg 换版本、别的入口软链换指向都经它。子进程里把 install.py 当模块载入直接调，
    只动用例临时目录里的东西。"""

    # 一轮换两次。证据目录的 relink_race_calibrate.py 实测：先删再建的写法 300 轮里读的一方扑空约一万次（十遍，每遍都是），
    # relink 一次没有；relink 跑 300 轮不到半秒。
    ROUNDS = 300

    def run_probe(self, body: str, *extra: str) -> dict:
        self.root = self.tmp / "relink"
        for name in ("a", "b"):
            (self.root / name).mkdir(parents=True)
        probe = self.tmp / "relink_probe.py"
        probe.write_text(body)
        argv = [sys.executable, str(probe), str(INSTALL), *(str(self.root / n) for n in ("pkg", "a", "b")), *extra]
        p = subprocess.run(argv, env=self.env, cwd=str(self.tmp), capture_output=True, text=True, timeout=120)
        self.assertEqual(p.returncode, 0, p.stderr)
        return json.loads(p.stdout)

    def test_reader_never_misses_while_link_swaps_between_targets(self) -> None:
        """软链换软链是原子的：另一边在两个目标之间来回换的时候，经软链读的一方每次读到的不是旧的就是新的，一次都没扑空。
        更新时正在跑的 watch、heavy、看板一直经 ~/.drover/pkg 读文件，靠的就是这一条（先删再建的写法过不了这条用例）。"""
        out = self.run_probe(RELINK_RACE_PROBE, str(self.ROUNDS))
        self.assertEqual(out["missing"], 0, out)
        self.assertEqual(out["seen"], ["a", "b"], out)  # 两个目标都读到过，没读到别的东西
        self.assertGreaterEqual(out["reads"], self.ROUNDS, out)  # 读的一方确实一直在读
        self.assert_link(self.root / "pkg", self.root / "a")
        self.assertEqual(out["left"], ["a", "b", "pkg"], out)  # 旁边不留临时软链

    def test_refused_swap_raises_and_leaves_no_temp_link(self) -> None:
        """盖上去的那一步失败：错误原样抛给调用方，旁边不留临时软链，原来的软链没动。"""
        out = self.run_probe(RELINK_REFUSED_PROBE)
        self.assertEqual(out["error"], "injected: rename refused", out)
        self.assertEqual(out["left"], ["a", "b", "pkg"], out)
        self.assertEqual(out["points_to"], str(self.root / "a"), out)


if __name__ == "__main__":
    unittest.main(verbosity=2)

