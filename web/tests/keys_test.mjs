import { fuzzyScore, splitHighlight, isTypingTarget } from '../src/lib/keys.ts';
import { upsertNotification, markAllRead, unreadCount, dismiss, whenText, presetFor } from '../src/lib/notifications.ts';
const eq=(a,b,l)=>{const A=JSON.stringify(a),B=JSON.stringify(b);console.log(A===B?'✓':'✗',l,A===B?'':`got ${A} want ${B}`);return A===B;};
let ok=true;

// 模糊匹配
ok&=eq(fuzzyScore('启动', '启动 大天狗') > 0, true, '中文子串命中');
ok&=eq(fuzzyScore('启动', '大天狗') < 0, true, '不命中返回 -1');
ok&=eq(fuzzyScore('', '任意') , 0, '空查询为 0');
ok&=eq(fuzzyScore('kk', 'Orochi KekkaiUtilize') > 0, true, '子序列命中（不连续）');
ok&=eq(fuzzyScore('启动', '启动 A') > fuzzyScore('启动', '查看 启动 的长文本'), true, '短文本得分更高');

// 高亮
ok&=eq(splitHighlight('启动 大天狗','大天狗').map(p=>[p.text,p.hit]), [['启动 ',false],['大天狗',true]], '高亮命中段');
ok&=eq(splitHighlight('abc','x'), [{text:'abc',hit:false}], '无命中返回原文');

// 通知聚合
const now = Date.now();
let list = [];
list = upsertNotification(list, {acc:'xiaoB', accName:'小号B', code:'EMULATOR_UNREACHABLE', hint:'3 次失败', ts: now}, now);
ok&=eq(list.length, 1, '首次插入');
ok&=eq(list[0].count, 1, 'count=1');
ok&=eq(list[0].read, false, '未读');
list = upsertNotification(list, {acc:'xiaoB', accName:'小号B', code:'EMULATOR_UNREACHABLE', hint:'4 次失败', ts: now+1000}, now+1000);
ok&=eq(list.length, 1, '同账号同 code 聚合不新增');
ok&=eq(list[0].count, 2, 'count=2');
ok&=eq(list[0].body, '4 次失败', 'body 更新为最新');
list = upsertNotification(list, {acc:'xiaoA', accName:'小号A', code:'EMULATOR_UNREACHABLE', ts: now+2000}, now+2000);
ok&=eq(list.length, 2, '不同账号不聚合');
list = upsertNotification(list, {acc:'xiaoB', accName:'小号B', code:'NETWORK', ts: now+3000}, now+3000);
ok&=eq(list.length, 3, '不同 code 不聚合');
ok&=eq(unreadCount(list), 3, '未读 3');
list = markAllRead(list);
ok&=eq(unreadCount(list), 0, '全部已读');
list = dismiss(list, list[0].id);
ok&=eq(list.length, 2, '归档移除');

// 24h 过期后重新计
let l2 = upsertNotification([], {acc:'a',accName:'A',code:'NETWORK',ts: now}, now);
l2 = upsertNotification(l2, {acc:'a',accName:'A',code:'NETWORK',ts: now + 25*3600*1000}, now + 25*3600*1000);
ok&=eq(l2.length, 2, '超过 24h 重新计数');

// 预设
ok&=eq(presetFor('EMULATOR_UNREACHABLE').title, '模拟器未响应', '预设标题');
ok&=eq(presetFor('EMULATOR_UNREACHABLE').actions.length <= 3, true, '最多 3 个动作');
ok&=eq(presetFor('EMULATOR_UNREACHABLE').actions[0].primary, true, '第一个是推荐动作');
ok&=eq(presetFor('WHATEVER').actions.length, 1, '未知 code 有兜底动作');

// 时间文案
ok&=eq(whenText(now, now), '刚刚', '刚刚');
ok&=eq(whenText(now - 5*60000, now), '5 分钟前', '5 分钟前');

console.log(ok?'\nALL PASS':'\nFAIL');
process.exit(ok?0:1);
