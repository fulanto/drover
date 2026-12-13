#!/usr/bin/env python3
"""install.py 往 shell 配置里加的 codex 函数（Herdr 窗口里手敲的 codex 自动加 --no-daemon）的测试：
python3 tests/test_codex_shell.py

复用 tests/test_install.py 的 InstallTestBase（临时 HOME、假 herdr、"禁止安装"的安装命令）。PATH 最前面放一个假 codex，
codex 宿主的命令行算已装、不会去装它。函数本身的行为用真的 zsh / bash 核对：source 装出来的那一段，PATH 最前面放一个只
打印参数的假 codex。绝不起真的 codex、不碰真实 HOME 的 shell 配置。
"""

from __future__ import annotations

import os
import platform
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_install import INSTALL, InstallTestBase, place_fake  # noqa: E402

BEGIN = "# >>> drover codex >>>"
END = "# <<< drover codex <<<"
PATH_BEGIN = "# >>> drover PATH >>>"
KEY = "codex-shell"
LABEL = "Herdr 窗口里手敲的 codex 自动加 --no-daemon"
# 提示里给的修法：只装 codex 那几项（不带 --host 会按本机自动判断宿主，有 ~/.claude 的机器会被多装一套 Claude Code 的）
FIX = "python3 ~/.drover/pkg/install.py --host codex（copy 方式装的再加 --mode copy）"
# 后果：手敲的 codex 连上共享后台服务，drover 认不出它在哪个窗口
CONSEQUENCE = "共享后台服务"
ORIGINAL = "# 我的 zshrc\nalias ll='ls -l'\n"
ONE_ASK = "这次不装东西，只有一处要改：往 ~/.zshrc 末尾加一段带 drover 标记的 codex 函数"


class CodexShellBase(InstallTestBase):
    def setUp(self) -> None:
        super().setUp()
        place_fake(self.fakebin / "codex", "#!/bin/sh\nexit 0\n")  # codex 命令行算已装：不计划安装它
        self.zshrc = self.home / ".zshrc"

    def block_of(self, text: str) -> str:
        """text 里 drover codex 那一段（含上下两行标记）；没有是空串。"""
        if BEGIN not in text:
            return ""
        start = text.index(BEGIN)
        return text[start:text.index(END, start) + len(END)]

    def install_pty(self, *args: str, answers: list) -> tuple:
        return self.pty_run([sys.executable, str(INSTALL), *args, *self.ws_args()], self.env, answers)


# ---------------------------------------------------------------- 写不写、问不问

