#!/usr/bin/env python3
"""install.sh 下载跑法的测试（标准库 unittest）：python3 selftest/run.py tests/test_entry.py

每个用例一个临时目录，里面有临时 HOME、临时状态目录（DROVER_STATE_DIR）和一个本地假发布源：本机 127.0.0.1 上的 HTTP 服务，
目录和发布页一样（latest/download/<文件>、download/<版本>/<文件>），DROVER_RELEASE_BASE 指过去。子进程真跑 sh install.sh …
（管道跑法是把脚本从标准输入喂给 sh -s --），不联网、不碰真实 HOME。

假发布包按约定搭：顶层 drover-<版本>/，里面 RELEASE.json、install.sh、bin/drover 和一个假的 install.py（把自己怎么被调起的
记到 ENTRY_TEST_LOG 指的文件里）；全包多一个 herdr/herdr。每版挂通用小包 drover.tar.gz、四个系统的全包、VERSION（三行）、
SHA256SUMS。

所有用例在 sh 和 dash（本机有的话）下各跑一遍：脚本只能用 POSIX sh 的写法。
"""

from __future__ import annotations

import functools
import hashlib
import io
import json
import os
import pty
import random
import re
import select
import shutil
import socket
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

PKG = Path(__file__).resolve().parent.parent
INSTALL_SH = PKG / "install.sh"
SMALL = "drover.tar.gz"
PLATFORMS = ("macos-aarch64", "macos-x86_64", "linux-x86_64", "linux-aarch64")
PROXY_VARS = {"http_proxy", "https_proxy", "all_proxy", "no_proxy", "ftp_proxy"}
DEAD_PROXY = "http://127.0.0.1:1"  # 没人监听的本机端口
# install.sh 下载时用到的外部命令（没有 git）；python3 另外放一层转到跑测试的解释器。
DOWNLOAD_TOOLS = ("curl", "tar", "gzip", "sha256sum", "shasum", "uname", "mktemp", "rm", "mv", "mkdir", "cat", "chmod",
                  "sleep")
CUT_AT = 30_000  # 假发布源发出这么多字节后断开；全包有一百多 KB

FAKE_INSTALL_PY = '''#!/usr/bin/env python3
"""假的 install.py：把自己怎么被调起的记下来。"""
import json
import os
import sys

record = {"argv": sys.argv[1:], "file": os.path.abspath(__file__), "stdin_tty": os.isatty(0), "stdout_tty": os.isatty(1)}
if os.environ.get("ENTRY_TEST_READ"):
    record["line"] = sys.stdin.readline().strip()
with open(os.environ["ENTRY_TEST_LOG"], "w") as f:
    json.dump(record, f)
sys.exit(int(os.environ.get("ENTRY_TEST_RC") or 0))
'''


@functools.lru_cache(maxsize=None)
def host_platform() -> str:
    """这台机器的全包叫法（macos / linux，aarch64 / x86_64）。和 install.sh 一样从 uname 取。"""
    system, machine = (subprocess.run(["uname", flag], capture_output=True, text=True).stdout.strip() for flag in ("-s", "-m"))
    cpu = {"arm64": "aarch64", "aarch64": "aarch64", "x86_64": "x86_64", "amd64": "x86_64"}[machine]
    return {"Darwin": "macos", "Linux": "linux"}[system] + "-" + cpu


def commit_of(version: str, build: str = "") -> str:
    """假版本的提交（40 位）；build 不同表示同一个版本号重发了一次。"""
    return hashlib.sha1(f"{version}{build}".encode()).hexdigest()


def herdr_bytes(version: str, platform: str) -> bytes:
    """假的 herdr 程序文件：开头认得出版本和系统，后面垫一段压不动的随机字节（全包够大，断开、续传才测得出来）。"""
    head = f"#!/bin/sh\n# fake herdr {version} {platform}\nexit 0\n".encode()
    return head + random.Random(f"{version}-{platform}").randbytes(120_000)


def tar_gz(files: dict) -> bytes:
    """{包内路径: (内容, 权限)} 打成 .tar.gz，带各级目录项（和 tar -czf 打一个目录一样）。"""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        seen = set()
        for name in sorted(files):
            data, mode = files[name]
            parts = name.split("/")
            for parent in ("/".join(parts[:i]) for i in range(1, len(parts))):
                if parent not in seen:
                    seen.add(parent)
                    info = tarfile.TarInfo(parent)
                    info.type, info.mode = tarfile.DIRTYPE, 0o755
                    tar.addfile(info)
            info = tarfile.TarInfo(name)
            info.size, info.mode = len(data), mode
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def package(version: str, commit: str, herdr: str, platform: str = None, inner_version: str = None) -> bytes:
    """一个假发布包。platform 给了是那个系统的全包，没给是通用小包；全包 = 小包的内容 + herdr/herdr，别的文件一字不差。
    inner_version 是 RELEASE.json 里写的版本号（默认和 version 一样）。"""
    top = f"drover-{version}"
    # herdr、history 放在前面：它们里面也有 version / commit 键，读的一方不能按"第一个出现的"取。
    info = {"history": [{"version": "v0.1.0", "commit": "1" * 40, "titles": ["旧版本"]}],
            "herdr": {"version": herdr, "protocol": 22, "sha256": {}},
            "schema": 1, "platform": "any", "commit": commit, "version": inner_version or version}
    files = {f"{top}/RELEASE.json": (json.dumps(info, ensure_ascii=False).encode(), 0o644),
             f"{top}/install.py": (FAKE_INSTALL_PY.encode(), 0o755),
             f"{top}/install.sh": (INSTALL_SH.read_bytes(), 0o755),
             f"{top}/bin/drover": (b"#!/bin/sh\nexit 0\n", 0o755),
             f"{top}/flow/dispatch.md": (b"# fake\n", 0o644)}
    if platform:
        files[f"{top}/herdr/herdr"] = (herdr_bytes(herdr, platform), 0o755)
    return tar_gz(files)


