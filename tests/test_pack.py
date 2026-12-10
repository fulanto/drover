#!/usr/bin/env python3
"""scripts/pack.py（打发布包）的测试（标准库 unittest）：python3 tests/test_pack.py

临时仓库用当前 worktree 的文件内容建（跟踪的 + 没被忽略的新文件，做法同 tests/test_update.py 的种子仓库）：pin.json 的
四个 sha256 换成假 herdr 文件的值再提交，跑的是临时仓库里那份 scripts/pack.py，DROVER_PACK_HERDR_DIR 指向假文件
（不联网）。提交时间是写死的，所以 built_at、tar 里的时间能按固定值核对。

临时仓库的提交（时间依次差一小时）和 tag：
  A  种子（多放一个别的 herdr 版本的目录）  v9.9.1（附注 tag）
  B  改 README                              vfoo（不合规的名字）、v9.10.0-rc1（预发布版，不算发布过的版本）
  C  加 docs/extra-note.md                  v9.10.0（轻量 tag；按数字比 v9.9.1 新，按字符串比它"旧"）
  D  改 README                              v9.10.1-rc1（附注 tag）
  E  删 herdr 的 LICENSE                    v9.10.2
  F  放回 LICENSE、加一个软链               v9.10.3
  G  去掉软链、把 pin.json 的一个校验值写坏 v9.10.4
  旁支（从 A 分出去，不合进来）             v9.9.9
提交完再把工作区弄脏（改 README、加一个没跟踪的文件）：包的内容取自 tag 指向的提交，这些都不该进包。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_update import clean_git_env, run_git  # noqa: E402

PKG = Path(__file__).resolve().parent.parent
PIN = "third_party/herdr/pin.json"
PLATFORMS = ("macos-aarch64", "macos-x86_64", "linux-x86_64", "linux-aarch64")
SMALL = "drover.tar.gz"
FULL = {plat: f"drover-{plat}.tar.gz" for plat in PLATFORMS}
PACKAGES = [SMALL, *FULL.values()]
OUTPUTS = sorted([*PACKAGES, "install.sh", "VERSION", "SHA256SUMS"])
HERDR_DIR_ENV = "DROVER_PACK_HERDR_DIR"
BASE_TIME = 1767323045  # 2026-01-02T03:04:05Z：提交 A 的时间，后面每个提交加一小时
C_TIME = BASE_TIME + 2 * 3600
C_BUILT_AT = "2026-01-02T05:04:05Z"
SUBJECT = {"A": "种子：当前 worktree 的内容", "B": "第二个提交：改 README", "C": "第三个提交：加一篇文档",
           "D": "第四个提交：预发布前的改动", "E": "第五个提交：删掉 herdr 的 LICENSE",
           "F": "第六个提交：放回 LICENSE、加一个软链", "G": "第七个提交：去掉软链、写坏 pin.json"}
TOP_NAMES = {"RELEASE.json", "install.sh", "install.py", "LICENSE", "README.md", "bin", "flow", "hooks", "codex",
             "profiles", "third_party", "docs", "selftest"}
MUST_HAVE = ("RELEASE.json", "install.sh", "install.py", "LICENSE", "README.md", "bin/drover", "flow/dispatch.md",
             "flow/routing.md", "hooks/cd_git_guard.py", "codex/skills/drover/SKILL.md", "profiles/README.md",
             "docs/reference.md", "docs/troubleshooting.md", "docs/quality-tools.md", "docs/extra-note.md",
             "selftest/live_herdr.py", "third_party/ub-mode/LICENSE", "third_party/herdr/0.9.5/LICENSE",
             "third_party/herdr/0.9.5/THIRD-PARTY-NOTICES.txt")
MUST_NOT_HAVE = ("tests/", "scripts/", ".github/", ".gitignore", "selftest/run.py", "docs/images/",
                 "docs/architecture.html", PIN, "herdr/", "bin/untracked.txt")
WHOLE_DIRS = ("bin", "flow", "hooks", "codex", "profiles", "third_party/ub-mode")


def copy_worktree(dst: Path, env: dict) -> None:
    listed = subprocess.run(["git", "-C", str(PKG), "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
                            env=env, capture_output=True, check=True, timeout=60).stdout.decode()
    for rel in filter(None, listed.split("\0")):
        if (PKG / rel).is_file():  # 工作区里删掉的文件、子模块不拷
            (dst / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(PKG / rel, dst / rel)


def fake_herdr_files(repo: Path, fakes: Path) -> None:
    """每个系统一个假 herdr 文件（内容各不相同），并把临时仓库里 pin.json 的 sha256 换成它们的值。"""
    fakes.mkdir()
    pin = json.loads((repo / PIN).read_text())
    for plat in pin["assets"]:
        data = f"fake herdr for {plat}\n".encode() * 64
        (fakes / f"herdr-{plat}").write_bytes(data)
        pin["sha256"][plat] = hashlib.sha256(data).hexdigest()
    (repo / PIN).write_text(json.dumps(pin, indent=2) + "\n")


def commit(repo: Path, env: dict, name: str) -> str:
    when = f"{BASE_TIME + 'ABCDEFG'.index(name) * 3600} +0000"
    run_git(repo, "add", "-A", env=env)
    run_git(repo, "commit", "-q", "-m", SUBJECT[name], env={**env, "GIT_AUTHOR_DATE": when, "GIT_COMMITTER_DATE": when})
    return run_git(repo, "rev-parse", "HEAD", env=env)


def append(path: Path, text: str) -> None:
    with path.open("a") as f:
        f.write(text)


def build_repo(tmp: Path, env: dict) -> dict:
    """建上面说的临时仓库，返回 {提交的名字: sha}。"""
    repo, sha = tmp / "repo", {}
    copy_worktree(repo, env)
    fake_herdr_files(repo, tmp / "herdr-files")
    (repo / "third_party" / "herdr" / "0.0.1").mkdir()
    (repo / "third_party" / "herdr" / "0.0.1" / "LICENSE").write_text("别的 herdr 版本的许可证\n")
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], env=env, check=True, timeout=60)
    sha["A"] = commit(repo, env, "A")
    run_git(repo, "tag", "-a", "v9.9.1", "-m", "drover v9.9.1", env=env)
    append(repo / "README.md", "\nB 加的一行\n")
    sha["B"] = commit(repo, env, "B")
    run_git(repo, "tag", "vfoo", env=env)
    run_git(repo, "tag", "v9.10.0-rc1", env=env)
    (repo / "docs" / "extra-note.md").write_text("C 加的一篇文档\n")
    sha["C"] = commit(repo, env, "C")
    run_git(repo, "tag", "v9.10.0", env=env)
    append(repo / "README.md", "\nD 加的一行\n")
    sha["D"] = commit(repo, env, "D")
    run_git(repo, "tag", "-a", "v9.10.1-rc1", "-m", "drover v9.10.1-rc1", env=env)
    herdr_license = repo / "third_party" / "herdr" / "0.9.5" / "LICENSE"
    kept = herdr_license.read_bytes()
    herdr_license.unlink()
    sha["E"] = commit(repo, env, "E")
    run_git(repo, "tag", "v9.10.2", env=env)
    herdr_license.write_bytes(kept)
    os.symlink("dispatch.md", repo / "flow" / "link.md")
    sha["F"] = commit(repo, env, "F")
    run_git(repo, "tag", "v9.10.3", env=env)
    (repo / "flow" / "link.md").unlink()
    pin = json.loads((repo / PIN).read_text())
    pin["sha256"]["linux-x86_64"] = "not-a-sha256"
    (repo / PIN).write_text(json.dumps(pin, indent=2) + "\n")
    sha["G"] = commit(repo, env, "G")
    run_git(repo, "tag", "v9.10.4", env=env)
    side = run_git(repo, "commit-tree", f"{sha['A']}^{{tree}}", "-p", sha["A"], "-m", "旁支上的提交", env=env)
    run_git(repo, "tag", "v9.9.9", side, env=env)
    (repo / "README.md").write_text("工作区里没提交的改动\n")
    (repo / "bin" / "untracked.txt").write_text("没跟踪的文件\n")
    return sha


def read_tar(path: Path) -> dict:
    """{条目名: (TarInfo, 内容)}"""
    with tarfile.open(path, "r:gz") as tar:
        return {m.name: (m, tar.extractfile(m).read() if m.isfile() else b"") for m in tar.getmembers()}


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


class PackTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = Path(tempfile.mkdtemp(prefix="drover-pack-test-"))
        cls.env = clean_git_env(cls.tmp)
        cls.sha = build_repo(cls.tmp, cls.env)
        cls.repo, cls.fakes = cls.tmp / "repo", cls.tmp / "herdr-files"
        cls.done = {}

    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(cls.tmp, True)

    # ---- 工具

    def run_pack(self, version: str, out: Path, herdr_dir: Path = None) -> subprocess.CompletedProcess:
        """跑临时仓库里那份脚本；当前目录不在仓库里（仓库是按脚本的位置认的）。"""
        env = {**self.env, HERDR_DIR_ENV: str(herdr_dir or self.fakes)}
        return subprocess.run([sys.executable, str(self.repo / "scripts" / "pack.py"), "--version", version,
                               "--out", str(out)], env=env, cwd=str(self.tmp), capture_output=True, text=True, timeout=300)

    def packed(self, version: str) -> Path:
        """打好的输出目录（同一个版本只打一次）。"""
        if version not in self.done:
            out = self.tmp / f"out-{version}"
            p = self.run_pack(version, out)
            self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
            type(self).done[version] = out
        return self.done[version]

    def committed(self, version: str, rel: str) -> bytes:
        return subprocess.run(["git", "-C", str(self.repo), "show", f"refs/tags/{version}:{rel}"], env=self.env,
                              capture_output=True, check=True, timeout=60).stdout

    def tracked(self, version: str, *dirs: str) -> list:
        return run_git(self.repo, "ls-tree", "-r", "--name-only", f"refs/tags/{version}", "--", *dirs,
                       env=self.env).splitlines()

    def release(self, out: Path, version: str) -> dict:
        return json.loads(read_tar(out / SMALL)[f"drover-{version}/RELEASE.json"][1])

    def assert_no_package(self, version: str, *words: str, herdr_dir: Path = None) -> None:
        """这次打包失败：退出码非 0、报错里有这些词、输出目录里一个产物都没有（事先放的旧包也删了），别的文件不动。"""
        out = Path(tempfile.mkdtemp(prefix="out-", dir=self.tmp))
        for stale in (SMALL, FULL["linux-x86_64"], "VERSION", "SHA256SUMS", "keep.txt"):
            (out / stale).write_text("上一次留下的\n")
        p = self.run_pack(version, out, herdr_dir)
        self.assertNotEqual(p.returncode, 0, p.stdout + p.stderr)
        for word in words:
            self.assertIn(word, p.stderr)
        self.assertEqual(sorted(os.listdir(out)), ["keep.txt"], p.stderr)

    # ---- 用例

    def test_small_package_holds_the_tagged_commit(self) -> None:
        out = self.packed("v9.10.0")
        self.assertEqual(sorted(os.listdir(out)), OUTPUTS)
        small = read_tar(out / SMALL)
        prefix = "drover-v9.10.0/"
        self.assertTrue(all(name.startswith(prefix) and info.isfile() for name, (info, _) in small.items()), sorted(small))
        names = {name[len(prefix):] for name in small}
        self.assertEqual({name.split("/")[0] for name in names}, TOP_NAMES)
        self.assertEqual([name for name in MUST_HAVE if name not in names], [])
        self.assertEqual([name for name in names if name.startswith(MUST_NOT_HAVE)], [])
        self.assertEqual([name for name in self.tracked("v9.10.0", *WHOLE_DIRS) if name not in names], [])
        self.assertEqual({name for name in names if name.startswith("selftest/")}, {"selftest/live_herdr.py"})
        self.assertEqual({name for name in names if name.startswith("third_party/herdr/")},  # 只带钉的那个版本的
                         {"third_party/herdr/0.9.5/LICENSE", "third_party/herdr/0.9.5/THIRD-PARTY-NOTICES.txt"})
        self.assertEqual([name for name in names if name.startswith("docs/") and not name.endswith(".md")], [])
        for name in sorted(names - {"RELEASE.json"}):  # 内容是 tag 那个提交的：不是后面的提交，也不是工作区
            self.assertEqual(small[prefix + name][1], self.committed("v9.10.0", name), name)
        self.assertIn("B 加的一行", small[prefix + "README.md"][1].decode())
        modes = {name: small[prefix + name][0].mode for name in ("bin/drover", "install.sh", "install.py", "RELEASE.json")}
        self.assertEqual(modes, {"bin/drover": 0o755, "install.sh": 0o755, "install.py": 0o644, "RELEASE.json": 0o644})
        owners = {(info.uid, info.gid, info.uname, info.gname) for info, _ in small.values()}
        self.assertEqual(owners, {(0, 0, "", "")})

    def test_full_packages_add_only_this_platforms_herdr(self) -> None:
        out = self.packed("v9.10.0")
        small = read_tar(out / SMALL)
        for plat, filename in FULL.items():
            with self.subTest(platform=plat):
                full = read_tar(out / filename)
                herdr_info, herdr_data = full.pop("drover-v9.10.0/herdr/herdr")
                self.assertEqual(herdr_data, (self.fakes / f"herdr-{plat}").read_bytes())
                self.assertEqual(herdr_info.mode, 0o755)
                self.assertEqual(sorted(full), sorted(small))
                for name, (info, data) in small.items():
                    self.assertEqual((full[name][0].mode, full[name][1]), (info.mode, data), name)

    def test_release_json_version_and_sums(self) -> None:
        out = self.packed("v9.10.0")
        release = self.release(out, "v9.10.0")
        self.assertEqual(list(release), ["schema", "version", "commit", "built_at", "platform", "herdr", "history"])
        self.assertEqual({k: release[k] for k in ("schema", "version", "commit", "built_at", "platform")},
                         {"schema": 1, "version": "v9.10.0", "commit": self.sha["C"], "built_at": C_BUILT_AT,
                          "platform": "any"})
        self.assertEqual(release["herdr"], json.loads(self.committed("v9.10.0", PIN)))
        self.assertEqual(release["history"], [
            {"version": "v9.10.0", "commit": self.sha["C"], "titles": [SUBJECT["C"], SUBJECT["B"]]},
            {"version": "v9.9.1", "commit": self.sha["A"], "titles": [SUBJECT["A"]]}])
        texts = {name: read_tar(out / name)["drover-v9.10.0/RELEASE.json"][1] for name in PACKAGES}
        self.assertEqual(len(set(texts.values())), 1, "五个包里的 RELEASE.json 应该是同一份")
        self.assertEqual((out / "VERSION").read_text(), f"version=v9.10.0\ncommit={self.sha['C']}\nherdr=0.9.5\n")
        listed = sorted([*PACKAGES, "install.sh"])
        self.assertEqual((out / "SHA256SUMS").read_text(), "".join(f"{sha256(out / name)}  {name}\n" for name in listed))
        self.assertEqual((out / "install.sh").read_bytes(), self.committed("v9.10.0", "install.sh"))

    def test_prerelease_puts_itself_first_in_history(self) -> None:
        out = self.packed("v9.10.1-rc1")
        self.assertTrue(all(name.startswith("drover-v9.10.1-rc1/") for name in read_tar(out / SMALL)))
        history = self.release(out, "v9.10.1-rc1")["history"]
        self.assertEqual(history[0], {"version": "v9.10.1-rc1", "commit": self.sha["D"], "titles": [SUBJECT["D"]]})
        self.assertEqual([item["version"] for item in history], ["v9.10.1-rc1", "v9.10.0", "v9.9.1"])
        self.assertEqual((out / "VERSION").read_text().splitlines()[0], "version=v9.10.1-rc1")

    def test_same_input_gives_same_bytes(self) -> None:
        first, second = self.packed("v9.10.0"), self.tmp / "out-again"
        p = self.run_pack("v9.10.0", second)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertEqual({name: sha256(second / name) for name in OUTPUTS}, {name: sha256(first / name) for name in OUTPUTS})
        for name in PACKAGES:  # 两遍挨得近，光比字节看不出有没有用到钟：时间取的是提交时间，gzip 头里不带时间和文件名
            self.assertEqual({info.mtime for info, _ in read_tar(first / name).values()}, {C_TIME}, name)
            head = (first / name).read_bytes()[:8]
            self.assertEqual((head[3], head[4:8]), (0, b"\0\0\0\0"), name)

    def test_wrong_herdr_checksum_leaves_no_package(self) -> None:
        bad = self.tmp / "herdr-bad"
        shutil.copytree(self.fakes, bad)
        data = bytearray((bad / "herdr-linux-x86_64").read_bytes())
        data[0] ^= 1
        (bad / "herdr-linux-x86_64").write_bytes(bytes(data))
        expected = json.loads(self.committed("v9.10.0", PIN))["sha256"]["linux-x86_64"]
        self.assert_no_package("v9.10.0", "linux-x86_64", expected, hashlib.sha256(data).hexdigest(), herdr_dir=bad)

    def test_bad_input_leaves_no_package(self) -> None:
        missing = self.tmp / "herdr-missing"
        shutil.copytree(self.fakes, missing)
        (missing / "herdr-macos-x86_64").unlink()
        cases = {"仓库里没有这个 tag": ("v9.9.8", ["v9.9.8"], None),
                 "tag 在但版本号不合规": ("vfoo", ["vfoo"], None),
                 "DROVER_PACK_HERDR_DIR 里缺一个文件": ("v9.10.0", ["herdr-macos-x86_64"], missing),
                 "提交里缺 herdr 的许可证": ("v9.10.2", ["third_party/herdr/0.9.5/LICENSE"], None),
                 "要带的范围里有软链": ("v9.10.3", ["flow/link.md"], None),
                 "pin.json 的校验值不是 64 位十六进制": ("v9.10.4", [PIN], None)}
        for label, (version, words, herdr_dir) in cases.items():
            with self.subTest(label):
                self.assert_no_package(version, *words, herdr_dir=herdr_dir)

    def test_out_at_repo_root_is_refused(self) -> None:
        """--out 解析后是仓库根：产物 install.sh 和源码的 install.sh 同名，所以什么都不删、不写。"""
        link = self.tmp / "link-to-repo"
        os.symlink(self.repo, link)
        source = self.repo / "install.sh"
        spellings = {"绝对路径": self.repo, "相对路径": Path("repo"), "软链": link}
        if (self.tmp / "REPO").is_dir():  # 文件系统不分大小写（macOS 默认）时，换个大小写也是同一个目录
            spellings["大小写不同的写法"] = self.tmp / "REPO"
        for label, out in spellings.items():
            with self.subTest(label):
                source.write_bytes(self.committed("v9.10.0", "install.sh") + "# 没提交的改动\n".encode())
                source.chmod(0o755)
                before = (source.read_bytes(), source.stat().st_mode, sorted(os.listdir(self.repo)))
                p = self.run_pack("v9.10.0", out)
                self.assertNotEqual(p.returncode, 0, p.stdout + p.stderr)
                self.assertIn("install.sh", p.stderr)
                self.assertEqual((source.read_bytes(), source.stat().st_mode, sorted(os.listdir(self.repo))), before)


class PinTests(unittest.TestCase):
    """仓库里真的那份 pin.json 和跟它走的许可证文件。"""

    def test_pin_matches_the_official_layout(self) -> None:
        pin = json.loads((PKG / PIN).read_text())
        self.assertEqual(sorted(pin), ["assets", "protocol", "sha256", "version"])
        self.assertIsInstance(pin["protocol"], int)
        base = f"https://github.com/herdrdev/herdr/releases/download/v{pin['version']}"
        self.assertEqual(pin["assets"], {plat: f"{base}/herdr-{plat}" for plat in PLATFORMS})
        self.assertEqual(sorted(pin["sha256"]), sorted(PLATFORMS))
        self.assertEqual([v for v in pin["sha256"].values() if not re.fullmatch(r"[0-9a-f]{64}", v)], [])
        for name in ("LICENSE", "THIRD-PARTY-NOTICES.txt"):
            path = PKG / "third_party" / "herdr" / pin["version"] / name
            self.assertTrue(path.is_file() and path.stat().st_size > 0, str(path))


if __name__ == "__main__":
    unittest.main()
