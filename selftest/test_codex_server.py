"""命令跑在 Codex 的 app-server（共享后台服务、桌面版 Codex）下时，drover 不拿环境里的 HERDR_* 认调用方。

不带 --no-daemon 的 Codex 界面把命令交给共享后台服务执行：命令是后台服务的子进程，用的是后台服务启动时的环境（官方
codex-rs/app-server-daemon/README.md："Shared clients use the environment inherited when the daemon started"），不是界面
所在 pane 的。两种坏法：后台服务在 Herdr 外起的，环境里没有 HERDR_*（drover 以前说"不在 Herdr 里、运行 drover start"，
人明明在 Herdr 里）；在别的 pane 里起的，HERDR_PANE_ID 是那个 pane（drover 以前悄悄认错：改别的 pane 的名字、按它记已读、
按它的宿主起编排者、把焦点挪走）。现在祖先链里有 Codex 的 app-server 就一律不认，报一句说明原因和怎么恢复的话，reason 是
codex_server。drover 自己起的 Codex（--no-daemon，服务在界面进程里）、Claude Code、普通终端照旧。

祖先链用 PATH 里的假 ps（FAKE_PS）：按 chain.json 里的命令行答 ps -p，从近到远；null 是 ps 用不了（Codex 沙箱里）。
命令行的样子照本机真实进程（ps 只读核对）：受管后台服务、它的 pid-update-loop、桌面版的 app-server 和 code-mode-host、
herdr 的 pane（herdr server → 登录 shell）、npm 装的 codex（node …/bin/codex 再起原生二进制）。
"""

from __future__ import annotations

import json
import sys
import unittest

from selftest_support import DroverTestCase

FAKE_PS = """#!{python}
# 假 ps（test_codex_server.py）：只答 drover 读祖先链时问的 ps -p <pid> -ww -o ppid=,command=。调用它的进程（drover）的
# 祖先是 chain.json 里的命令行（从近到远）；内容是 null 时像 Codex 沙箱里那样执行失败。
import json, os, sys
chain = json.load(open({chain!r}))
if chain is None:
    sys.exit(1)
pids = [os.getppid()] + [4000001 + i for i in range(len(chain))]
commands = ["python3 drover"] + chain
pid = int(sys.argv[sys.argv.index("-p") + 1])
if pid not in pids:
    sys.exit(1)
i = pids.index(pid)
print("%6d %s" % ((pids + [1])[i + 1], commands[i]))
"""

RELEASES = "/Users/u/.codex/packages/app-server-daemon/releases/0.174.0-aarch64-apple-darwin/bin/codex"
DAEMON = f"{RELEASES} app-server --listen unix:// --analytics-default-enabled --managed-daemon"
DAEMON_LOOP = f"{RELEASES} app-server daemon pid-update-loop"
APP = "/Applications/ChatGPT.app/Contents"
DESKTOP = (f"{APP}/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex -c features.code_mode_host=true app-server "
           "--analytics-default-enabled")
DESKTOP_HELPER = (f"{APP}/Frameworks/Codex Framework.framework/Versions/158.0.8127.108/Helpers/Codex (Aperitif).app/"
                  "Contents/MacOS/Codex (Aperitif) --type=utility --utility-sub-type=node.mojom.NodeService")
CODE_MODE_HOST = f"{APP}/Resources/codex-cli/bin/codex-code-mode-host --listen grpc+stdio://"
COMMAND_SHELL = "/bin/zsh -lc ~/.drover/bin/drover main-register"
PANE_SHELL = "-zsh"
HERDR_SERVER = "/opt/homebrew/opt/herdr/bin/herdr server"
NPM_BIN = "/Users/u/.local/state/fnm_multishells/1_1/bin/codex"
NPM_NATIVE = ("/Users/u/.local/share/fnm/node-versions/v22/installation/lib/node_modules/@openai/codex/node_modules/"
              "@openai/codex-darwin-arm64/vendor/aarch64-apple-darwin/bin/codex")
# drover start / orch-start / agent-start 起 Codex 的参数（bin/drover 的 CODEX_BASE_ARGS 带 --no-daemon）
DROVER_CODEX = "-s danger-full-access --no-daemon --no-alt-screen -c check_for_update_on_startup=false"

