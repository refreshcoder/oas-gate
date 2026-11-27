#!/usr/bin/env bash
# 测试 oas-submodule-ignore.sh 的行为
set -uo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
fail=0
ok(){ echo "✓ $1"; }
bad(){ echo "✗ $1"; fail=1; }

# 1. apply 后标志存在
./scripts/oas-submodule-ignore.sh apply > /dev/null
flag=$(git -C vendor/oas ls-files -v config/template.json | cut -c1)
[ "$flag" = "S" ] && ok "apply 后为 skip-worktree" || bad "apply 后标志=$flag"

# 2. 修改文件后 submodule 仍干净
orig=$(cat vendor/oas/config/template.json)
echo '{"x":1}' > vendor/oas/config/template.json
[ -z "$(git -C vendor/oas status --short config/template.json)" ] \
  && ok "运行时改动被忽略" || bad "改动仍可见"

# 3. restore 能还原内容
./scripts/oas-submodule-ignore.sh restore > /dev/null
[ "$(cat vendor/oas/config/template.json)" != '{"x":1}' ] \
  && ok "restore 还原了内容" || bad "restore 未生效"

# 4. restore 后标志被清除
flag=$(git -C vendor/oas ls-files -v config/template.json | cut -c1)
[ "$flag" != "S" ] && ok "restore 后标志已清除" || bad "标志仍在"

# 5. 恢复原始内容
git -C vendor/oas checkout -- config/template.json 2>/dev/null
./scripts/oas-submodule-ignore.sh apply > /dev/null
ok "已重新 apply"

exit $fail