class CodexShellInstallTests(CodexShellBase):
    def test_interactive_asks_once_writes_block_and_backup(self) -> None:
        """交互终端、选了 codex 宿主：和装依赖同一次同意里问；答应了往 ~/.zshrc 末尾加一段（改前备份、记进安装记录）；
        再跑不问、不叠加、不再备份"""
        self.zshrc.write_text(ORIGINAL)
        rc, text, answered = self.install_pty("--host", "codex", answers=[(b"[Y/n]", "")])
        self.assertEqual((rc, answered), (0, 1), text[-2000:])
        self.assertEqual(text.count("[Y/n]"), 1, text[-2000:])
        for words in (ONE_ASK, "现在加吗？[Y/n]", "--no-daemon"):
            self.assertIn(words, text)
        content = self.zshrc.read_text()
        self.assertTrue(content.startswith(ORIGINAL + "\n" + BEGIN + "\n"), content)
        self.assertEqual((content.count(BEGIN), content.count(END)), (1, 1))
        self.assertTrue(content.endswith(END + "\n"), content[-200:])
        self.assertEqual([b.read_text() for b in self.backups(self.home, ".zshrc")], [ORIGINAL])
        self.assertEqual(self.load(self.state)["codex_block"], str(self.zshrc))

        rc, text, answered = self.install_pty("--host", "codex", answers=[])
        self.assertEqual(rc, 0, text[-2000:])
        self.assertNotIn("[Y/n]", text)
        self.assertEqual(self.zshrc.read_text(), content)
        self.assertEqual(len(self.backups(self.home, ".zshrc")), 1)
        step = self.step(self.install_json("--host", "codex"), KEY)
        self.assertEqual((step["changes"], step["level"], step["path"]), (False, "ok", "~/.zshrc"))

    def test_interactive_no_writes_nothing(self) -> None:
        """答 n：不写、不备份，只记警告，提示里有后果和修法"""
        self.zshrc.write_text(ORIGINAL)
        rc, text, answered = self.install_pty("--host", "codex", answers=[(b"[Y/n]", "n")])
        self.assertEqual((rc, answered), (0, 1), text[-2000:])
        self.assertEqual(self.zshrc.read_text(), ORIGINAL)
        self.assertEqual(self.backups(self.home, ".zshrc"), [])
        self.assertIn("你选了不加", text)
        self.assertNotIn("codex_block", self.load(self.state))

    def test_install_deps_writes_once(self) -> None:
        """--install-deps：直接写；跑两次只有一段"""
        self.zshrc.write_text(ORIGINAL)
        out = self.install_json("--install-deps", "--host", "codex", *self.ws_args())
        self.assertTrue(self.step(out, KEY)["result"].startswith("完成"), self.step(out, KEY))
        first = self.zshrc.read_text()
        again = self.install_json("--install-deps", "--host", "codex")
        self.assertFalse(self.step(again, KEY)["changes"])
        self.assertEqual(self.zshrc.read_text(), first)
        self.assertEqual(first.count(BEGIN), 1)
        self.assertEqual(len(self.backups(self.home, ".zshrc")), 1)

    def test_non_interactive_json_only_hints(self) -> None:
        """非交互（drover update 跑的就是 install.py --json --mode link --host …）：不写、不备份，警告里写后果和修法"""
        self.zshrc.write_text(ORIGINAL)
        out = self.install_json("--mode", "link", "--host", "codex", *self.ws_args())
        self.assertTrue(out["ok"])
        step = self.step(out, KEY)
        self.assertEqual((step["changes"], step["level"], step["backup"]), (False, "warn", None))
        self.assertIn(CONSEQUENCE, step["note"])
        self.assertIn(FIX, step["note"])
        self.assertTrue(any(n.startswith(LABEL + "：") for n in out["notes"]), out["notes"])
        self.assertEqual(self.zshrc.read_text(), ORIGINAL)
        self.assertEqual(self.backups(self.home, ".zshrc"), [])

    def test_claude_only_never_plans_it(self) -> None:
        """只选 Claude Code：没有这一项，--install-deps 也不写"""
        self.zshrc.write_text(ORIGINAL)
        out = self.install_json("--install-deps", "--host", "claude", *self.ws_args())
        self.assertEqual([s for s in out["steps"] if s["key"] == KEY], [])
        self.assertEqual(self.zshrc.read_text(), ORIGINAL)
        check = self.install_json("--check")
        self.assertEqual([s for s in check["steps"] if s["key"] == KEY], [])

    def test_stale_block_needs_consent(self) -> None:
        """段落是旧版本：和没有一样，非交互只提示、不改；--install-deps 原地换掉，前后内容不动"""
        old = f"{BEGIN}\n# 旧版\nfunction codex {{ command codex \"$@\"; }}\n{END}\n"
        self.zshrc.write_text(ORIGINAL + "\n" + old + "export EDITOR=vim\n")
        before = self.zshrc.read_text()
        step = self.step(self.install_json("--host", "codex", *self.ws_args()), KEY)
        self.assertEqual((step["changes"], step["level"]), (False, "warn"))
        self.assertIn("旧", step["state"])
        self.assertEqual(self.zshrc.read_text(), before)
        self.install_json("--install-deps", "--host", "codex")
        after = self.zshrc.read_text()
        self.assertEqual(after.count(BEGIN), 1)
        self.assertNotIn("# 旧版", after)
        self.assertTrue(after.startswith(ORIGINAL + "\n" + BEGIN + "\n"), after)
        self.assertTrue(after.endswith(END + "\nexport EDITOR=vim\n"), after[-200:])

    def test_which_rc_file(self) -> None:
        """写哪个文件和 PATH 那一段一样（shell_rc）：bash 在 macOS 上是 ~/.bash_profile，Linux 上是 ~/.bashrc；
        fish 这类认不出的 shell 只提示（自己敲 codex --no-daemon），不算警告"""
        def codex_step(shell: str) -> dict:
            env = dict(self.env, SHELL=shell)
            return self.step(self.install_json("--dry-run", "--install-deps", "--host", "codex", *self.ws_args(),
                                               env=env), KEY)
        bash = codex_step("/bin/bash")
        self.assertEqual(bash["path"], "~/.bash_profile" if platform.system() == "Darwin" else "~/.bashrc")
        self.assertTrue(bash["changes"])
        fish = codex_step("/opt/homebrew/bin/fish")
        self.assertEqual((fish["changes"], fish["level"]), (False, "ok"))
        self.assertIn("codex --no-daemon", fish["note"])
        self.assertFalse(self.zshrc.exists())