CHAINS = {
    # 坏的：命令跑在 app-server 下
    "受管后台服务": [COMMAND_SHELL, DAEMON, DAEMON_LOOP],
    "桌面版 Codex": [COMMAND_SHELL, CODE_MODE_HOST, DESKTOP, DESKTOP_HELPER, f"{APP}/MacOS/ChatGPT"],
    # 照旧的：命令是 pane 里那个界面的子进程
    "drover 起的 Codex": [COMMAND_SHELL, f"codex {DROVER_CODEX}", PANE_SHELL, HERDR_SERVER],
    "npm 装的 Codex": [COMMAND_SHELL, f"{NPM_NATIVE} {DROVER_CODEX}", f"node {NPM_BIN} {DROVER_CODEX}", PANE_SHELL,
                     HERDR_SERVER],
    "提示词里有 app-server 的 Codex": [COMMAND_SHELL, "codex --no-daemon fix the app-server port", PANE_SHELL,
                                     HERDR_SERVER],
    "Claude Code": [COMMAND_SHELL, "claude --model opus --permission-mode acceptEdits", PANE_SHELL, HERDR_SERVER],
    "ps 用不了": None,
}
SERVERS = ("受管后台服务", "桌面版 Codex")
CLIENTS = ("drover 起的 Codex", "npm 装的 Codex", "提示词里有 app-server 的 Codex", "Claude Code", "ps 用不了")

START_CMD = "~/.drover/bin/drover start"
# 新报错里每次都要说到的：是什么（共享后台服务、命令不在窗格里跑）、怎么办（退出后重新起、主会话起在哪；要接着对话用
# fork：退出后原来那份还被后台服务占着，resume 打不开；桌面版怎么办）
PHRASES = ("Codex 的共享后台服务", "不在 Herdr 的窗格里", "drover 认不出它是哪个窗口", f"{START_CMD} --kind codex",
           "在主工作台起", "焦点", "codex fork --no-daemon -s danger-full-access", "resume 打不开",
           f"在终端里运行 {START_CMD}")
# 后台服务启动时的环境（情况 2）：在另一个 pane 里起的，记着那个 pane（用户的 Claude Code 主会话）
OTHER_PANE = {"HERDR_ENV": "1", "HERDR_PANE_ID": "w1Z:p1", "HERDR_WORKSPACE_ID": "w1Z"}
# 照旧的那几种：命令确实在这个 pane 里跑
OWN_PANE = {"HERDR_ENV": "1", "HERDR_PANE_ID": "w2:p1", "HERDR_WORKSPACE_ID": "w2"}
ENVS = {"没有 HERDR_*": {}, "HERDR_PANE_ID 是别的 pane": OTHER_PANE}