def release_assets(version: str, commit: str, herdr: str, inner_version: str = None, garbage: tuple = ()) -> dict:
    """一版要挂的包和 install.sh：{文件名: 内容}。garbage 里列的文件内容不是 tar.gz。"""
    assets = {SMALL: package(version, commit, herdr, None, inner_version), "install.sh": INSTALL_SH.read_bytes()}
    for platform in PLATFORMS:
        assets[f"drover-{platform}.tar.gz"] = package(version, commit, herdr, platform, inner_version)
    return {name: b"this is not a tarball\n" * 200 if name in garbage else data for name, data in assets.items()}


def dead_base() -> str:
    """一个没人监听的本机地址（连不上）。"""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return f"http://127.0.0.1:{s.getsockname()[1]}"


class Site:
    """本地假发布源：把 root 目录按路径原样发出去，认 Range（续传），记下每个请求，可以让某个路径出故障。"""

    def __init__(self, root: Path) -> None:
        self.root = root
        root.mkdir()
        self.requests: list = []   # [(路径, Range 头或 None)]，按到达顺序
        self.cut: dict = {}        # 路径 → 发出这么多字节后断开（只断一次）
        self.fail: dict = {}       # 路径 → 固定回这个状态码
        self.stall: set = set()    # 这些路径发完响应头就不动了
        self.ranges = True         # False：不认 Range，整份发（python3 -m http.server 就是这样）
        self.stop = threading.Event()
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), self.handler())
        self.httpd.daemon_threads = True
        self.httpd.handle_error = lambda *args: None  # 对方中途断开（超时的用例）不往标准错误打调用栈
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self) -> None:
        self.stop.set()
        self.httpd.shutdown()
        self.httpd.server_close()

    def asked(self, path: str) -> list:
        """这个路径每次请求带的 Range 头。"""
        return [rng for p, rng in self.requests if p == path]

    def handler(self) -> type:
        site = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args) -> None:
                pass

            def do_GET(self) -> None:
                path, rng = self.path.split("?", 1)[0], self.headers.get("Range")
                site.requests.append((path, rng))
                file = site.root / path.lstrip("/")
                if path in site.fail or not file.is_file():
                    self.send_error(site.fail.get(path, 404))
                    return
                data, start = file.read_bytes(), 0
                if rng and site.ranges:
                    start = int(re.fullmatch(r"bytes=(\d+)-", rng).group(1))
                    if start >= len(data):
                        self.send_response(416)
                        self.send_header("Content-Range", f"bytes */{len(data)}")
                        self.send_header("Content-Length", "0")
                        self.end_headers()
                        return
                    self.send_response(206)
                    self.send_header("Content-Range", f"bytes {start}-{len(data) - 1}/{len(data)}")
                else:
                    self.send_response(200)
                body = data[start:]
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                if path in site.stall:
                    site.stop.wait(60)
                    return
                self.wfile.write(body[:site.cut.pop(path, len(body))])  # 没发完就返回：连接关掉，对方收到半截

        return Handler


