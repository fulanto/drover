#!/bin/sh
# drover 安装入口，三种跑法：
#
#   ./install.sh [install.py 的参数...]
#       clone 之后（或者在解开的发布包里）在包根目录跑：检查系统和 git、python3，把参数原样交给旁边的 install.py。
#
#   curl -fsSL https://github.com/fulanto/drover/releases/latest/download/install.sh | sh -s -- [install.py 的参数...]
#       不用 clone：查发布页上最新的版本（加 --version vX.Y.Z 装指定的版本）、下发布包、对校验值、解到
#       <状态目录>/releases/<版本>，再跑新包的 install.py --mode release <其余参数>。单独下了这个脚本来跑（旁边没有
#       install.py），或者在 clone 里带了 --version，也走这条。
#
#   sh install.sh --print-latest
#   sh install.sh --fetch [--version vX.Y.Z]
#       给 drover 的自动更新调的，不跑 install.py、不要求有 git。--print-latest 把发布页上 VERSION 的内容原样打到标准输出；
#       --fetch 下载、校验、解包（不给 --version 就是最新的），标准输出最后一行是 <状态目录>/releases/<版本> 的绝对路径。
#
# 检查系统（这一版完整支持 macOS；Linux 能装、未实测；Windows 暂不支持）和 install.py 自己要的 git、python3（3.9 及以上）：
# 缺了就给出官方的安装命令并停下，不替你装（要管理员权限或弹系统对话框）。都在就把参数交给 install.py，后面的事
# （缺 herdr、选定宿主的 claude / codex、飞书要的 Node 时一句话问你要不要一起装，装 Claude Code / Codex 两套入口）都由它做。
#
# 下载（后两种跑法）：
# - 下哪个包：<状态目录>/tools/herdr/<VERSION 里钉的 herdr 版本>/herdr 不在，就下这个系统的全包 drover-<系统>-<CPU>.tar.gz
#   （带 herdr），把里面的 herdr/herdr 挪到那个位置；在就下通用小包 drover.tar.gz。两种包解出来的 releases/<版本> 一个样，
#   里面不留 herdr 程序。--fetch 返回 0 就保证包目录和钉的那个 herdr 都在。
# - 先取校验清单 SHA256SUMS，包对上了才解；解在 releases/ 下的临时目录里，核对过 RELEASE.json 再改名成 releases/<版本>，
#   中途失败机器上什么都没换。已经有同版本的完整目录直接用；它的 RELEASE.json 和 VERSION 的 commit 对不上（同一个版本号
#   重发过）就重下。
# - 下到一半的包留在 <状态目录>/downloads/<版本>/，重跑接着下；成功后整个 downloads/ 删掉。
# - 环境变量：DROVER_RELEASE_BASE 发布页前缀（默认 https://github.com/fulanto/drover/releases；它下面要有
#   latest/download/<文件> 和 download/<版本>/<文件>，http(s):// 和 file:// 都行）；DROVER_STATE_DIR 状态目录（默认 ~/.drover）；
#   DROVER_FETCH_TRIES 每个文件最多下几次（默认 3）；DROVER_FETCH_MAX_TIME 每个文件每次下载最多多少秒（默认不限，只在卡住
#   时断开：每秒不到 1 KB 持续 60 秒）。
# - 退出码：0 成功；1 其他（缺命令、目录写不了、没有给这个系统打的包）；2 参数错；3 发布页上还没有 VERSION（一个版本都没发）；
#   4 连不上或下载失败（包括要的版本发布页上没有）；5 校验值不对；6 解包失败，或者包里、VERSION 里的版本和要的对不上。
#   失败时标准错误的最后一行是一句原因。装的那种跑法下完包之后，退出码是 install.py 的。
#
# 只用 POSIX sh（macOS 自带的 sh、Linux 的 dash 都能跑）和系统自带的 curl、tar、gzip、sha256sum / shasum；RELEASE.json 用
# python3 读。所有步骤都在函数里，最后才在一对花括号里调 main：脚本经管道只下到一半时什么都不会执行。

set -u

RELEASE_BASE_DEFAULT=https://github.com/fulanto/drover/releases
SMALL_ASSET=drover.tar.gz

# 退出时要清的东西（cleanup）：临时目录、解包用的目录、放到一半的 herdr。
work=
stage=
herdr_tmp=

say() { printf '%s\n' "$*" >&2; }

