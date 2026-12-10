/**
 * 字段审计：确认前后端账号字段**双向**对齐。
 *
 * 背景：mergeAccount 里连续三次犯了同一个错 —— 对服务端返回的字段写
 * `prev?.x ?? []`，服务端给了也被丢掉。表现为「卡片永远空白」，
 * 而且不报错、测试也不失败。
 *
 * 后来又发现第四次：WS snapshot 分支绕过 mergeAccount，自己手写
 * patchAcc 只合并 4 个字段，把 issue/health/transitions/queue 全丢了。
 *
 * 所以这个测试查两件事：
 *   正向：前端声明的每个字段都有真实来源（原来就有的检查）
 *   反向：gateway 输出的每个字段都在前端声明、且被同一套转换逻辑消费
 */
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';

const here = dirname(fileURLToPath(import.meta.url));
const root = join(here, '..');

const types = readFileSync(join(root, 'src/lib/types.ts'), 'utf8');
const store = readFileSync(join(root, 'src/lib/events.svelte.ts'), 'utf8');
const gateway = readFileSync(join(root, '../gateway/main.py'), 'utf8');
const projection = readFileSync(join(root, '../gateway/engine/projection.py'), 'utf8');

let ok = true;
const check = (cond, label, extra = '') => {
  console.log(cond ? '✓' : '✗', label, cond ? '' : extra);
  if (!cond) ok = false;
};

// ── 前端声明的字段 ──
// 注意：types.ts 里 `id:string; name:string; emu:string; state:State;` 是同一行，
// 早期用 /^\s{2}(\w+):/gm 只匹配行首，会漏掉 name/emu/state —— 这个解析缺陷
// 让「无未使用字段」等检查长期不完整。改成括号计数 + 剥掉嵌套类型再取顶层键。
function topLevelKeys(src, marker) {
  const start = src.indexOf(marker);
  const open = src.indexOf('{', start);
  let depth = 0, end = -1;
  for (let i = open; i < src.length; i++) {
    if (src[i] === '{') depth++;
    else if (src[i] === '}' && --depth === 0) { end = i; break; }
  }
  let body = src.slice(open + 1, end);
  while (/\{[^{}]*\}/.test(body)) body = body.replace(/\{[^{}]*\}/g, '');
  return [...body.matchAll(/(\w+)\??\s*:/g)].map((m) => m[1]);
}
const fields = topLevelKeys(types, 'export interface Account');

// SnapshotAcc extends Account，额外带 last_seq（同步元数据，不进 Account）
const snapExtra = topLevelKeys(store, 'interface SnapshotAcc')
  .filter((f) => f !== 'Account' && f !== 'interface');
const declared = new Set([...fields, ...snapExtra]);

check(fields.length >= 14, `解析到 ${fields.length} 个 Account 字段`);
check(['id', 'name', 'emu', 'state'].every((f) => fields.includes(f)),
      '同行字段 id/name/emu/state 都被解析到');
check(declared.has('last_seq'), 'SnapshotAcc 声明了 last_seq');

// ── gateway 实际输出的字段（从 projection.snapshot_account 的 return 里提取）──
const fnBody = projection.slice(projection.indexOf('def snapshot_account'));
const retBlock = fnBody.slice(fnBody.indexOf('return {'));
const outputFields = [...new Set(
  [...retBlock.matchAll(/^\s{8}"(\w+)":/gm)].map((m) => m[1]),
)];

// **a 展开：来自 main.discover_accounts 里的 ACCOUNTS 条目
const SPREAD = ['id', 'name', 'emu', 'state'];
for (const f of SPREAD) {
  check(new RegExp(`"${f}"\\s*:`).test(gateway), `ACCOUNTS 条目含 ${f}`);
}
const allOutput = [...new Set([...outputFields, ...SPREAD])];
check(outputFields.length >= 8, `gateway 输出 ${outputFields.length} 个投影字段`);

// ── ★ 反向断言：后端新增字段时，前端必须声明 ──
const undeclared = allOutput.filter((f) => !declared.has(f));
check(undeclared.length === 0, 'gateway 输出的字段都在前端声明',
      `未声明: ${undeclared.join(', ')}`);

// ── mergeAccount ──
const mergeStart = store.indexOf('function mergeAccount');
const mergeEnd = store.indexOf('function patchAcc', mergeStart);
const merge = store.slice(mergeStart, mergeEnd);
const mergeLines = merge.split('\n');
const lineFor = (f) => mergeLines.find((l) => new RegExp(`^\\s+${f}:`).test(l)) || '';

const missingInMerge = fields.filter((f) => !new RegExp(`^\\s+${f}:`, 'm').test(merge));
check(missingInMerge.length === 0, '所有 Account 字段都在 mergeAccount 里',
      `缺: ${missingInMerge}`);

// 服务端会返回的字段，必须读 s.xxx（不能只读 prev）—— 这是防「三次踩坑」的核心
for (const f of outputFields.filter((x) => x !== 'last_seq')) {
  const line = lineFor(f);
  check(new RegExp(`s\\.${f}\\b`).test(line), `mergeAccount 读取服务端 ${f}`, line.trim());
}

// ── ★ 不能出现第二套转换逻辑 ──
const snapStart = store.indexOf("if (msg.type === 'snapshot')");
const snapEnd = store.indexOf("} else if (msg.type === 'event')", snapStart);
const snapBlock = store.slice(snapStart, snapEnd);
check(snapStart > 0 && snapEnd > snapStart, '找到 WS snapshot 分支');
check(/accounts\s*=\s*\w+\.map\(\(s\)\s*=>\s*mergeAccount\(s\)\)/.test(snapBlock),
      'WS snapshot 走 mergeAccount（与 REST 同一套）');
check(!/patchAcc\(/.test(snapBlock), 'WS snapshot 不再手写 patchAcc 合并字段');

// ── 没有死字段：接口里的每个字段都必须在前端被用到 ──
const app = readFileSync(join(root, 'src/App.svelte'), 'utf8')
  + readFileSync(join(root, 'src/components/ConfigPanel.svelte'), 'utf8');
// P1 去掉右侧栏：queue/health/transitions 仍在 API 契约里（通知、后续任务表会用），
// 但不在账号主页展示 —— 明确列为保留字段，避免误报死代码。
const RESERVED = new Set(['queue', 'health', 'transitions']);
const unused = fields.filter((f) => {
  if (['id', 'name', 'emu', 'state'].includes(f)) return false;  // 基础字段
  if (RESERVED.has(f)) return false;
  return !new RegExp(`\\.${f}\\b`).test(app) && !new RegExp(`\\b${f}\\b`).test(app);
});
check(unused.length === 0, '无未使用字段', `未用: ${unused}`);

console.log(ok ? '\nALL PASS' : '\nFAIL');
process.exit(ok ? 0 : 1);
