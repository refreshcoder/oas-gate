/**
 * 字段审计：确认 Account 接口里每个字段都有真实数据来源。
 *
 * 背景：mergeAccount 里连续三次犯了同一个错 —— 对服务端返回的字段写
 * `prev?.x ?? []`，服务端给了也被丢掉。表现为「卡片永远空白」，
 * 而且不报错、测试也不失败。这个测试把"字段有来源"变成可断言的事。
 */
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';

const here = dirname(fileURLToPath(import.meta.url));
const root = join(here, '..');

const types = readFileSync(join(root, 'src/lib/types.ts'), 'utf8');
const store = readFileSync(join(root, 'src/lib/events.svelte.ts'), 'utf8');
const gateway = readFileSync(join(root, '../gateway/main.py'), 'utf8');

// 从 Account 接口里取字段名
const ifaceStart = types.indexOf('export interface Account');
const ifaceEnd = types.indexOf('}', types.indexOf('history_hint', ifaceStart));
const iface = types.slice(ifaceStart, ifaceEnd);
const fields = [...iface.matchAll(/^\s{2}(\w+)(\??):/gm)].map((m) => m[1]);

let ok = true;
const check = (cond, label, extra = '') => {
  console.log(cond ? '✓' : '✗', label, cond ? '' : extra);
  if (!cond) ok = false;
};

check(fields.length > 8, `解析到 ${fields.length} 个字段`);

// 1. 每个字段 must 在 mergeAccount 里出现（否则就是漏了）
const mergeStart = store.indexOf('function mergeAccount');
const mergeEnd = store.indexOf('function patchAcc', mergeStart);
const merge = store.slice(mergeStart, mergeEnd);

const missingInMerge = fields.filter((f) => !new RegExp(`^\\s+${f}:`, 'm').test(merge));
check(missingInMerge.length === 0, '所有字段都在 mergeAccount 里', `缺: ${missingInMerge}`);

// 2. 服务端会返回的字段，mergeAccount 必须读 s.xxx（不能只读 prev）
const gatewayFields = ['id', 'name', 'emu', 'state', 'current', 'queue',
                       'schedule', 'stats', 'issue', 'health', 'transitions'];
for (const f of gatewayFields) {
  const line = merge.split('\n').find((l) => new RegExp(`^\\s+${f}:`).test(l)) || '';
  const usesServer = new RegExp(`s\\.${f}\\b`).test(line);
  check(usesServer, `mergeAccount 读取服务端 ${f}`, line.trim());
}

// 3. 服务端的 _snapshot_account 必须真的包含这些字段
for (const f of gatewayFields) {
  check(
    new RegExp(`"${f}":`).test(gateway),
    `gateway 输出 ${f}`,
  );
}

// 4. 没有死字段：接口里的每个字段都必须在前端被用到
const app = readFileSync(join(root, 'src/App.svelte'), 'utf8')
  + readFileSync(join(root, 'src/components/ConfigPanel.svelte'), 'utf8');
const unused = fields.filter((f) => {
  if (['id', 'name', 'emu', 'state'].includes(f)) return false;  // 基础字段
  return !new RegExp(`\\.${f}\\b`).test(app) && !new RegExp(`\\b${f}\\b`).test(app);
});
check(unused.length === 0, '无未使用字段', `未用: ${unused}`);

console.log(ok ? '\nALL PASS' : '\nFAIL');
process.exit(ok ? 0 : 1);