class CodexServerTests(DroverTestCase):
    def setUp(self) -> None:
        super().setUp()
        self.chain_file = self.tmp / "chain.json"
        ps = self.fakebin / "ps"
        ps.write_text(FAKE_PS.format(python=sys.executable, chain=str(self.chain_file)))
        ps.chmod(0o755)
        state = self.herdr_state()
        # w1Z:p1 是用户的 Claude Code 主会话（还没名字），w2:p1 是这个 Codex 界面真正所在的 pane
        state["panes"] = {"w1Z:p1": {"agent": "claude", "session": "s-main"}, "w2:p1": {"agent": "codex"}}
        state["workspaces"] = [{"workspace_id": "w1Z", "label": "main"}, {"workspace_id": "w2", "label": "work"}]
        self.set_herdr_state(state)

    def chain(self, name: str) -> None:
        self.chain_file.write_text(json.dumps(CHAINS[name]))

    def assert_codex_server(self, out: dict) -> None:
        """新报错：reason 是 codex_server，话里该说的都说了，一行"""
        self.assertEqual((out["ok"], out.get("reason")), (False, "codex_server"), out)
        for phrase in PHRASES:
            self.assertIn(phrase, out["error"])
        self.assertNotIn("\n", out["error"])

    def server_cases(self) -> list:
        """两种 app-server × 两种环境（没有 HERDR_*、HERDR_PANE_ID 是别的 pane）：(app-server, 环境的说法, 环境)。"""
        return [(server, label, env) for server in SERVERS for label, env in ENVS.items()]

    def under(self, server: str) -> None:
        """这条命令跑在 server 下；清掉之前的 herdr 调用记录。"""
        self.chain(server)
        (self.fakebin / "herdr-calls.log").unlink(missing_ok=True)

    # ---- 跑在 app-server 下：拒绝，不做任何按 pane 的动作

    def test_main_register_refused(self) -> None:
        """main-register：报新错；不调 herdr（别的 pane 不会被改名）、不写 main-session.json、不记载入时的规则"""
        for server, label, env in self.server_cases():
            with self.subTest(server=server, env=label):
                self.under(server)
                self.assert_codex_server(self.drover_json("main-register", rc=1, env=env))
                self.assertEqual(self.herdr_calls(), [])
                self.assertNotIn("name", self.herdr_state()["panes"]["w1Z:p1"])
                self.assertFalse((self.state / "main-session.json").exists())
                self.assertFalse((self.state / "main-rules.json").exists())

    def test_thread_id_in_fork_command(self) -> None:
        """环境里有 Codex 的会话 ID（CODEX_THREAD_ID）：接着对话的命令里直接填上它"""
        self.chain("受管后台服务")
        out = self.drover_json("main-register", rc=1, env={"CODEX_THREAD_ID": "019b-thread"})
        self.assertIn("codex fork --no-daemon -s danger-full-access 019b-thread", out["error"])

    def test_preflight_refused(self) -> None:
        """preflight：报新错（编排者把它原样转给用户），不往下查"""
        for server, label, env in self.server_cases():
            with self.subTest(server=server, env=label):
                self.under(server)
                self.assert_codex_server(self.drover_json("preflight", rc=1, env=env))
                self.assertEqual(self.herdr_calls(), [])

    def test_orch_start_does_not_take_other_panes_kind(self) -> None:
        """orch-start 没写 --kind：不拿环境里那个 pane（用户的 Claude Code 主会话）的宿主当调用方的，报新错；
        明确给了 --kind 的照常"""
        request = self.tmp / "request.md"
        request.write_text("# 请求\n\n用户原话：测试\n")
        skill = self.home / ".codex" / "skills" / "drover" / "SKILL.md"  # codex 编排者要的入口（orch-start 只看在不在）
        skill.parent.mkdir(parents=True)
        skill.write_text("---\nname: drover\n---\n")
        orch = ("orch-start", "--slug", "t1", "--name", "orch-t1", "--request-file", str(request), "--dry-run")
        for server, label, env in self.server_cases():
            with self.subTest(server=server, env=label):
                self.under(server)
                self.assert_codex_server(self.drover_json(*orch, rc=1, env=env))
                out = self.drover_json(*orch, "--kind", "codex", env=env)
                self.assertEqual((out["kind"], out["kind_source"]), ("codex", "explicit"))

    def test_rollup_and_rules_not_marked_read(self) -> None:
        """drover rollup、drover rules：环境里的 pane 正好是登记的主会话，也不算主会话读的；开头一行写新报错，内容照样输出"""
        (self.state / "t-a").mkdir()
        (self.state / "t-a" / "rollup.md").write_text("# t-a\n状态：等你决定\n## 需要你决定\n- 选 A 还是 B\n")
        (self.work / "AGENTS.md").write_text("<!-- drover:routing:begin -->\n# drover 路由规则\n- 第一条\n"
                                             "<!-- drover:routing:end -->\n")
        (self.state / "main-session.json").write_text(json.dumps({"session_id": None, "pane_id": "w1Z:p1"}))
        for args in (("rollup", "--slug", "t-a"), ("rules",)):
            for server, label, env in self.server_cases():
                with self.subTest(command=args[0], server=server, env=label):
                    self.under(server)
                    lines = self.drover(*args, env=env).stdout.splitlines()
                    self.assertTrue(lines[0].startswith("# 不是主会话（这个 Codex 会话连着 Codex 的共享后台服务"), lines[0])
                    self.assertGreater(len(lines), 1)
                    self.assertFalse((self.state / "main-seen.json").exists())
                    self.assertFalse((self.state / "main-rules.json").exists())

    def test_start_refused(self) -> None:
        """drover start：报新错；不聚焦、不起主会话、不接界面（一条 herdr 命令都不发）"""
        (self.state / "drover-install.json").write_text(json.dumps({"hosts": ["codex"], "mode": "copy"}))
        for server, label, env in self.server_cases():
            with self.subTest(server=server, env=label):
                self.under(server)
                self.assert_codex_server(self.drover_json("start", rc=1, env=env))
                self.assertEqual(self.herdr_calls(), [])
                self.assertNotIn("focus", self.herdr_state())

    # ---- 不在 app-server 下：照旧

    def test_clients_register_as_before(self) -> None:
        """drover 起的 Codex（含 npm 装的）、提示词里带 app-server 字样的 Codex、Claude Code、ps 用不了：照旧按环境里的
        pane 登记"""
        for name in CLIENTS:
            with self.subTest(chain=name):
                self.chain(name)
                self.set_herdr_state({**self.herdr_state(), "panes": {"w2:p1": {"agent": "codex"}}})
                out = self.drover_json("main-register", env=OWN_PANE)
                self.assertEqual((out["action"], out["pane_id"]), ("renamed", "w2:p1"))
                self.assertEqual(self.herdr_state()["panes"]["w2:p1"]["name"], "drover")

    def test_plain_terminal_as_before(self) -> None:
        """Herdr 外的普通终端（不在 app-server 下、没有 HERDR_*）：还是原来那句"不在 Herdr 的 pane 里"，reason not_in_herdr"""
        self.chain_file.write_text(json.dumps(["-zsh", "login -pfl u /bin/zsh -c exec -la zsh /bin/zsh"]))
        out = self.drover_json("main-register", rc=1)
        self.assertEqual(out["reason"], "not_in_herdr")
        self.assertTrue(out["error"].startswith("不在 Herdr 的 pane 里"), out["error"])
        self.assertNotIn("共享后台服务", out["error"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
