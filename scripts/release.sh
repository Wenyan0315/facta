#!/usr/bin/env bash
# Facta 发布流程（ADR 118 §6：Release notes 即变更历史真值源，不建 CHANGELOG.md）。
#
# 用法：
#   scripts/release.sh 2.1.0 --dry-run   # 全流程排练：校验/测试/构建/打印命令，不落 tag
#   scripts/release.sh 2.1.0             # 真发版：最后一步要人工输入 yes 确认
#
# 依次做：版本一致性（包版本 / __version__ / 发布说明 / tag 前缀）→ 测试与 lint →
# 构建 wheel 与 vsix → 生成 release notes 副本 → 打印并（真发版时）执行 git tag / gh release。
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

usage() {
  sed -n '2,10p' "$0" | sed 's/^# \{0,1\}//'
}

VERSION="${1:-}"
DRY_RUN=0
if [[ "${2:-}" == "--dry-run" ]]; then
  DRY_RUN=1
elif [[ $# -gt 1 ]]; then
  echo "未知参数：$2" >&2
  usage
  exit 2
fi
if [[ -z "$VERSION" || ! "$VERSION" =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]; then
  usage
  exit 2
fi
TAG="v$VERSION"
NOTES="docs/release-notes-$VERSION.md"

if [[ -n "$(git status --porcelain)" ]]; then
  if [[ $DRY_RUN -eq 0 ]]; then
    echo "工作区不干净：真发版请先提交或暂存改动，再重跑。" >&2
    exit 1
  fi
  echo "提示：工作区有未提交改动（dry-run 允许，真发版会拒绝）。"
fi
BRANCH="$(git rev-parse --abbrev-ref HEAD)"
if [[ "$BRANCH" != "main" ]]; then
  echo "提示：当前分支是 ${BRANCH}（正式发布通常从 main 出）。"
fi

echo "== 1/5 版本一致性 =="
python scripts/release_check.py "$VERSION"

echo "== 2/5 测试与静态检查 =="
python -m pytest -q
python -m ruff check src/ evals/ tests/
python -m mypy

echo "== 3/5 构建 wheel 与 vsix =="
rm -rf dist
python -m build --wheel --outdir dist
(
  cd vscode
  npm ci
  npm run compile
  npx --yes @vscode/vsce package --out "../dist/facta-$VERSION.vsix"
)

echo "== 4/5 生成 release notes 副本 =="
mkdir -p dist
cp "$NOTES" "dist/release-notes-$VERSION.md"
if grep -qE '草案|未发布' "$NOTES"; then
  echo "注意：$NOTES 仍标注「草案/未发布」。" >&2
  if [[ $DRY_RUN -eq 0 ]]; then
    echo "真发版拒绝：请先把发布说明状态改成正式版再重跑。" >&2
    exit 1
  fi
fi

WHEEL="dist/facta-$VERSION-py3-none-any.whl"
VSIX="dist/facta-$VERSION.vsix"
for f in "$WHEEL" "$VSIX"; do
  if [[ ! -f "$f" ]]; then
    echo "缺构建产物：$f（构建阶段失败或产物名不符）" >&2
    exit 1
  fi
done
echo "== 5/5 发版命令 =="
cat <<EOF
git tag -a $TAG -m "Facta $VERSION"
git push origin $TAG
gh release create $TAG $WHEEL $VSIX --title "Facta $VERSION" --notes-file dist/release-notes-$VERSION.md
EOF

if [[ $DRY_RUN -eq 1 ]]; then
  echo "dry-run：以上命令未执行；未创建 tag，也未创建 GitHub Release。"
  exit 0
fi

read -r -p "确认发布 ${TAG}（输入 yes 继续）：" REPLY
if [[ "$REPLY" != "yes" ]]; then
  echo "已取消：未创建 tag / Release。"
  exit 1
fi
git tag -a "$TAG" -m "Facta $VERSION"
git push origin "$TAG"
gh release create "$TAG" "$WHEEL" "$VSIX" \
  --title "Facta $VERSION" --notes-file "dist/release-notes-$VERSION.md"
echo "已发布 ${TAG}。"