# die <退出码> <一句原因>：这一句是标准错误的最后一行（自动更新把它接进自己的报错）。
die() {
  die_code=$1
  shift
  say "install.sh：$*"
  exit "$die_code"
}

# ---------------------------------------------------------------- 装之前的检查（在 clone / 包里跑、管道跑都做）

check_os() {
  os=$(uname -s 2>/dev/null || echo unknown)
  case "$os" in
    Darwin) os_name=macOS ;;
    Linux)
      os_name=Linux
      say "install.sh：Linux 上能装，但这一版没有实测过（只在 macOS 上完整测过），遇到问题欢迎反馈。"
      ;;
    *)
      # 变量后面紧跟中文标点时要写 ${os}：macOS 的 /bin/sh（bash 3.2）会把后面的字节也当成变量名。
      say "install.sh：drover 这一版只支持 macOS（Linux 能装，但未实测），当前系统是 ${os}。"
      say "Windows 暂不支持：原生 Windows 上 drover 起不来（用到了只有 Unix 才有的文件锁和终端控制），herdr 的插件在 Windows 上也还是预览。"
      say "想先试的，可以在 WSL2 的 Ubuntu 里按 Linux 的方式装（未实测，出了问题欢迎反馈），见 https://github.com/fulanto/drover/blob/main/docs/install.md 的「依赖」一节。"
      exit 1
      ;;
  esac
}

# check_git_python <装好之后怎么办的那半句>
check_git_python() {
  missing=0

  # 只看 command -v 不够：macOS 没装命令行工具时，/usr/bin/git、/usr/bin/python3 是占位程序，一运行就弹安装对话框并报错。
  if ! git --version >/dev/null 2>&1; then
    missing=1
    say "缺 git（drover 给每个任务条目建 git worktree）。官方安装方式（https://git-scm.com/install/）："
    if [ "$os_name" = macOS ]; then
      say "  xcode-select --install     # Apple 的命令行工具，带 git 和 python3"
      say "  brew install git           # 或者用 Homebrew"
    else
      say "  sudo apt-get install git   # Debian / Ubuntu"
      say "  sudo dnf install git       # Fedora"
      say "  sudo pacman -S git         # Arch"
      say "  （其他发行版见 https://git-scm.com/install/linux）"
    fi
  fi

  py_ok=0
  if python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' >/dev/null 2>&1; then
    py_ok=1
  elif python3 --version >/dev/null 2>&1; then
    missing=1
    say "python3 版本太旧：$(python3 --version 2>&1)，install.py 和 drover CLI 要 3.9 及以上。"
  else
    missing=1
    say "缺 python3（install.py 和 drover CLI 都是 python3 标准库脚本）。"
  fi
  if [ "$py_ok" = 0 ]; then
    if [ "$os_name" = macOS ]; then
      say "  xcode-select --install     # Apple 的命令行工具自带 python3"
      say "  brew install python        # 或者 Homebrew"
      say "  或者 python.org 的安装包：https://www.python.org/downloads/macos/"
    else
      say "  多数发行版自带 python3；没有就用包管理器装，比如："
      say "  sudo apt-get install python3   # Debian / Ubuntu"
      say "  sudo dnf install python3       # Fedora"
    fi
  fi

  if [ "$missing" = 1 ]; then
    say ""
    say "装好上面缺的，${1}。"
    exit 1
  fi
}

# ---------------------------------------------------------------- 下载

cleanup() {
  [ -n "$work" ] && rm -rf "$work"
  [ -n "$stage" ] && rm -rf "$stage"
  [ -n "$herdr_tmp" ] && rm -f "$herdr_tmp"
  return 0
}

need_cmd() {
  command -v "$1" >/dev/null 2>&1 || die 1 "缺 $1（$2）。装好再重跑。"
}

# 下载的几种跑法开头都做：读环境变量、查 curl、建临时目录（退出时删）。
start_download() {
  base=${DROVER_RELEASE_BASE:-$RELEASE_BASE_DEFAULT}
  base=${base%/}
  tries=${DROVER_FETCH_TRIES:-3}
  case "$tries" in
    '' | 0* | *[!0-9]*) die 2 "DROVER_FETCH_TRIES 要是正整数（每个文件最多下几次），现在是 ${tries}。" ;;
  esac
  max_time=${DROVER_FETCH_MAX_TIME:-}
  case "$max_time" in
    . | *.*.* | *[!0-9.]*) die 2 "DROVER_FETCH_MAX_TIME 要是秒数（每个文件每次下载最多多久），现在是 ${max_time}。" ;;
  esac
  need_cmd curl "下载发布包用"
  need_cmd mktemp "建临时目录用"
  work=$(mktemp -d "${TMPDIR:-/tmp}/drover-install.XXXXXX") || die 1 "建不了临时目录（${TMPDIR:-/tmp} 下）。"
  trap cleanup EXIT
  trap 'exit 129' HUP
  trap 'exit 130' INT
  trap 'exit 143' TERM
}

