#!/usr/bin/env python3
"""打 drover 的发布包（只用标准库，Python 3.9+）：

  python3 scripts/pack.py --version v0.4.0 --out dist

--version 是这个仓库（脚本所在的那个）里已有的 tag，只认 vX.Y.Z 和 vX.Y.Z-后缀（如 v0.4.0-rc1）。包的内容取自 tag 指向的
提交（git 对象），不读工作区：没提交的改动进不了包，文件权限是 git 记的那个，不随本机 umask 变。

往 --out 写这些文件（开工先删掉里面上一次的同名产物；全部在内存里做完才开始写，做的过程中失败不出包、退出码 1。落盘是
一个个写的，SHA256SUMS 最后写：写到一半被杀，--out 里会留下一部分文件）：
  drover.tar.gz               通用小包，顶层目录 drover-<版本>/，带哪些文件见 packaged()，另加打包时生成的 RELEASE.json
  drover-<系统>.tar.gz        全包 = 小包的全部条目 + herdr/herdr（这个系统的 herdr 官方原字节，权限 0755）；
                              third_party/herdr/pin.json 里有几个系统就出几个
  install.sh                  提交里那份的原字节
  VERSION                     三行：version=<版本>、commit=<40 位 sha>、herdr=<钉的 herdr 版本>
  SHA256SUMS                  各个包和 install.sh，每行 "<sha256>  <文件名>"（shasum -a 256 -c 能直接核）

herdr 的官方文件：默认从 pin.json 写的地址下载；环境变量 DROVER_PACK_HERDR_DIR=<目录> 时改读 <目录>/herdr-<系统>
（文件名是地址的最后一段），不联网。每个文件都对过 pin.json 的 sha256 才开始出包。不重试、不缓存：取不到就重跑。

同样的输入打出来字节相同：tar 条目按路径排序，时间全用这个提交的提交时间，属主是 0、名字留空，gzip 头里不带时间和文件名；
RELEASE.json 的 built_at 也是提交时间。不同版本的 zlib 压出的字节可能不同，解开后的内容相同。
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import http.client
import io
import json
import os
import re
import subprocess
import sys
import tarfile
import time
import urllib.request
from pathlib import Path
from typing import Optional

REPO = Path(__file__).resolve().parent.parent
PIN_PATH = "third_party/herdr/pin.json"
HERDR_DIR_ENV = "DROVER_PACK_HERDR_DIR"
DOWNLOAD_TIMEOUT = 60  # 秒：连接、每次读各等这么久
# 自动构建的 tag 过滤 v* 也会放进 vfoo，在这里挡住。第 4 组是后缀：有后缀的是预发布版，不进 history 的"发布过的版本"。
VERSION_RE = re.compile(r"^v(\d+)\.(\d+)\.(\d+)(-[0-9A-Za-z.]+)?$")
HERDR_VERSION_RE = re.compile(r"^\d+(\.\d+)+$")
PLATFORM_RE = re.compile(r"^[a-z0-9_]+-[a-z0-9_]+$")
ASSET_URL_RE = re.compile(r"^https://[^\s?#]+/[^\s/?#]+$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
ROOT_FILES = ("install.sh", "install.py", "LICENSE", "README.md")
WHOLE_DIRS = ("bin", "flow", "hooks", "codex", "profiles")
SINGLE_FILES = ("selftest/live_herdr.py",)
HERDR_LICENSE_FILES = ("LICENSE", "THIRD-PARTY-NOTICES.txt")
FILE_MODES = {"100644": 0o644, "100755": 0o755}
SMALL_PACKAGE = "drover.tar.gz"
FIXED_OUTPUTS = (SMALL_PACKAGE, "install.sh", "VERSION", "SHA256SUMS")


class PackError(Exception):
    """打不了包；说明直接给人看。"""


def git(*args: str, stdin: bytes = b"") -> bytes:
    p = subprocess.run(["git", "-C", str(REPO), *args], input=stdin, capture_output=True)
    if p.returncode != 0:
        raise PackError(f"git {' '.join(args)} 失败：{p.stderr.decode(errors='replace').strip()}")
    return p.stdout


def tag_commits(pattern: str, *filters: str) -> dict:
    """{tag 名: 它指向的提交}。附注 tag 取它指向的提交（%(*objectname)），轻量 tag 的 objectname 就是提交。"""
    out = git("for-each-ref", *filters, "--format=%(refname:strip=2) %(objectname) %(*objectname)", pattern).decode()
    tags = {}
    for line in out.splitlines():
        name, obj, peeled = line.split(" ")
        tags[name] = peeled or obj
    return tags


def tree_files(commit: str) -> dict:
    """这个提交里的全部文件：{路径: (git 记的权限, blob 的 sha)}。"""
    files = {}
    for entry in filter(None, git("ls-tree", "-r", "-z", commit).split(b"\0")):
        meta, path = entry.split(b"\t", 1)
        mode, _kind, sha = meta.decode().split(" ")
        files[path.decode()] = (mode, sha)
    return files


def read_blobs(shas: list) -> list:
    out = git("cat-file", "--batch", stdin="".join(f"{sha}\n" for sha in shas).encode())
    blobs, pos = [], 0
    for sha in shas:
        end = out.index(b"\n", pos)
        head = out[pos:end].decode().split(" ")  # "<sha> blob <字节数>"，后面跟内容和一个换行
        if len(head) != 3 or head[1] != "blob":
            raise PackError(f"git 对象 {sha} 读不出文件内容：{' '.join(head)}")
        size = int(head[2])
        blobs.append(out[end + 1:end + 1 + size])
        pos = end + size + 2
    return blobs


def asset_ok(platform: str, url: object, digest: object) -> bool:
    return bool(PLATFORM_RE.match(platform) and ASSET_URL_RE.match(url) and SHA256_RE.match(digest))


def load_pin(data: bytes) -> dict:
    """pin.json 在进来的地方查一次：系统名要拿来拼文件名，地址要拿去下载，后面都直接用。"""
    try:
        pin = json.loads(data)
        assets, sums = pin["assets"], pin["sha256"]
        ok = (isinstance(pin["protocol"], int) and bool(HERDR_VERSION_RE.match(pin["version"])) and bool(assets)
              and sorted(assets) == sorted(sums) and all(asset_ok(plat, assets[plat], sums[plat]) for plat in assets))
    except (ValueError, KeyError, TypeError):
        ok = False
    if not ok:
        raise PackError(f"{PIN_PATH} 的内容不对：要有 version（如 0.9.5）、protocol（整数）、assets（<系统>-<CPU> → https 地址）、"
                        "sha256（同一组系统名 → 64 位小写十六进制）")
    return pin


def packaged(path: str, herdr_version: str) -> bool:
    """这个文件进不进包（两种包带的仓库文件一样）。third_party/herdr/ 下只带钉的那个版本的许可证文件，pin.json 和别的版本
    不带：包里的 herdr 版本信息只有 RELEASE.json 一份。docs/ 只带 .md（不带图片、architecture.html）。"""
    top, _, rest = path.partition("/")
    if not rest:
        return path in ROOT_FILES
    if top == "third_party":
        return not rest.startswith("herdr/") or rest.startswith(f"herdr/{herdr_version}/")
    if top == "docs":
        return path.endswith(".md")
    return top in WHOLE_DIRS or path in SINGLE_FILES


def package_files(commit: str, files: dict, herdr_version: str) -> list:
    """要带进包的仓库文件：[(路径, 权限, 内容)]。"""
    required = [*ROOT_FILES, *(f"third_party/herdr/{herdr_version}/{name}" for name in HERDR_LICENSE_FILES)]
    missing = [path for path in required if path not in files]
    if missing:
        raise PackError(f"提交 {commit[:12]} 里没有 {'、'.join(missing)}")
    chosen = sorted(path for path in files if packaged(path, herdr_version))
    odd = [path for path in chosen if files[path][0] not in FILE_MODES]
    if odd:
        raise PackError(f"要带进包的范围里有不是普通文件的条目（软链或子模块）：{'、'.join(odd)}")
    blobs = read_blobs([files[path][1] for path in chosen])
    return [(path, FILE_MODES[files[path][0]], blob) for path, blob in zip(chosen, blobs)]


def herdr_binary(url: str, local_dir: Optional[str]) -> bytes:
    if local_dir:
        path = Path(local_dir) / url.rsplit("/", 1)[1]
        try:
            return path.read_bytes()
        except OSError as e:
            raise PackError(f"{HERDR_DIR_ENV} 指的目录里读不到 {path}：{e.strerror}")
    request = urllib.request.Request(url, headers={"User-Agent": "drover-pack"})
    try:
        with urllib.request.urlopen(request, timeout=DOWNLOAD_TIMEOUT) as response:
            return response.read()
    except (OSError, http.client.HTTPException) as e:  # 连不上、超时、HTTP 状态不对是 OSError；传到一半断了是后一种
        raise PackError(f"下载 {url} 失败：{e!r}。重跑一次；要用本机已有的文件，把 {HERDR_DIR_ENV} 设成放着它们的目录")


def verified_herdr(pin: dict, local_dir: Optional[str]) -> dict:
    """{系统名: herdr 官方文件的字节}，每个都对过 pin.json 的 sha256。"""
    binaries = {}
    for platform, url in pin["assets"].items():
        data = herdr_binary(url, local_dir)
        actual = hashlib.sha256(data).hexdigest()
        if actual != pin["sha256"][platform]:
            source = f"{HERDR_DIR_ENV}={local_dir}" if local_dir else url
            raise PackError(f"herdr {platform} 的校验值对不上：{PIN_PATH} 写的是 {pin['sha256'][platform]}，取到的文件"
                            f"（{source}，{len(data)} 字节）是 {actual}")
        binaries[platform] = data
    return binaries


def history(version: str, commit: str) -> list:
    """[{version, commit, titles}]，新的在前。第 0 项是正在打的这个版本；后面是从它的提交能走到的发布版本（只认 vX.Y.Z，别的
    分支上的 tag 不算），按版本号的数字从大到小。titles 是后一项到这一项之间的提交标题（新的在前，不截断），最老的一项取它能
    走到的全部提交。"""
    released = []
    for name, sha in tag_commits("refs/tags/v*", f"--merged={commit}").items():
        m = VERSION_RE.match(name)
        if m and not m.group(4) and name != version:
            released.append((tuple(int(x) for x in m.groups()[:3]), name, sha))
    chain = [(version, commit)] + [(name, sha) for _, name, sha in sorted(released, reverse=True)]
    older = [f"{sha}.." for _, sha in chain[1:]] + [""]
    return [{"version": name, "commit": sha,
             "titles": git("log", "--format=%s", since + sha).decode(errors="replace").splitlines()}
            for (name, sha), since in zip(chain, older)]


def release_json(version: str, commit: str, commit_time: int, pin: dict) -> bytes:
    """包里的 RELEASE.json。各个包是同一份（platform 写 any）：全包里的 herdr/herdr 被入口挪走以后，两种包解出来的目录一个样。"""
    release = {"schema": 1, "version": version, "commit": commit,
               "built_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(commit_time)), "platform": "any",
               "herdr": pin, "history": history(version, commit)}
    return (json.dumps(release, ensure_ascii=False, indent=2) + "\n").encode()


def tar_gz(top: str, entries: list, mtime: int) -> bytes:
    """entries：[(包里的路径, 权限, 内容)]，都放在顶层目录 top 下。"""
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w", format=tarfile.PAX_FORMAT) as tar:
        for path, mode, data in sorted(entries):
            info = tarfile.TarInfo(f"{top}/{path}")
            info.size, info.mode, info.mtime = len(data), mode, mtime
            tar.addfile(info, io.BytesIO(data))
    packed = io.BytesIO()
    # 不用 gzip.compress：Python 3.11 前后它写的头不一样。filename="" 时头里不带文件名。
    with gzip.GzipFile(filename="", fileobj=packed, mode="wb", compresslevel=9, mtime=0) as gz:
        gz.write(raw.getvalue())
    return packed.getvalue()


def build(version: str, herdr_dir: Optional[str]) -> dict:
    """{产物的文件名: 内容}，SHA256SUMS 排在最后。"""
    if not VERSION_RE.match(version):
        raise PackError(f"版本号 {version} 不合规：只认 vX.Y.Z 和 vX.Y.Z-后缀（如 v0.4.0、v0.4.0-rc1）")
    commit = tag_commits(f"refs/tags/{version}").get(version)
    if not commit:
        raise PackError(f"仓库 {REPO} 里没有 tag {version}（包的内容取自 tag 指向的提交，先打 tag）")
    files = tree_files(commit)
    if PIN_PATH not in files:
        raise PackError(f"提交 {commit[:12]} 里没有 {PIN_PATH}")
    pin = load_pin(read_blobs([files[PIN_PATH][1]])[0])
    entries = package_files(commit, files, pin["version"])
    binaries = verified_herdr(pin, herdr_dir)
    commit_time = int(git("log", "-1", "--format=%ct", commit))
    entries.append(("RELEASE.json", 0o644, release_json(version, commit, commit_time, pin)))
    top = f"drover-{version}"
    outputs = {SMALL_PACKAGE: tar_gz(top, entries, commit_time)}
    for platform, binary in binaries.items():
        outputs[f"drover-{platform}.tar.gz"] = tar_gz(top, [*entries, ("herdr/herdr", 0o755, binary)], commit_time)
    outputs["install.sh"] = dict((path, data) for path, _, data in entries)["install.sh"]
    sums = "".join(f"{hashlib.sha256(outputs[name]).hexdigest()}  {name}\n" for name in sorted(outputs))
    outputs["VERSION"] = f"version={version}\ncommit={commit}\nherdr={pin['version']}\n".encode()
    outputs["SHA256SUMS"] = sums.encode()
    return outputs


def clear_outputs(out: Path) -> None:
    """删掉输出目录里上一次的产物（只删这些名字，别的不动）：这次失败时，旧包不会被当成这次打的。"""
    for path in [*(out / name for name in FIXED_OUTPUTS), *out.glob("drover-*.tar.gz")]:
        if path.is_file() or path.is_symlink():
            path.unlink()


def main(argv: Optional[list] = None) -> int:
    parser = argparse.ArgumentParser(prog="python3 scripts/pack.py", description="打 drover 的发布包（小包、各系统的全包、"
                                     "install.sh、VERSION、SHA256SUMS）。内容取自 tag 指向的提交。")
    parser.add_argument("--version", required=True, metavar="TAG", help="仓库里已有的 tag：vX.Y.Z 或 vX.Y.Z-后缀")
    parser.add_argument("--out", required=True, type=Path, metavar="目录", help="产物写到这里（没有就建）")
    args = parser.parse_args(argv)
    try:
        # 产物 install.sh 和源码的 install.sh 同名：在删、写任何东西之前挡住。比的是"是不是同一个目录"（软链、相对路径、
        # 不分大小写的文件系统上换个大小写的写法都算），不比路径的字符串。
        if args.out.is_dir() and args.out.samefile(REPO):
            raise PackError(f"--out 指的是仓库根目录 {REPO}：产物 install.sh 会盖掉源码的 install.sh。换一个目录（如 dist）")
        clear_outputs(args.out)
        outputs = build(args.version, os.environ.get(HERDR_DIR_ENV))
    except PackError as e:
        print(f"pack: {e}。没有出包", file=sys.stderr)
        return 1
    args.out.mkdir(parents=True, exist_ok=True)
    for name, data in outputs.items():
        (args.out / name).write_bytes(data)
        print(f"{len(data):>10}  {name}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