# ---------------------------------------------------------------- --check

class CodexShellCheckTests(CodexShellBase):
    def test_check_warns_with_fix_then_ok(self) -> None:
        """选了 codex 宿主却没有这一段：--check 给提示项（!），说明后果和修法（带 --host codex）；不影响"安装完整"和退出码。
        加上之后是 ✓"""
        self.install_json("--host", "codex", *self.ws_args())  # 非交互：没写
        out = self.install_json("--check")
        self.assertTrue(out["ok"])
        verdicts = dict(zip([s["key"] for s in out["steps"]], out["verdicts"]))
        self.assertEqual(verdicts[KEY], "warn")
        text = self.run_install("--check").stdout
        self.assertIn(f"[!] {LABEL}  ~/.zshrc", text)
        hint = next(line for line in text.splitlines() if line.strip().startswith("提示：") and FIX in line)
        self.assertIn(CONSEQUENCE, hint)
        self.assertIn("开新终端", hint)
        self.assertIn("结果：安装完整；有提示：", text)
        self.assertIn(LABEL, text[text.index("结果：安装完整；有提示："):])

        self.install_json("--install-deps", "--host", "codex")
        out = self.install_json("--check")
        verdicts = dict(zip([s["key"] for s in out["steps"]], out["verdicts"]))
        self.assertEqual(verdicts[KEY], "ok")
        self.assertIn(f"[✓] {LABEL}  ~/.zshrc", self.run_install("--check").stdout)


# ---------------------------------------------------------------- --uninstall

