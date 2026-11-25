#!/usr/bin/env sh
set -eu

DEFAULT_VERSION="0.1.1"
DEFAULT_RELEASE_BASE="https://github.com/IndenScale/texsys/releases/download"
DEFAULT_PREFIX="${HOME}/.local"

VERSION="${TEXSYS_VERSION:-$DEFAULT_VERSION}"
RELEASE_BASE="${TEXSYS_RELEASE_BASE:-$DEFAULT_RELEASE_BASE}"
PREFIX="${TEXSYS_PREFIX:-$DEFAULT_PREFIX}"
FROM_LOCAL=""
UNINSTALL=0
DRY_RUN=0

usage() {
  cat <<'EOF'
TexSys CLI 安装脚本（macOS / Linux）

用法：
  sh install.sh [选项]

选项：
  --version <ver>        指定安装版本（默认：0.1.1）
  --from-local <path>    从本地 texsys-cli-<ver>-wheels.tar.gz 离线包安装
  --release-base <url>   覆盖 GitHub Releases 下载根地址
  --prefix <dir>         安装前缀目录（默认：$HOME/.local）
  --uninstall            卸载已安装的 texsys CLI 虚拟环境与命令链接
  --dry-run              仅打印将执行的步骤而不修改系统
  -h, --help             显示帮助信息
EOF
}

while [ "$#" -gt 0 ]; do
  case "$1" in
    --version)
      VERSION="${2:-}"
      shift 2
      ;;
    --from-local)
      FROM_LOCAL="${2:-}"
      shift 2
      ;;
    --release-base)
      RELEASE_BASE="${2:-}"
      shift 2
      ;;
    --prefix)
      PREFIX="${2:-}"
      shift 2
      ;;
    --uninstall)
      UNINSTALL=1
      shift
      ;;
    --dry-run)
      DRY_RUN=1
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "错误：未知参数 $1" >&2
      usage >&2
      exit 2
      ;;
  esac
done

VENV_DIR="${PREFIX}/share/texsys/venv"
BIN_DIR="${PREFIX}/bin"
BIN_LINK="${BIN_DIR}/texsys"

if [ "$UNINSTALL" -eq 1 ]; then
  if [ "$DRY_RUN" -eq 1 ]; then
    echo "[dry-run] 将删除 ${BIN_LINK} 与 ${VENV_DIR}"
    exit 0
  fi
  rm -f "${BIN_LINK}"
  rm -rf "${VENV_DIR}"
  echo "已卸载 texsys CLI（${PREFIX}）。"
  exit 0
fi

if ! command -v uv >/dev/null 2>&1; then
  echo "错误：未检测到 uv。请先安装 uv 再重试：" >&2
  echo "  curl -LsSf https://astral.sh/uv/install.sh | sh" >&2
  exit 1
fi

ARCHIVE_NAME="texsys-cli-${VERSION}-wheels.tar.gz"
ARCHIVE_URL="${RELEASE_BASE%/}/v${VERSION}/${ARCHIVE_NAME}"

if [ "$DRY_RUN" -eq 1 ]; then
  echo "[dry-run] 版本: ${VERSION}"
  if [ -n "$FROM_LOCAL" ]; then
    echo "[dry-run] 离线包: ${FROM_LOCAL}"
  else
    echo "[dry-run] 下载地址: ${ARCHIVE_URL}"
  fi
  echo "[dry-run] 目标环境: ${VENV_DIR}"
  echo "[dry-run] 命令链接: ${BIN_LINK}"
  exit 0
fi

WORK_DIR="$(mktemp -d "${TMPDIR:-/tmp}/texsys-install.XXXXXX")"
cleanup() {
  rm -rf "${WORK_DIR}"
}
trap cleanup EXIT INT TERM

if [ -n "$FROM_LOCAL" ]; then
  if [ ! -f "$FROM_LOCAL" ]; then
    echo "错误：找不到本地安装归档 $FROM_LOCAL" >&2
    exit 1
  fi
  ARCHIVE_FILE="$FROM_LOCAL"
else
  ARCHIVE_FILE="${WORK_DIR}/${ARCHIVE_NAME}"
  echo "正在下载 ${ARCHIVE_URL} ..."
  if command -v curl >/dev/null 2>&1; then
    curl -fsSL -o "${ARCHIVE_FILE}" "${ARCHIVE_URL}"
  elif command -v wget >/dev/null 2>&1; then
    wget -q -O "${ARCHIVE_FILE}" "${ARCHIVE_URL}"
  else
    echo "错误：需要 curl 或 wget 以下载发布归档。" >&2
    exit 1
  fi
fi

STAGE_DIR="${WORK_DIR}/bundle"
mkdir -p "${STAGE_DIR}"
tar -xzf "${ARCHIVE_FILE}" -C "${STAGE_DIR}"

if [ ! -d "${STAGE_DIR}/wheels" ] || [ ! -f "${STAGE_DIR}/constraints.txt" ] || [ ! -f "${STAGE_DIR}/packages.txt" ]; then
  echo "错误：安装归档缺少 wheels/、constraints.txt 或 packages.txt。" >&2
  exit 1
fi

mkdir -p "$(dirname "${VENV_DIR}")" "${BIN_DIR}"
echo "正在创建独立 Python 3.12 环境：${VENV_DIR}"
uv venv --python 3.12 --clear "${VENV_DIR}" >/dev/null

# 收集工作区包列表，在临时解包目录执行以避免本地源码目录覆盖 wheel 安装
PKG_LIST=""
while IFS= read -r line || [ -n "$line" ]; do
  case "$line" in
    ""|\#*) continue ;;
  esac
  PKG_LIST="${PKG_LIST} ${line}"
done < "${STAGE_DIR}/packages.txt"

if [ -z "$PKG_LIST" ]; then
  echo "错误：packages.txt 为空。" >&2
  exit 1
fi

echo "正在安装 texsys 与官方工程能力包 ..."
# shellcheck disable=SC2086
(
  cd "${STAGE_DIR}"
  uv pip install \
    --python "${VENV_DIR}/bin/python" \
    --find-links "${STAGE_DIR}/wheels" \
    --constraints "${STAGE_DIR}/constraints.txt" \
    --no-sources \
    --reinstall \
    ${PKG_LIST}
)

ln -sf "${VENV_DIR}/bin/texsys" "${BIN_LINK}"

INSTALLED_VER="$("${BIN_LINK}" --version)"
echo "安装完成：${INSTALLED_VER}"
echo "可执行文件：${BIN_LINK}"

case ":${PATH:-}:" in
  *":${BIN_DIR}:"*) ;;
  *)
    echo ""
    echo "提示：${BIN_DIR} 尚未加入当前 PATH，可执行以下命令启用："
    echo "  export PATH=\"${BIN_DIR}:\$PATH\""
    ;;
esac