# 下包、校验、解包要用的命令（--print-latest 用不到）。
need_fetch_tools() {
  need_cmd tar "解发布包用"
  if command -v sha256sum >/dev/null 2>&1; then
    sha_cmd=sha256sum
  elif command -v shasum >/dev/null 2>&1; then
    sha_cmd="shasum -a 256"
  else
    die 1 "缺 sha256sum / shasum（对发布包的校验值用）。装好再重跑。"
  fi
}

# 状态目录的绝对路径（和 bin/drover 一样：DROVER_STATE_DIR 优先、认开头的 ~，没设是 ~/.drover）。这里不建它。
set_state_dir() {
  state=${DROVER_STATE_DIR:-"~/.drover"}
  case "$state" in
    "~" | "~/"*)
      [ -n "${HOME:-}" ] || die 1 "不知道状态目录在哪：HOME 没设（可以设 DROVER_STATE_DIR）。"
      state=$HOME${state#"~"}
      ;;
  esac
  case "$state" in
    /*) ;;
    *) state=$PWD/$state ;;
  esac
}

# safe_name <值>：要拼进路径的值（版本号）只能是字母、数字、点、下划线、连字符，不以点或连字符开头。
safe_name() {
  case "$1" in
    '' | .* | -* | *[!A-Za-z0-9._-]*) return 1 ;;
  esac
}

# download <地址> <存到哪> [resume]：下一个文件，最多试 $tries 次（两次之间停 2 秒）。带 resume 时已有的半截接着下。
# 返回 0 下到了；1 发布页上没有这个文件（HTTP 404；file:// 的地址是文件不在），不重试；2 试完了还没下到。
# 之后 dl_url、dl_try、curl_rc 是地址、试了几次、curl 最后一次的退出码（curl 自己的报错已经打在标准错误上）。
download() {
  dl_url=$1
  dl_dest=$2
  dl_resume=${3:-}
  dl_try=0
  while :; do
    dl_try=$((dl_try + 1))
    # 卡住就断开（每秒不到 1 KB 持续 60 秒），不给整个下载设总时限：包有十来 MB，慢线上要下很久。
    set -- -fL --connect-timeout 20 --speed-limit 1024 --speed-time 60
    [ -n "$max_time" ] && set -- "$@" --max-time "$max_time"
    if [ -n "$dl_resume" ]; then
      set -- "$@" -C -
      # 包大，在终端里跑时让 curl 画进度条。
      if [ -t 2 ]; then set -- "$@" --progress-bar; else set -- "$@" -sS; fi
    else
      set -- "$@" -sS
      rm -f "$dl_dest"
    fi
    dl_http=$(curl "$@" -o "$dl_dest" -w '%{http_code}' "$dl_url")
    curl_rc=$?
    [ "$curl_rc" = 0 ] && return 0
    if [ "$dl_http" = 404 ] || [ "$curl_rc" = 37 ]; then
      return 1
    fi
    # 手里的半截接不上：服务器不认续传（curl 退出码 33），或者半截比发布页上的文件还长（HTTP 416，file:// 是退出码 36）。
    # 删掉从头下，这一次不算数。删了就没有半截了，下一轮走不到这里。
    if [ -s "$dl_dest" ] && { [ "$curl_rc" = 33 ] || [ "$curl_rc" = 36 ] || [ "$dl_http" = 416 ]; }; then
      rm -f "$dl_dest"
      dl_try=$((dl_try - 1))
      continue
    fi
    [ "$dl_try" -ge "$tries" ] && return 2
    sleep 2
  done
}

# get <文件名> <存到哪> [resume]：下 $version 这一版的一个文件，下不到按 4 退出。
get() {
  download "$base/download/$version/$1" "$2" "${3:-}"
  case $? in
    0) ;;
    1) die 4 "发布页上 ${version} 这一版没有 $1（版本号不对，或者这一版的文件还没传完）：${dl_url}" ;;
    *) die 4 "下载 ${dl_url} 失败（试了 ${dl_try} 次，curl 退出码 ${curl_rc}）：网络或代理不通，机器上什么都没换。" ;;
  esac
}

# 把要的那一版的 VERSION 取到 $work/VERSION：给了 --version（$want）取那一版的，没给取最新的。
# 只有它走 latest：发新版的那一刻 latest 会换，别的文件都按版本号取，才不会落在两个版本上。
get_version_file() {
  if [ -n "$want" ]; then
    version=$want
    get VERSION "$work/VERSION"
    return 0
  fi
  download "$base/latest/download/VERSION" "$work/VERSION"
  case $? in
    0) ;;
    1) die 3 "发布页上还没有发布版本（${dl_url} 不存在）。" ;;
    *) die 4 "连不上发布页：${dl_url}（试了 ${dl_try} 次，curl 退出码 ${curl_rc}）。网络或代理不通，机器上什么都没换。" ;;
  esac
}

# 读 $work/VERSION（每行 键=值）：version、commit、herdr 三个键，不认识的行跳过。得到 version、commit、herdr_version。
read_version_file() {
  v_version=
  commit=
  herdr_version=
  while IFS='=' read -r v_key v_value || [ -n "$v_key" ]; do
    case "$v_key" in
      version) v_version=$v_value ;;
      commit) commit=$v_value ;;
      herdr) herdr_version=$v_value ;;
    esac
  done < "$work/VERSION"
  safe_name "$v_version" && safe_name "$herdr_version" ||
    die 6 "发布页上的 VERSION 不成样子（要 version=、commit=、herdr= 三行）：${dl_url}"
  case "$commit" in
    '' | *[!0-9a-f]*) die 6 "发布页上的 VERSION 不成样子（commit= 要是提交的 sha）：${dl_url}" ;;
  esac
  if [ -n "$want" ] && [ "$v_version" != "$want" ]; then
    die 6 "发布页上 ${want} 这一版的 VERSION 写的是 ${v_version}，对不上：${dl_url}"
  fi
  version=$v_version
}

sha256_of() {
  $sha_cmd < "$1" | {
    read -r sum_value sum_rest
    printf '%s\n' "$sum_value"
  }
}

# sum_is <文件> <校验值>：文件在，而且 sha256 是这个值。
sum_is() {
  [ -f "$1" ] && [ "$(sha256_of "$1")" = "$2" ]
}

# expected_sum <文件名>：校验清单里这个文件的 sha256（每行"<sha256>  <文件名>"，shasum -a 256 的格式）。
expected_sum() {
  while read -r es_sum es_name; do
    if [ "${es_name#\*}" = "$1" ]; then
      printf '%s\n' "$es_sum"
      return 0
    fi
  done < "$work/SHA256SUMS"
  return 1
}

# 下哪个包（放进 asset）：钉的那个版本的 herdr 不在，就下这个系统的全包（系统、CPU 的叫法同 herdr 官方：macos / linux，
# aarch64 / x86_64）；在就下通用小包。不看用户自己装没装 herdr。
pick_asset() {
  if [ -f "$herdr_bin" ]; then
    asset=$SMALL_ASSET
    return 0
  fi
  pa_os=$(uname -s 2>/dev/null || echo unknown)
  pa_cpu=$(uname -m 2>/dev/null || echo unknown)
  case "$pa_os $pa_cpu" in
    "Darwin arm64" | "Darwin aarch64") asset=drover-macos-aarch64.tar.gz ;;
    "Darwin x86_64") asset=drover-macos-x86_64.tar.gz ;;
    "Linux aarch64" | "Linux arm64") asset=drover-linux-aarch64.tar.gz ;;
    "Linux x86_64" | "Linux amd64") asset=drover-linux-x86_64.tar.gz ;;
    *) die 1 "发布页上没有给这个系统打的包（${pa_os} ${pa_cpu}；有 macOS、Linux 的 arm64 / x86_64）。" ;;
  esac
}

# release_ok <目录>：是一份完整的 $version——RELEASE.json 的 version、commit 和发布页 VERSION 的一样，install.py、bin/drover
# 都在。RELEASE.json 用 python3 读：version、commit 这两个键在它的 herdr、history 里也有，按文本找会拿错。
release_ok() {
  [ -f "$1/RELEASE.json" ] && [ -f "$1/install.py" ] && [ -f "$1/bin/drover" ] || return 1
  python3 -I -c 'import json, sys
with open(sys.argv[1], encoding="utf-8") as f:
    info = json.load(f)
sys.exit(0 if (info.get("version"), info.get("commit")) == (sys.argv[2], sys.argv[3]) else 1)' \
    "$1/RELEASE.json" "$version" "$commit" 2>/dev/null
}

# 把 $asset 下到 $dl，对上校验清单才返回。上次下完没来得及解的直接用；校验值不对删掉重下一次（接着下的半截可能不是
# 发布页上现在这一份的），再不对按 5 退出。
fetch_asset() {
  want_sum=$(expected_sum "$asset") ||
    die 5 "${version} 的校验清单 SHA256SUMS 里没有 ${asset}，没法核对，机器上什么都没换。"
  for fa_round in 1 2; do
    if ! sum_is "$dl/$asset" "$want_sum"; then
      say "install.sh：下载 ${asset}（drover ${version}）……"
      get "$asset" "$dl/$asset" resume
    fi
    sum_is "$dl/$asset" "$want_sum" && return 0
    rm -f "$dl/$asset"
    [ "$fa_round" = 1 ] && say "install.sh：${asset} 的校验值和 SHA256SUMS 里的不一样，删掉重下一次。"
  done
  die 5 "${asset} 的校验值和 ${version} 的 SHA256SUMS 里的不一样（下了两次都不对），没有解它，机器上什么都没换。"
}

# 把校验过的包解到 releases/ 下的临时目录 $stage，核对里面是要的那一版；得到 top（解出来的包目录）。
unpack_asset() {
  # 以前的进程没来得及删的临时目录（名字末尾是它的进程号）：进程不在了就删。
  for up_old in "$releases"/.incoming-*; do
    [ -d "$up_old" ] || continue
    kill -0 "${up_old##*.}" 2>/dev/null || rm -rf "$up_old"
  done
  stage=$releases/.incoming-$version.$$
  rm -rf "$stage"
  mkdir "$stage" || die 1 "建不了 ${stage}。"
  # -o：解出来的文件归跑脚本的人（root 解包时 tar 默认照包里记的属主放，那是打包机器上的用户）。
  tar -xzof "$dl/$asset" -C "$stage" || die 6 "解不开 ${asset}（${dl}/${asset}），机器上什么都没换。"
  top=$stage/drover-$version
  release_ok "$top" ||
    die 6 "${asset} 里不是 ${version}（提交 ${commit}）：没有 drover-${version}/，或者里面的 RELEASE.json 和发布页的 VERSION 对不上。机器上什么都没换。"
}

# 全包里的 herdr 挪到 tools 下（先放旁边再改名）；包目录里不留 herdr，两种包解出来一个样。
place_herdr() {
  if [ "$asset" != "$SMALL_ASSET" ]; then
    [ -f "$top/herdr/herdr" ] || die 6 "${asset} 里没有 herdr/herdr，机器上什么都没换。"
    herdr_tmp=${herdr_bin%/*}/.herdr.$$
    mkdir -p "${herdr_bin%/*}" && chmod 755 "$top/herdr/herdr" && mv "$top/herdr/herdr" "$herdr_tmp" &&
      mv "$herdr_tmp" "$herdr_bin" || die 1 "放不了 herdr：${herdr_bin}"
    herdr_tmp=
  fi
  rm -rf "$top/herdr"
}

# 解好的包目录改名成 releases/<版本>。那里已经是好的（这次只是补 herdr，或者别的进程刚放好）就不换：它可能正被用着。
# 不完整的、同一个版本号重发之前的旧目录先挪进 $stage，和临时目录一起删。
place_release() {
  if ! release_ok "$target"; then
    if [ -e "$target" ] || [ -L "$target" ]; then
      mv "$target" "$stage/replaced" || die 1 "挪不开旧的 ${target}。"
    fi
    if ! mv "$top" "$target"; then
      [ -e "$stage/replaced" ] && mv "$stage/replaced" "$target"
      die 1 "放不了 ${target}。"
    fi
  fi
  rm -rf "$stage"
  stage=
}

# 让 <状态目录>/releases/$version 是这一版完整的包、钉的 herdr 在 tools 里；得到 target（包目录）。做成了就把 downloads/
# 整个删掉（这一版的、更早没下完的都在里面）。
fetch_release() {
  releases=$state/releases
  target=$releases/$version
  herdr_bin=$state/tools/herdr/$herdr_version/herdr
  if [ -f "$herdr_bin" ] && release_ok "$target"; then
    say "install.sh：drover ${version} 已经在 ${target}，不用再下。"
  else
    pick_asset
    dl=$state/downloads/$version
    mkdir -p "$dl" "$releases" || die 1 "建不了 ${dl} 或 ${releases}。"
    get SHA256SUMS "$work/SHA256SUMS"
    fetch_asset
    unpack_asset
    place_herdr
    place_release
  fi
  rm -rf "$state/downloads"
}

# ---------------------------------------------------------------- 三种跑法

print_latest() {
  start_download
  get_version_file
  cat "$work/VERSION"
}

fetch_only() {
  start_download
  need_fetch_tools
  # 不查 git：包形态的机器可以没有它。python3 这里只用来读 RELEASE.json（release_ok），不挑版本。
  python3 -c 'pass' >/dev/null 2>&1 || die 1 "缺 python3（读发布包里的 RELEASE.json 用，drover 自己也要它）。装好再重跑。"
  set_state_dir
  get_version_file
  read_version_file
  fetch_release
  printf '%s\n' "$target"
}

# 在 clone 或解开的包里：交给旁边的 install.py。
install_here() {
  check_os
  check_git_python "再重跑 ./install.sh"
  exec python3 "$here/install.py" "$@"
}

# 下发布包来装：交给新包的 install.py。
install_release() {
  check_os
  check_git_python "再把刚才的安装命令跑一遍"
  start_download
  need_fetch_tools
  set_state_dir
  get_version_file
  read_version_file
  say "install.sh：装 drover ${version}（发布包，放在 ${state}/releases/${version}）。"
  fetch_release
  cleanup  # exec 之后 trap 不会再跑
  trap - EXIT
  # curl … | sh 时标准输入是脚本本身，install.py 要问话（主工作台、要不要装依赖）就读不到人。输出在终端上、/dev/tty 打得开，
  # 就把它的标准输入接到终端；打不开（CI、agent 代装）就照原样，install.py 按非交互处理。
  if [ -t 1 ] && [ ! -t 0 ] && (: < /dev/tty) 2>/dev/null; then
    exec python3 "$target/install.py" --mode release "$@" < /dev/tty
  fi
  exec python3 "$target/install.py" --mode release "$@"
}

main() {
  opt_print=0
  opt_fetch=0
  want=
  # 挑出自己的三个参数（--print-latest、--fetch、--version），其余的按原来的顺序留在 "$@" 里给 install.py。
  args_left=$#
  while [ "$args_left" -gt 0 ]; do
    arg=$1
    shift
    args_left=$((args_left - 1))
    case "$arg" in
      --print-latest) opt_print=1 ;;
      --fetch) opt_fetch=1 ;;
      --version | --version=*)
        if [ "$arg" = --version ]; then
          [ "$args_left" -gt 0 ] || die 2 "--version 后面要跟版本号（像 v0.4.0）。"
          want=$1
          shift
          args_left=$((args_left - 1))
        else
          want=${arg#--version=}
        fi
        safe_name "$want" || die 2 "--version 后面要跟版本号（像 v0.4.0），现在是 ${want}。"
        ;;
      *) set -- "$@" "$arg" ;;
    esac
  done

  if [ "$opt_print" = 1 ] || [ "$opt_fetch" = 1 ]; then
    [ "$opt_print$opt_fetch" = 11 ] && die 2 "--print-latest 和 --fetch 只能给一个。"
    [ "$#" = 0 ] || die 2 "--print-latest / --fetch 不跑 install.py，不认别的参数：$*"
    if [ "$opt_print" = 1 ]; then
      [ -z "$want" ] || die 2 "--print-latest 查的是最新的版本，不带 --version。"
      print_latest
    else
      fetch_only
    fi
    exit 0
  fi

  # $0 是 …/install.sh、旁边有 install.py：在 clone 或包里跑。经管道跑时 $0 是 sh，不看当前目录里有没有 install.py。
  if [ -z "$want" ] && [ "${0##*/}" = install.sh ]; then
    here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd) || exit 1
    [ -f "$here/install.py" ] && install_here "$@"
  fi
  install_release "$@"
}

# 花括号里的要整段读完才执行：脚本经管道只下到一半（哪怕只差最后几个字节）时，上面只是些函数定义，这里一步都不跑。
{
  main "$@"
}