class CodexShellUninstallTests(CodexShellBase):
    def setUp(self) -> None:
        super().setUp()
        # ~/.drover/bin 不在 PATH 上：PATH 那一段也写进同一个文件，看卸载 codex 这一段时它原样留着
        dirs = [d for d in self.env["PATH"].split(os.pathsep) if d != str(self.state_home / "bin")]
        self.env["PATH"] = os.pathsep.join(dirs)

    def test_uninstall_codex_only_removes_its_block(self) -> None:
        """--uninstall --host codex（还留着 Claude Code）：只删 codex 那一段，PATH 那一段和其余内容一字不差；安装记录里去掉
        这一项。再全部卸载：文件回到装之前的样子（加上装完以后用户自己加的）"""
        self.zshrc.write_text(ORIGINAL)
        self.install_json("--install-deps", "--host", "both", *self.ws_args())
        text = self.zshrc.read_text()
        self.assertEqual((text.count(BEGIN), text.count(PATH_BEGIN)), (1, 1), text)
        self.zshrc.write_text(text + "export EDITOR=vim\n")  # 装完以后用户自己又加了一行
        out = self.install_json("--uninstall", "--host", "codex")
        self.assertTrue(out["ok"], out)
        self.assertEqual(self.zshrc.read_text(), self.expected_without_codex(text) + "export EDITOR=vim\n")
        self.assertIn(PATH_BEGIN, self.zshrc.read_text())
        record = self.load(self.state)
        self.assertNotIn("codex_block", record)
        self.assertEqual(record["path_block"], str(self.zshrc))
        self.install_json("--uninstall")
        self.assertEqual(self.zshrc.read_text(), ORIGINAL + "export EDITOR=vim\n")

    def expected_without_codex(self, text: str) -> str:
        """text 去掉 codex 那一段：它是追加在末尾的，追加时前面空了一行，一起去掉。"""
        block = self.block_of(text)
        self.assertTrue(text.endswith(block + "\n"), text[-300:])
        before = text[:-len(block + "\n")]
        return before[:-1] if before.endswith("\n\n") else before

    def test_full_uninstall_deletes_file_it_created(self) -> None:
        """~/.zshrc 是 install 新建的：两段都删掉后是空的，一并删掉"""
        self.install_json("--install-deps", "--host", "codex", *self.ws_args())
        text = self.zshrc.read_text()
        self.assertEqual((text.count(BEGIN), text.count(PATH_BEGIN)), (1, 1), text)
        self.assertTrue(self.install_json("--uninstall")["ok"])
        self.assertFalse(self.zshrc.exists())
        self.assertFalse(self.state.exists())

    def test_uninstall_claude_keeps_codex_block(self) -> None:
        """只撤 Claude Code：codex 那一段不动，记录还在"""
        self.zshrc.write_text(ORIGINAL)
        self.install_json("--install-deps", "--host", "both", *self.ws_args())
        text = self.zshrc.read_text()
        self.install_json("--uninstall", "--host", "claude")
        self.assertEqual(self.zshrc.read_text(), text)
        self.assertEqual(self.load(self.state)["codex_block"], str(self.zshrc))


# ---------------------------------------------------------------- 函数本身：真的 zsh / bash

# 打开对话界面的用法：Herdr 窗口里在最前面加一个 --no-daemon
TUI_USES = [[], ["修一下登录页的 bug"], ["-m", "gpt-5", "--search"], ["resume", "019a-abc"], ["fork", "019a-abc"],
            ["agents"], ["-s", "danger-full-access", "resume", "--last"]]
# 原样：非界面子命令（含别名 e、migrate-* 通配），已经带 --no-daemon / --remote 的（drover 自己起的、herdr 拉回的主会话）
KEPT_USES = [["exec", "跑一下测试"], ["e", "x"], ["login"], ["logout"], ["review"], ["mcp", "list"], ["app-server"],
             ["remote-control"], ["completion", "zsh"], ["migrate-rollouts"], ["help"], ["--no-daemon"],
             ["--no-daemon", "resume", "019a-abc"], ["resume", "--no-daemon", "019a-abc"],
             ["-s", "danger-full-access", "--no-daemon", "--no-alt-screen"], ["--remote", "ws://127.0.0.1:1"],
             ["--remote=unix:///tmp/x.sock", "resume", "--last"]]
# 只打印参数的假 codex：一行 ARGV，后面每个参数一个 [ ]
ARGV_CODEX = "#!/bin/sh\nprintf 'ARGV'\nfor a in \"$@\"; do printf ' [%s]' \"$a\"; done\nprintf '\\n'\n"


def shown(args: list) -> str:
    return "ARGV" + "".join(f" [{a}]" for a in args)


