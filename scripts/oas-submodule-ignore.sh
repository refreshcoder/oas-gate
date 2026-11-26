#!/usr/bin/env bash
# 让 OAS submodule 忽略「运行时必然被修改」的文件，避免 submodule 常年变脏。
#
# ## 问题
#
# `vendor/oas` 是 git submodule（锁定 commit）。OAS 运行时会改这些文件：
#
#   config/template.json   ← 运行时把 config_name 从 "oas" 改成账号名，
#                            并补全 270+ 行默认值（`config_model.save()`）
#   config/*.lock          ← 文件锁（已被 OAS 的 .gitignore 覆盖）
#   log/                   ← 已被 .gitignore 覆盖
#   __pycache__/           ← 已被 .gitignore 覆盖
#
# 其中 `config/template.json` 是 OAS **唯一被 git 跟踪且会被运行时改写**的文件
# （`.gitignore` 里有 `!config/template*.json` 的例外规则）。
# 结果：每次跑完 `git status` 都显示 `m vendor/oas`，看不出是不是真改了代码。
#
# ## 做法
#
# 用 `git update-index --skip-worktree` 把该文件标记为「本地改动不显示」。
# **不改上游 .gitignore，不改 OAS 源码**，只动本仓库 submodule 的索引标志。
#
# ## 两个必须知道的副作用
#
# 1. `skip-worktree` 文件**无法被 `git checkout` 恢复**——
#    想还原必须先 `--no-skip-worktree`。本脚本的 `restore` 子命令处理了这点。
# 2. `git submodule update` 仍然可能重置它；重跑一次本脚本即可。
#
# 用法：
#   ./scripts/oas-submodule-ignore.sh apply      # 标记（默认）
#   ./scripts/oas-submodule-ignore.sh status     # 查看哪些被标记
#   ./scripts/oas-submodule-ignore.sh restore    # 还原为干净的上游内容
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OAS="$ROOT/vendor/oas"

if [ ! -d "$OAS/.git" ] && [ ! -f "$OAS/.git" ]; then
  echo "✗ vendor/oas 不是 git 仓库，先执行 git submodule update --init" >&2
  exit 1
fi

# 运行时会被改写、但被 git 跟踪的文件。
# 只列**真实会被改**的；不要滥用，否则真正的代码改动也会被藏起来。
TRACKED_RUNTIME_FILES=(
  "config/template.json"
)

cmd="${1:-apply}"

case "$cmd" in
  apply)
    echo "==> 标记为 skip-worktree（本地运行时改动不再显示）"
    for f in "${TRACKED_RUNTIME_FILES[@]}"; do
      if git -C "$OAS" ls-files --error-unmatch "$f" >/dev/null 2>&1; then
        git -C "$OAS" update-index --skip-worktree "$f"
        echo "    ✓ $f"
      else
        echo "    - $f（未跟踪，跳过）"
      fi
    done
    echo
    echo "确认：git -C vendor/oas status --short 应只显示真实代码改动"
    ;;

  status)
    echo "==> skip-worktree 标记状态"
    git -C "$OAS" ls-files -v | awk '$1 == "S" {print "    skip: " $2}'
    echo
    echo "==> 当前 submodule 变更"
    git -C "$OAS" status --short | sed 's/^/    /' || true
    ;;

  restore)
    echo "==> 还原运行时改动的文件（必须先去标记）"
    for f in "${TRACKED_RUNTIME_FILES[@]}"; do
      git -C "$OAS" update-index --no-skip-worktree "$f" 2>/dev/null || true
      if git -C "$OAS" checkout -- "$f" 2>/dev/null; then
        echo "    ✓ 已还原 $f"
      else
        echo "    - $f 跳过"
      fi
    done
    echo
    echo "提示：还原后如需继续忽略运行时改动，再跑一次 apply"
    ;;

  *)
    sed -n '2,32p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
    ;;
esac
