import { windowFor, classify, pct, toMin, DAY } from '../src/lib/timeline.ts';
const eq=(a,b,l)=>{ const A=JSON.stringify(a),B=JSON.stringify(b); console.log(A===B?'✓':'✗', l, A===B?'':`got ${A} want ${B}`); return A===B; };
let ok=true;
// 窗口
ok &= eq(windowFor(18, 800), [360,1440], '18h 固定 06:00–24:00');
ok &= eq(windowFor(6, 800), [620,980], '6h 以 now 居中');
ok &= eq(windowFor(6, 10), [0,360], '6h now 靠左贴边');
ok &= eq(windowFor(12, 1430), [720,1440], '12h now 靠右贴边');
// 分组
const blocks=[
 {task:'凌晨签到', s:'04:30', e:'04:40', st:'ok'},
 {task:'寮突破', s:'20:00', e:'21:00', st:'planned'},
 {task:'排队中', s:'13:00', e:'14:20', st:'queued'},
 {task:'明日御魂', s:'08:00', e:'10:00', st:'planned', day:'明日'},
];
const g=classify(blocks,[360,1440]);
ok &= eq(g.pastEarly.map(b=>b.task), ['凌晨签到'], '窗口前→pastEarly');
ok &= eq(g.inWindow.map(b=>b.task), ['寮突破'], '窗口内→inWindow');
ok &= eq(g.undetermined.map(b=>b.task), ['排队中'], '排队→undetermined');
ok &= eq(g.future.map(f=>f.day), ['明日'], '明日→future 分组');
// 6h 窗口下 寮突破(20:00) 应落到 future 的「今日」
const g2=classify(blocks,[600,960]);
ok &= eq(g2.inWindow.map(b=>b.task), [], '6h 窗口内无 20:00');
ok &= eq(g2.future.find(f=>f.day==='今日').blocks.map(b=>b.task), ['寮突破'], '20:00 落到今日 future');
// pct 夹取
ok &= eq(pct(0,[360,1440]), 0, 'pct 下夹取');
ok &= eq(pct(2000,[360,1440]), 100, 'pct 上夹取');
ok &= eq(toMin('06:30'), 390, 'toMin');
console.log(ok?'\nALL PASS':'\nFAIL');
process.exit(ok?0:1);