class CodexFunctionTests(CodexShellBase):
    """source 装出来的那一段（不是手抄的函数），在真的 zsh / bash 里调 codex，看假 codex 收到什么参数。"""

    def setUp(self) -> None:
        super().setUp()
        self.install_json("--install-deps", "--host", "codex", *self.ws_args())
        block = self.block_of(self.zshrc.read_text())
        self.assertTrue(block, self.zshrc.read_text())
        self.block_file = self.tmp / "block.sh"
        self.block_file.write_text(block + "\n")
        self.argv_bin = self.tmp / "argv-bin"
        self.argv_bin.mkdir()
        (self.argv_bin / "codex").write_text(ARGV_CODEX)
        (self.argv_bin / "codex").chmod(0o755)
        self.shells = {name: shutil.which(name) for name in ("zsh", "bash") if shutil.which(name)}
        self.assertTrue(self.shells, "没有 zsh 也没有 bash")

    def call(self, shell: str, args: list, herdr_env=None, before: str = "", after: str = "") -> str:
        """在 shell 里：before → source 那一段 → after → codex "$@"（参数原样传）。返回标准输出；报错就让用例失败。"""
        driver = self.tmp / "driver.sh"
        lines = (["shopt -s expand_aliases"] if shell == "bash" else []) + [before, f". '{self.block_file}'", after,
                                                                           'codex "$@"']
        driver.write_text("\n".join(lines) + "\n")
        argv = ([self.shells[shell], "-f"] if shell == "zsh" else [self.shells[shell], "--norc", "--noprofile"])
        env = {"PATH": os.pathsep.join([str(self.argv_bin), "/usr/bin", "/bin"]), "HOME": str(self.home)}
        if herdr_env is not None:
            env["HERDR_ENV"] = herdr_env
        p = subprocess.run([*argv, str(driver), *args], env=env, capture_output=True, text=True, timeout=30)
        self.assertEqual((p.returncode, p.stderr), (0, ""), (shell, args, p.stdout))
        return p.stdout.strip()

    def test_in_herdr_adds_no_daemon_only_for_tui(self) -> None:
        for shell in self.shells:
            for args in TUI_USES:
                with self.subTest(shell=shell, args=args):
                    self.assertEqual(self.call(shell, args, "1"), shown(["--no-daemon", *args]))
            for args in KEPT_USES:
                with self.subTest(shell=shell, args=args):
                    self.assertEqual(self.call(shell, args, "1"), shown(args))

    def test_outside_herdr_unchanged(self) -> None:
        for shell in self.shells:
            for herdr_env in (None, "0"):
                for args in TUI_USES + KEPT_USES:
                    with self.subTest(shell=shell, herdr_env=herdr_env, args=args):
                        self.assertEqual(self.call(shell, args, herdr_env), shown(args))

    def test_user_function_wins(self) -> None:
        """用户自己定义了 codex 函数：定义在这一段前面的，这一段不定义；在后面的，后定义的生效。都是用户的那个"""
        mine = 'function codex { echo "MINE $*"; }'
        for shell in self.shells:
            for where in ("before", "after"):
                with self.subTest(shell=shell, where=where):
                    self.assertEqual(self.call(shell, ["resume", "x"], "1", **{where: mine}), "MINE resume x")

    def test_same_name_alias_still_goes_through_function(self) -> None:
        """alias codex='codex …'（别名展开出来的 codex 不再展开、落到函数上）：两边都生效；别名定义在这一段前后都一样。
        指向完整路径的别名绕过函数，原样（管不到，文档里写明）"""
        for shell in self.shells:
            for where in ("before", "after"):
                with self.subTest(shell=shell, where=where, alias="same name"):
                    out = self.call(shell, ["resume", "x"], "1", **{where: "alias codex='codex -m gpt-5'"})
                    self.assertEqual(out, shown(["--no-daemon", "-m", "gpt-5", "resume", "x"]))
            with self.subTest(shell=shell, alias="full path"):
                out = self.call(shell, ["resume", "x"], "1", before=f"alias codex='{self.argv_bin / 'codex'}'")
                self.assertEqual(out, shown(["resume", "x"]))

    def test_sourced_twice(self) -> None:
        """同一个 shell 里 source 两次（重新加载配置）：照样只加一个"""
        for shell in self.shells:
            with self.subTest(shell=shell):
                out = self.call(shell, ["resume", "x"], "1", after=f". '{self.block_file}'")
                self.assertEqual(out, shown(["--no-daemon", "resume", "x"]))


if __name__ == "__main__":
    unittest.main()