class EntryTestBase(unittest.TestCase):
    SHELL = "sh"

    def setUp(self) -> None:
        self.shell = shutil.which(self.SHELL)  # 绝对路径：有的用例把 PATH 换成只有几个命令的目录
        if not self.shell:
            self.skipTest(f"本机没有 {self.SHELL}")
        self.tmp = Path(tempfile.mkdtemp(prefix="drover-entry-test-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        # 路径里带空格：脚本里哪处变量没加引号就会露出来。
        self.home, self.state = self.tmp / "home", self.tmp / "state dir"
        self.scratch, self.cwd = self.tmp / "tmp dir", self.tmp / "cwd"
        for d in (self.home, self.scratch, self.cwd):
            d.mkdir()
        self.site = Site(self.tmp / "site")
        self.addCleanup(self.site.close)
        self.calls = self.tmp / "install-call.json"
        # 管道跑法时当前目录里别人的 install.py：不能被当成 drover 的跑起来。
        self.decoy = self.tmp / "decoy-ran"
        (self.cwd / "install.py").write_text(f"open({str(self.decoy)!r}, 'w').close()\n")
        self.env = {k: v for k, v in os.environ.items()
                    if not k.startswith(("DROVER_", "CURL_", "ENTRY_TEST_")) and k.lower() not in PROXY_VARS
                    and k != "XDG_CONFIG_HOME"}
        self.env.update(HOME=str(self.home), DROVER_STATE_DIR=str(self.state), DROVER_RELEASE_BASE=self.site.base,
                        TMPDIR=str(self.scratch), ENTRY_TEST_LOG=str(self.calls), PYTHONDONTWRITEBYTECODE="1",
                        # 保险：哪个用例漏了 DROVER_RELEASE_BASE、去连真的发布页，https 请求会撞上这个没人听的代理，出不了本机。
                        https_proxy=DEAD_PROXY, HTTPS_PROXY=DEAD_PROXY)
        self.releases, self.downloads, self.tools = self.state / "releases", self.state / "downloads", self.state / "tools"
        self.full = f"drover-{host_platform()}.tar.gz"

    # ---- 假发布源

    def publish(self, version: str, herdr: str = "0.9.5", latest: bool = True, build: str = "", inner_version: str = None,
                inner_commit: str = None, wrong_sum: tuple = (), unlisted: tuple = (), garbage: tuple = (),
                version_text: str = None) -> None:
        """往假发布源上发一版（已有同版本的整个换掉）。wrong_sum：这些文件在校验清单里的值是错的；unlisted：校验清单里不列；
        garbage：这些包的内容不是 tar.gz（校验值照它算）；version_text：VERSION 的内容（默认约定的三行）。"""
        commit = commit_of(version, build)
        d = self.site.root / "download" / version
        shutil.rmtree(d, True)
        d.mkdir(parents=True)
        sums = []
        for name, data in release_assets(version, inner_commit or commit, herdr, inner_version, garbage).items():
            (d / name).write_bytes(data)
            if name not in unlisted:
                sums.append(f"{'0' * 64 if name in wrong_sum else hashlib.sha256(data).hexdigest()}  {name}\n")
        (d / "SHA256SUMS").write_text("".join(sums))
        (d / "VERSION").write_text(version_text or f"version={version}\ncommit={commit}\nherdr={herdr}\n")
        if latest:
            top = self.site.root / "latest" / "download"
            top.mkdir(parents=True, exist_ok=True)
            shutil.copy(d / "VERSION", top / "VERSION")

    def url(self, version: str, name: str) -> str:
        return f"/download/{version}/{name}"

    # ---- 跑入口脚本

    def entry(self, *args: str, rc: int = 0, piped: bool = False, script: Path = INSTALL_SH, **env) -> subprocess.CompletedProcess:
        """sh install.sh <args>；piped=True 是管道跑法（脚本从标准输入进：sh -s -- <args>）。env 是多给的环境变量（None 是
        去掉）。退出码不是 rc 就报错。子进程自成一个会话：没有控制终端，/dev/tty 打不开。"""
        full = dict(self.env)
        for key, value in env.items():
            full.pop(key, None) if value is None else full.update({key: value})
        argv = [self.shell, "-s", "--", *args] if piped else [self.shell, str(script), *args]
        p = subprocess.run(argv, env=full, cwd=str(self.cwd), input=script.read_text() if piped else "",
                           capture_output=True, text=True, timeout=120, start_new_session=True)
        if p.returncode != rc:
            self.fail(f"{' '.join(argv)} 退出码 {p.returncode}（期望 {rc}）\nstdout:\n{p.stdout}\nstderr:\n{p.stderr}")
        return p

    def reason(self, p: subprocess.CompletedProcess) -> str:
        """失败时给人看的原因：标准错误最后一个非空行，是入口脚本自己说的一句。"""
        lines = [line for line in p.stderr.splitlines() if line.strip()]
        self.assertTrue(lines and lines[-1].startswith("install.sh："), f"标准错误最后一行不是入口脚本的原因：\n{p.stderr}")
        return lines[-1]

    def bare_path(self) -> str:
        """只有 install.sh 下载时要用的外部命令的 PATH（没有 git），python3 转到跑测试的这个解释器。"""
        d = self.tmp / "barebin"
        d.mkdir()
        for name in DOWNLOAD_TOOLS:
            if shutil.which(name):
                os.symlink(shutil.which(name), d / name)
        (d / "python3").write_text(f"#!/bin/sh\nexec '{sys.executable}' \"$@\"\n")
        (d / "python3").chmod(0o755)
        return str(d)

    def uname_path(self, system: str, machine: str) -> str:
        """PATH 最前面放一个假 uname：-s 报 system，-m 报 machine。"""
        d = self.tmp / f"uname-{system}-{machine}"
        d.mkdir(exist_ok=True)
        (d / "uname").write_text(f'#!/bin/sh\ncase "$1" in -m) echo {machine} ;; *) echo {system} ;; esac\n')
        (d / "uname").chmod(0o755)
        return f"{d}{os.pathsep}{self.env['PATH']}"

    # ---- 机器上的状态

    def place_herdr(self, version: str = "0.9.5") -> Path:
        """机器上已经有钉的这个版本的 herdr。"""
        path = self.tools / "herdr" / version / "herdr"
        path.parent.mkdir(parents=True)
        path.write_bytes(herdr_bytes(version, host_platform()))
        path.chmod(0o755)
        return path

    def installed(self, version: str = "v0.3.9", herdr: str = "0.9.5") -> None:
        """机器上已经装着一版发布包：releases/<版本>、pkg 软链、tools 里的 herdr。"""
        d = self.releases / version
        (d / "bin").mkdir(parents=True)
        (d / "RELEASE.json").write_text(json.dumps({"version": version, "commit": commit_of(version)}))
        (d / "install.py").write_text("# old\n")
        (d / "bin" / "drover").write_text("#!/bin/sh\n")
        os.symlink(f"releases/{version}", self.state / "pkg")
        self.place_herdr(herdr)

    def tree(self, root: Path) -> dict:
        """root 下每个路径的类型、内容、权限（软链只记指向，不跟进去）。"""
        snap = {}
        for path in ([root, *sorted(root.rglob("*"))] if root.is_dir() and not root.is_symlink() else [root]):
            rel = str(path.relative_to(root)) if path != root else "."
            if path.is_symlink():
                snap[rel] = ("link", os.readlink(path))
            elif path.is_dir():
                snap[rel] = ("dir",)
            elif path.exists():
                snap[rel] = ("file", hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_mode & 0o777)
        return snap

    def machine(self) -> dict:
        """机器上"装着什么"：releases/、tools/、pkg 软链。"""
        return {name: self.tree(self.state / name) for name in ("releases", "tools", "pkg")}

    def assert_nothing_installed(self) -> None:
        """机器上什么都没装上：releases/ 下是空的（目录本身在不在都行），没有 tools/、没有 pkg，临时文件也没留。"""
        self.assertEqual(os.listdir(self.releases) if self.releases.exists() else [], [])
        self.assertFalse(self.tools.exists())
        self.assertFalse(os.path.lexists(self.state / "pkg"))
        self.assertEqual(os.listdir(self.scratch), [])

    def release_info(self, version: str) -> dict:
        return json.loads((self.releases / version / "RELEASE.json").read_text())

    def assert_fetched(self, p: subprocess.CompletedProcess, version: str) -> Path:
        """--fetch 成功：标准输出最后一行是 releases/<版本> 的绝对路径，目录是这一版完整的包，里面没有 herdr 程序；钉的
        herdr 在 tools 里；下载目录、临时目录都清了。"""
        d = self.releases / version
        last = p.stdout.splitlines()[-1]
        self.assertTrue(os.path.isabs(last), last)
        self.assertEqual(os.path.realpath(last), os.path.realpath(d))
        info = self.release_info(version)
        self.assertEqual(info["version"], version)
        for name in ("install.py", "install.sh", "bin/drover", "flow/dispatch.md"):
            self.assertTrue((d / name).is_file(), name)
        self.assertTrue(os.access(d / "bin" / "drover", os.X_OK))
        self.assertFalse((d / "herdr").exists(), "releases/<版本> 里不留 herdr")
        herdr = self.tools / "herdr" / info["herdr"]["version"] / "herdr"
        self.assertTrue(herdr.is_file() and os.access(herdr, os.X_OK), herdr)
        self.assert_clean()
        return d

    def assert_clean(self) -> None:
        """没留下下载目录、解包用的临时目录、临时文件。"""
        self.assertFalse(self.downloads.exists(), "下载目录没清")
        self.assertEqual([p.name for p in self.releases.iterdir() if p.name.startswith(".")], [])
        self.assertEqual(os.listdir(self.scratch), [])

    def install_call(self) -> dict:
        return json.loads(self.calls.read_text())


class FetchTests(EntryTestBase):
    """--print-latest、--fetch：给自动更新调的两种。"""

    def test_syntax(self) -> None:
        p = subprocess.run([self.shell, "-n", str(INSTALL_SH)], capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stderr)

    def test_print_latest_is_the_version_file(self) -> None:
        self.publish("v0.3.9", latest=False)
        self.publish("v0.4.0")
        p = self.entry("--print-latest")
        self.assertEqual(p.stdout, f"version=v0.4.0\ncommit={commit_of('v0.4.0')}\nherdr=0.9.5\n")
        self.assertEqual(self.site.requests, [("/latest/download/VERSION", None)])
        self.assertFalse(self.state.exists())  # 只是查一下，不往机器上写
        self.assertEqual(os.listdir(self.scratch), [])

    def test_unknown_version_keys_are_skipped(self) -> None:
        text = f"version=v0.4.0\nfuture=1\ncommit={commit_of('v0.4.0')}\n\nherdr=0.9.5\nnote=a=b"
        self.publish("v0.4.0", version_text=text)
        self.assertEqual(self.entry("--print-latest").stdout, text)  # 原样打出来，由读的一方挑认识的键
        self.assert_fetched(self.entry("--fetch", "--version", "v0.4.0"), "v0.4.0")

    def test_fresh_machine_gets_full_package(self) -> None:
        self.publish("v0.4.0")
        d = self.assert_fetched(self.entry("--fetch", "--version", "v0.4.0"), "v0.4.0")
        self.assertEqual([p for p, _ in self.site.requests],
                         [self.url("v0.4.0", name) for name in ("VERSION", "SHA256SUMS", self.full)])
        self.assertEqual((self.tools / "herdr" / "0.9.5" / "herdr").read_bytes(), herdr_bytes("0.9.5", host_platform()))
        self.assertEqual([p for p in d.rglob("herdr*")], [])
        self.assertEqual(self.release_info("v0.4.0")["commit"], commit_of("v0.4.0"))
        self.assertEqual(sorted(os.listdir(self.state)), ["releases", "tools"])
        self.assertFalse((self.home / ".drover").exists())  # 状态目录跟 DROVER_STATE_DIR 走

    def test_fetch_without_version_takes_latest(self) -> None:
        self.publish("v0.3.9", latest=False)
        self.publish("v0.4.0")
        self.assert_fetched(self.entry("--fetch"), "v0.4.0")
        self.assertEqual(os.listdir(self.releases), ["v0.4.0"])
        self.assertEqual(self.site.requests[0], ("/latest/download/VERSION", None))

    def test_small_package_when_pinned_herdr_is_there(self) -> None:
        self.publish("v0.4.0")
        herdr = self.place_herdr("0.9.5")
        before = (herdr.read_bytes(), herdr.stat().st_mtime_ns)
        self.assert_fetched(self.entry("--fetch", "--version", "v0.4.0"), "v0.4.0")
        self.assertEqual([p for p, _ in self.site.requests],
                         [self.url("v0.4.0", name) for name in ("VERSION", "SHA256SUMS", SMALL)])
        self.assertEqual((herdr.read_bytes(), herdr.stat().st_mtime_ns), before)

    def test_full_package_when_pinned_herdr_changes(self) -> None:
        self.installed("v0.4.0", herdr="0.9.5")
        old = self.tree(self.tools / "herdr" / "0.9.5")
        self.publish("v0.4.1", herdr="0.9.6")
        self.assert_fetched(self.entry("--fetch", "--version", "v0.4.1"), "v0.4.1")
        self.assertEqual(self.site.asked(self.url("v0.4.1", self.full)), [None])
        self.assertEqual(self.site.asked(self.url("v0.4.1", SMALL)), [])
        self.assertEqual((self.tools / "herdr" / "0.9.6" / "herdr").read_bytes(), herdr_bytes("0.9.6", host_platform()))
        self.assertEqual(self.tree(self.tools / "herdr" / "0.9.5"), old)  # 旧版本的 herdr 不动
        self.assertEqual(os.readlink(self.state / "pkg"), "releases/v0.4.0")  # 换指向是 install.py 的事

    def test_both_packages_unpack_the_same(self) -> None:
        self.publish("v0.4.0")
        self.entry("--fetch", "--version", "v0.4.0")
        from_full = self.tree(self.releases / "v0.4.0")
        shutil.rmtree(self.releases)
        self.entry("--fetch", "--version", "v0.4.0")  # herdr 已经在了：这次下的是小包
        self.assertEqual(self.site.asked(self.url("v0.4.0", SMALL)), [None])
        self.assertEqual(self.tree(self.releases / "v0.4.0"), from_full)

    def test_package_for_this_system(self) -> None:
        self.publish("v0.4.0")
        cases = {("Darwin", "arm64"): "macos-aarch64", ("Darwin", "x86_64"): "macos-x86_64",
                 ("Linux", "x86_64"): "linux-x86_64", ("Linux", "aarch64"): "linux-aarch64"}
        for (system, machine), platform in cases.items():
            with self.subTest(platform=platform):
                state = self.tmp / f"state-{platform}"
                self.entry("--fetch", "--version", "v0.4.0", PATH=self.uname_path(system, machine), DROVER_STATE_DIR=str(state))
                self.assertEqual((state / "tools" / "herdr" / "0.9.5" / "herdr").read_bytes(), herdr_bytes("0.9.5", platform))

    def test_no_package_for_this_system(self) -> None:
        self.publish("v0.4.0")
        for system, machine in (("Linux", "riscv64"), ("FreeBSD", "x86_64")):
            with self.subTest(system=system, machine=machine):
                p = self.entry("--fetch", "--version", "v0.4.0", rc=1, PATH=self.uname_path(system, machine))
                self.assertIn(machine, self.reason(p))
                self.assertFalse(self.releases.exists())
        self.place_herdr("0.9.5")  # herdr 已经在：通用小包哪个系统都能用
        p = self.entry("--fetch", "--version", "v0.4.0", PATH=self.uname_path("Linux", "riscv64"))
        self.assert_fetched(p, "v0.4.0")

    # ---- 校验、解包

    def test_bad_checksum_changes_nothing(self) -> None:
        self.installed("v0.3.9")
        self.publish("v0.4.0", wrong_sum=(SMALL,))
        before = self.machine()
        p = self.entry("--fetch", "--version", "v0.4.0", rc=5)
        self.assertIn("校验", self.reason(p))
        self.assertEqual(self.machine(), before)
        self.assertEqual(p.stdout, "")
        self.assertEqual(self.site.asked(self.url("v0.4.0", SMALL)), [None, None])  # 删掉重下过一次
        self.assertFalse((self.downloads / "v0.4.0" / SMALL).exists())  # 不对的那份不留着（留着下次会接着它下）
        self.assertEqual(os.listdir(self.scratch), [])

    def test_bad_checksum_of_full_package_places_no_herdr(self) -> None:
        self.publish("v0.4.0", wrong_sum=(self.full,))
        self.entry("--fetch", "--version", "v0.4.0", rc=5)
        self.assert_nothing_installed()

    def test_package_missing_from_checksum_list(self) -> None:
        self.publish("v0.4.0", unlisted=(self.full,))
        p = self.entry("--fetch", "--version", "v0.4.0", rc=5)
        self.assertIn(self.full, self.reason(p))
        self.assertEqual(self.site.asked(self.url("v0.4.0", self.full)), [])  # 没法核对就不下
        self.assert_nothing_installed()

    def refuse_package(self, **inside) -> None:
        """包本身的校验值是对的，但里面的 RELEASE.json 不是要的那一版：不装。"""
        self.publish("v0.4.0", **inside)
        self.assertIn("RELEASE.json", self.reason(self.entry("--fetch", "--version", "v0.4.0", rc=6)))
        self.assert_nothing_installed()

    def test_package_with_another_version_inside_is_refused(self) -> None:
        self.refuse_package(inner_version="v0.3.0")

    def test_package_with_another_commit_inside_is_refused(self) -> None:
        self.refuse_package(inner_commit="f" * 40)

    def test_broken_archive(self) -> None:
        self.publish("v0.4.0", garbage=(self.full,))
        p = self.entry("--fetch", "--version", "v0.4.0", rc=6)
        self.assertIn(self.full, self.reason(p))
        self.assert_nothing_installed()

    def test_version_file_of_another_version(self) -> None:
        self.publish("v0.4.0", version_text=f"version=v0.4.1\ncommit={commit_of('v0.4.0')}\nherdr=0.9.5\n")
        self.assertIn("v0.4.1", self.reason(self.entry("--fetch", "--version", "v0.4.0", rc=6)))
        self.publish("v0.4.0", version_text="<html>proxy login</html>\n")
        self.assertIn("VERSION", self.reason(self.entry("--fetch", "--version", "v0.4.0", rc=6)))
        self.assertFalse(self.state.exists())

    # ---- 已经有的目录

    def test_existing_release_is_used(self) -> None:
        self.publish("v0.4.0")
        d = self.assert_fetched(self.entry("--fetch", "--version", "v0.4.0"), "v0.4.0")
        before, inode = self.machine(), d.stat().st_ino
        self.site.requests.clear()
        (self.downloads / "v0.4.0").mkdir(parents=True)  # 上次放好了包、没来得及清下载目录就断了
        (self.downloads / "v0.4.0" / self.full).write_bytes(b"left over")
        self.assert_fetched(self.entry("--fetch", "--version", "v0.4.0"), "v0.4.0")
        self.assertEqual(self.site.requests, [(self.url("v0.4.0", "VERSION"), None)])  # 只查了一下，没再下包
        self.assertEqual((self.machine(), d.stat().st_ino), (before, inode))

    def test_rereleased_version_is_downloaded_again(self) -> None:
        self.publish("v0.4.0")
        self.entry("--fetch", "--version", "v0.4.0")
        self.publish("v0.4.0", build="again")  # 同一个版本号重发：提交变了
        self.site.requests.clear()
        self.assert_fetched(self.entry("--fetch", "--version", "v0.4.0"), "v0.4.0")
        self.assertEqual(self.site.asked(self.url("v0.4.0", SMALL)), [None])
        self.assertEqual(self.release_info("v0.4.0")["commit"], commit_of("v0.4.0", "again"))
        self.assertEqual(os.listdir(self.releases), ["v0.4.0"])

    def test_incomplete_release_is_replaced(self) -> None:
        self.publish("v0.4.0")
        self.entry("--fetch", "--version", "v0.4.0")
        (self.releases / "v0.4.0" / "install.py").unlink()
        (self.releases / "v0.4.0" / "leftover.txt").write_text("x")
        self.assert_fetched(self.entry("--fetch", "--version", "v0.4.0"), "v0.4.0")
        self.assertFalse((self.releases / "v0.4.0" / "leftover.txt").exists())
        self.assertEqual(os.listdir(self.releases), ["v0.4.0"])

    def test_missing_herdr_is_restored_without_touching_release(self) -> None:
        """自带的 herdr 坏了被挪开：再 --fetch 下全包把它补上；正在用的包目录是好的，不换。"""
        self.publish("v0.4.0")
        d = self.assert_fetched(self.entry("--fetch", "--version", "v0.4.0"), "v0.4.0")
        before, inode = self.machine(), d.stat().st_ino
        shutil.rmtree(self.tools)
        self.site.requests.clear()
        self.assert_fetched(self.entry("--fetch", "--version", "v0.4.0"), "v0.4.0")
        self.assertEqual(self.site.asked(self.url("v0.4.0", self.full)), [None])
        self.assertEqual((self.machine(), d.stat().st_ino), (before, inode))

    def test_leftover_unpack_dir_of_dead_run_is_removed(self) -> None:
        self.publish("v0.4.0")
        gone = subprocess.Popen([sys.executable, "-c", "pass"])
        gone.wait()
        stale = self.releases / f".incoming-v0.3.0.{gone.pid}"
        (stale / "drover-v0.3.0").mkdir(parents=True)
        self.assert_fetched(self.entry("--fetch", "--version", "v0.4.0"), "v0.4.0")
        self.assertFalse(stale.exists())

    # ---- 下载：断开、续传、重试

    def test_interrupted_download_resumes_on_rerun(self) -> None:
        self.publish("v0.4.0")
        asset = self.url("v0.4.0", self.full)
        self.site.cut[asset] = CUT_AT
        p = self.entry("--fetch", "--version", "v0.4.0", rc=4, DROVER_FETCH_TRIES="1")
        self.assertIn(self.full, self.reason(p))
        self.assertEqual((self.downloads / "v0.4.0" / self.full).stat().st_size, CUT_AT)  # 半截留着
        self.assert_nothing_installed()
        self.assert_fetched(self.entry("--fetch", "--version", "v0.4.0", DROVER_FETCH_TRIES="1"), "v0.4.0")
        self.assertEqual(self.site.asked(asset), [None, f"bytes={CUT_AT}-"])  # 第二次从断的地方接着要
        self.assertEqual((self.tools / "herdr" / "0.9.5" / "herdr").read_bytes(), herdr_bytes("0.9.5", host_platform()))

    def test_retry_in_same_run_resumes(self) -> None:
        self.publish("v0.4.0")
        asset = self.url("v0.4.0", self.full)
        self.site.cut[asset] = CUT_AT
        self.assert_fetched(self.entry("--fetch", "--version", "v0.4.0"), "v0.4.0")  # 默认每个文件最多试 3 次
        self.assertEqual(self.site.asked(asset), [None, f"bytes={CUT_AT}-"])

    def test_tries_per_file(self) -> None:
        self.publish("v0.4.0")
        asset = self.url("v0.4.0", self.full)
        self.site.fail[asset] = 503
        p = self.entry("--fetch", "--version", "v0.4.0", rc=4, DROVER_FETCH_TRIES="2")
        self.assertEqual(self.site.asked(asset), [None, None])
        self.assertIn("2 次", self.reason(p))
        self.assert_nothing_installed()

    def test_max_time_per_download(self) -> None:
        self.publish("v0.4.0")
        self.site.stall.add(self.url("v0.4.0", self.full))
        started = time.time()
        self.entry("--fetch", "--version", "v0.4.0", rc=4, DROVER_FETCH_TRIES="1", DROVER_FETCH_MAX_TIME="1")
        self.assertLess(time.time() - started, 30)

    def leave_partial(self, data: bytes = None, size: int = None) -> None:
        """下载目录里留一份 v0.4.0 全包（上一次跑剩下的）：内容是 data，不给就是发布页上那一份的前 size 个字节（不给是整份）。"""
        part = self.downloads / "v0.4.0" / self.full
        part.parent.mkdir(parents=True)
        part.write_bytes(data or (self.site.root / "download" / "v0.4.0" / self.full).read_bytes()[:size])

    def test_partial_of_another_build_is_dropped(self) -> None:
        """手里的半截不是发布页上这一份的（同一个版本号重发过）：接着下出来校验值不对，删掉从头下一次。"""
        self.publish("v0.4.0")
        self.leave_partial(b"x" * 1000)
        (self.downloads / "v0.3.0").mkdir()  # 更早一版没下完留下的
        self.assert_fetched(self.entry("--fetch", "--version", "v0.4.0", DROVER_FETCH_TRIES="1"), "v0.4.0")
        self.assertEqual(self.site.asked(self.url("v0.4.0", self.full)), ["bytes=1000-", None])

    def test_partial_longer_than_published_file(self) -> None:
        self.publish("v0.4.0")
        self.leave_partial(b"x" * 900_000)
        self.assert_fetched(self.entry("--fetch", "--version", "v0.4.0", DROVER_FETCH_TRIES="1"), "v0.4.0")
        self.assertEqual(self.site.asked(self.url("v0.4.0", self.full)), ["bytes=900000-", None])

    def test_source_without_range_support(self) -> None:
        self.publish("v0.4.0")
        self.site.ranges = False
        self.leave_partial(size=CUT_AT)
        self.assert_fetched(self.entry("--fetch", "--version", "v0.4.0", DROVER_FETCH_TRIES="1"), "v0.4.0")
        self.assertEqual(self.site.asked(self.url("v0.4.0", self.full)), [f"bytes={CUT_AT}-", None])

    def test_finished_download_is_not_fetched_again(self) -> None:
        """上次包下完了、还没解就断了：这次对一下校验值就用，不再下。"""
        self.publish("v0.4.0")
        self.leave_partial()
        self.assert_fetched(self.entry("--fetch", "--version", "v0.4.0"), "v0.4.0")
        self.assertEqual(self.site.asked(self.url("v0.4.0", self.full)), [])

    def test_file_url_source(self) -> None:
        base = f"file://{self.site.root}"
        self.assertIn("还没有", self.reason(self.entry("--print-latest", rc=3, DROVER_RELEASE_BASE=base)))
        self.publish("v0.4.0")
        self.assertIn("version=v0.4.0\n", self.entry("--print-latest", DROVER_RELEASE_BASE=base).stdout)
        self.entry("--fetch", "--version", "v0.4.1", rc=4, DROVER_RELEASE_BASE=base, DROVER_FETCH_TRIES="1")
        self.assert_fetched(self.entry("--fetch", DROVER_RELEASE_BASE=f"{base}/"), "v0.4.0")
        self.assertEqual(self.site.requests, [])

    # ---- 发布页没有、连不上

    def test_nothing_published_yet(self) -> None:
        for args in (["--print-latest"], ["--fetch"]):
            with self.subTest(args=args):
                p = self.entry(*args, rc=3)
                self.assertIn("还没有", self.reason(p))
                self.assertEqual(p.stdout, "")
        self.assertEqual(self.site.asked("/latest/download/VERSION"), [None, None])  # 404 是确定的答复，不重试
        self.assertFalse(self.state.exists())

    def test_unreachable(self) -> None:
        base = dead_base()
        for args in (["--print-latest"], ["--fetch", "--version", "v0.4.0"], ["--fetch"]):
            with self.subTest(args=args):
                p = self.entry(*args, rc=4, DROVER_RELEASE_BASE=base, DROVER_FETCH_TRIES="1")
                self.assertIn(base, self.reason(p))
                self.assertEqual(p.stdout, "")
        self.assertFalse(self.state.exists())

    def test_server_error_is_not_nothing_published(self) -> None:
        self.publish("v0.4.0")
        self.site.fail["/latest/download/VERSION"] = 500
        self.entry("--print-latest", rc=4, DROVER_FETCH_TRIES="1")

    def test_version_not_on_release_page(self) -> None:
        self.publish("v0.4.0")
        p = self.entry("--fetch", "--version", "v9.9.9", rc=4)
        self.assertIn("v9.9.9", self.reason(p))
        self.assertEqual(self.site.asked(self.url("v9.9.9", "VERSION")), [None])
        self.assertFalse(self.state.exists())

    def test_runs_without_git(self) -> None:
        self.publish("v0.4.0")
        path = self.bare_path()
        self.assertIsNone(shutil.which("git", path=path))
        self.assertIn("version=v0.4.0\n", self.entry("--print-latest", PATH=path).stdout)
        self.assert_fetched(self.entry("--fetch", "--version", "v0.4.0", PATH=path), "v0.4.0")

    # ---- 参数、状态目录

    def test_bad_arguments(self) -> None:
        self.publish("v0.4.0")
        cases = (["--print-latest", "--fetch"], ["--print-latest", "--host", "claude"], ["--fetch", "--mode", "release"],
                 ["--fetch", "--version"], ["--fetch", "--version", "../v0.4.0"], ["--fetch", "--version="],
                 ["--print-latest", "--version", "v0.4.0"])
        for args in cases:
            with self.subTest(args=args):
                self.reason(self.entry(*args, rc=2))
        for env in ({"DROVER_FETCH_TRIES": "0"}, {"DROVER_FETCH_TRIES": "many"}, {"DROVER_FETCH_MAX_TIME": "soon"}):
            with self.subTest(env=env):
                self.assertIn(next(iter(env)), self.reason(self.entry("--print-latest", rc=2, **env)))
        self.assertEqual(self.site.requests, [])
        self.assertFalse(self.state.exists())

    def test_state_dir_defaults_to_home(self) -> None:
        self.publish("v0.4.0")
        p = self.entry("--fetch", "--version", "v0.4.0", DROVER_STATE_DIR=None)
        self.assertEqual(os.path.realpath(p.stdout.splitlines()[-1]), str(self.home / ".drover" / "releases" / "v0.4.0"))
        self.assertTrue((self.home / ".drover" / "tools" / "herdr" / "0.9.5" / "herdr").is_file())
        p = self.entry("--fetch", "--version", "v0.4.0", DROVER_STATE_DIR="~/elsewhere")  # 和 bin/drover 一样认开头的 ~
        self.assertEqual(os.path.realpath(p.stdout.splitlines()[-1]), str(self.home / "elsewhere" / "releases" / "v0.4.0"))
        self.assertFalse(self.state.exists())


class InstallTests(EntryTestBase):
    """装：curl 管道跑法（下包、跑新包的 install.py），和在 clone / 包里直接跑。"""

    def test_piped_run_installs_latest_release(self) -> None:
        self.publish("v0.3.9", latest=False)
        self.publish("v0.4.0")
        ws = str(self.home / "my code")
        p = self.entry("--host", "claude", "--workspace", ws, "--install-deps", piped=True, rc=7, ENTRY_TEST_RC="7")
        call = self.install_call()
        self.assertEqual(call["argv"], ["--mode", "release", "--host", "claude", "--workspace", ws, "--install-deps"])
        self.assertEqual(os.path.realpath(call["file"]), str(self.releases / "v0.4.0" / "install.py"))
        self.assertFalse(call["stdin_tty"])
        self.assertEqual(self.site.asked(self.url("v0.4.0", self.full)), [None])
        self.assertTrue((self.tools / "herdr" / "0.9.5" / "herdr").is_file())
        self.assertFalse((self.releases / "v0.4.0" / "herdr").exists())
        self.assert_clean()
        self.assertFalse(self.decoy.exists(), "当前目录里不相干的 install.py 被跑了")
        self.assertIn("v0.4.0", p.stderr)

    def test_piped_run_installs_given_version(self) -> None:
        self.publish("v0.3.9", latest=False)
        self.publish("v0.4.0")
        for i, version_args in enumerate((["--version", "v0.3.9"], ["--version=v0.3.9"])):
            with self.subTest(version_args=version_args):
                state = self.tmp / f"state-{i}"
                self.entry("--host", "codex", *version_args, "--dry-run", piped=True, DROVER_STATE_DIR=str(state))
                call = self.install_call()
                self.assertEqual(call["argv"], ["--mode", "release", "--host", "codex", "--dry-run"])
                self.assertEqual(os.path.realpath(call["file"]), str(state / "releases" / "v0.3.9" / "install.py"))
        self.assertEqual(self.site.asked("/latest/download/VERSION"), [])

    def test_piped_run_reuses_fetched_release(self) -> None:
        self.publish("v0.4.0")
        self.entry("--fetch", "--version", "v0.4.0")
        self.site.requests.clear()
        self.entry(piped=True)
        self.assertEqual(self.install_call()["argv"], ["--mode", "release"])
        self.assertEqual(self.site.requests, [("/latest/download/VERSION", None)])

    def test_piped_run_failures_install_nothing(self) -> None:
        self.reason(self.entry("--host", "claude", piped=True, rc=3))  # 一个版本都没发
        self.publish("v0.4.0", wrong_sum=(self.full,))
        self.reason(self.entry("--host", "claude", piped=True, rc=5))
        self.reason(self.entry("--host", "claude", "--version", "v9.9.9", piped=True, rc=4))
        self.reason(self.entry("--host", "claude", "--version", "a/b", piped=True, rc=2))
        self.assertFalse(self.calls.exists())  # install.py 一次都没跑
        self.assertFalse(self.tools.exists())

    def test_piped_run_checks_git_before_downloading(self) -> None:
        self.publish("v0.4.0")
        p = self.entry("--host", "claude", piped=True, rc=1, PATH=self.bare_path())
        self.assertIn("缺 git", p.stderr)
        self.assertIn("再把刚才的安装命令跑一遍", p.stderr)  # 没有 clone：不是让他重跑 ./install.sh
        self.assertNotIn("./install.sh", p.stderr)
        self.assertEqual(self.site.requests, [])
        self.assertFalse(self.state.exists())

    def test_piped_run_on_unsupported_system_points_to_online_doc(self) -> None:
        """不支持的系统上经管道跑：下载之前就停下。这时机器上还没有 docs/，指路给的是网上那份文档的地址。"""
        self.publish("v0.4.0")
        p = self.entry("--host", "claude", piped=True, rc=1, PATH=self.uname_path("MINGW64_NT-10.0", "x86_64"))
        self.assertIn("见 https://github.com/fulanto/drover/blob/main/docs/install.md 的「依赖」一节。", p.stderr)
        self.assertEqual(self.site.requests, [])
        self.assertFalse(self.state.exists())

    def read_terminal(self, master: int, p: subprocess.Popen) -> str:
        """把伪终端上的输出读到子进程结束为止。"""
        out, deadline = b"", time.time() + 90
        while time.time() < deadline:
            if select.select([master], [], [], 0.2)[0]:
                try:
                    chunk = os.read(master, 4096)
                except OSError:
                    chunk = b""  # 子进程关掉了终端
                if not chunk:
                    break
                out += chunk
            elif p.poll() is not None:
                break
        else:
            p.kill()
            self.fail(f"在伪终端里没跑完：{out.decode(errors='replace')[-800:]}")
        return out.decode(errors="replace")

    def test_piped_run_in_terminal_gives_install_the_terminal(self) -> None:
        """在终端里 curl … | sh：sh 的标准输入是脚本，install.py 要问话，它的标准输入得接到终端上。"""
        self.publish("v0.4.0")
        master, slave = pty.openpty()
        # 先自成一个会话（start_new_session），再把这个伪终端认作控制终端，然后才换成 sh：/dev/tty 就是它。
        claim = "import fcntl, os, sys, termios; fcntl.ioctl(1, termios.TIOCSCTTY, 0); os.execvp(sys.argv[1], sys.argv[1:])"
        p = subprocess.Popen([sys.executable, "-c", claim, self.shell, "-s", "--", "--host", "claude"],
                             stdin=subprocess.PIPE, stdout=slave, stderr=slave, env=dict(self.env, ENTRY_TEST_READ="1"),
                             cwd=str(self.cwd), start_new_session=True)
        os.close(slave)
        os.write(master, b"typed-in-terminal\n")
        p.stdin.write(INSTALL_SH.read_bytes())
        p.stdin.close()
        out = self.read_terminal(master, p)
        self.assertEqual(p.wait(timeout=30), 0, out)
        os.close(master)
        call = self.install_call()
        self.assertEqual(call["argv"], ["--mode", "release", "--host", "claude"])
        self.assertTrue(call["stdin_tty"] and call["stdout_tty"])
        self.assertEqual(call["line"], "typed-in-terminal")

    def test_truncated_script_runs_nothing(self) -> None:
        """curl 断在半路、sh 只拿到脚本的前一截：一步都不能跑。包括只差最后几个字节的时候——停在调 main 的那一行上、
        参数还没读到，跑起来就成了不带参数的安装。"""
        self.publish("v0.4.0")
        script = INSTALL_SH.read_bytes()
        for cut in (*range(2, 40), len(script) // 4, len(script) // 2, len(script) * 3 // 4):
            subprocess.run([self.shell, "-s", "--", "--host", "claude"], input=script[:-cut], env=self.env,
                           cwd=str(self.cwd), capture_output=True, timeout=60, start_new_session=True)
            self.assertEqual((cut, self.site.requests, self.calls.exists(), self.state.exists()), (cut, [], False, False))

    def local_copy(self) -> Path:
        """一份"clone"：install.sh 旁边有（假的）install.py。"""
        clone = self.tmp / "clone"
        clone.mkdir()
        shutil.copy(INSTALL_SH, clone / "install.sh")
        (clone / "install.py").write_text(FAKE_INSTALL_PY)
        return clone

    def test_run_in_clone_hands_over_to_local_install(self) -> None:
        self.publish("v0.4.0")
        clone = self.local_copy()
        self.entry("--dry-run", "--host", "claude", script=clone / "install.sh", rc=9, ENTRY_TEST_RC="9")
        call = self.install_call()
        self.assertEqual(call["argv"], ["--dry-run", "--host", "claude"])  # 原样交过去，不加 --mode release
        self.assertEqual(os.path.realpath(call["file"]), str(clone / "install.py"))
        self.assertEqual(self.site.requests, [])
        self.assertFalse(self.state.exists())

    def test_run_in_clone_with_version_downloads_that_release(self) -> None:
        self.publish("v0.4.0")
        clone = self.local_copy()
        self.entry("--host", "claude", "--version", "v0.4.0", script=clone / "install.sh")
        call = self.install_call()
        self.assertEqual(call["argv"], ["--mode", "release", "--host", "claude"])
        self.assertEqual(os.path.realpath(call["file"]), str(self.releases / "v0.4.0" / "install.py"))

    def test_script_alone_downloads(self) -> None:
        """只下了 install.sh 一个文件来跑（旁边没有 install.py）：和管道跑法一样。"""
        self.publish("v0.4.0")
        alone = self.tmp / "alone"
        alone.mkdir()
        shutil.copy(INSTALL_SH, alone / "install.sh")
        self.entry("--host", "claude", script=alone / "install.sh")
        self.assertEqual(os.path.realpath(self.install_call()["file"]), str(self.releases / "v0.4.0" / "install.py"))


class DashFetchTests(FetchTests):
    SHELL = "dash"


class DashInstallTests(InstallTests):
    SHELL = "dash"


if __name__ == "__main__":
    unittest.main()
