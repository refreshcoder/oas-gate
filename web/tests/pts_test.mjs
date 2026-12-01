import { layoutTicks, axisTicks, stepFor } from '../src/lib/timeline.points.ts';
import { windowFor } from '../src/lib/timeline.ts';
const eq=(a,b,l)=>{const A=JSON.stringify(a),B=JSON.stringify(b);console.log(A===B?'✓':'✗',l,A===B?'':`got ${A} want ${B}`);return A===B;};
let ok=true;
const win=[360,1440]; // 18h
const mk=(s,task)=>({task: task||('T'+s), s, e:s, st:'planned'});

// 稀疏：三个任务间隔很大 -> 同一行、各自独立
let r=layoutTicks([mk('07:00'),mk('12:00'),mk('20:00')],win,12);
ok&=eq(r.lanes,1,'稀疏->1 行');
ok&=eq(r.ticks.map(t=>t.lane),[0,0,0],'稀疏都在 lane0');
ok&=eq(r.ticks.map(t=>t.count),[1,1,1],'稀疏不聚合');

// 密集：同一标签宽度内 -> 聚合成一个标记（旧实现会分成 3 行竖排）
r=layoutTicks([mk('09:00'),mk('09:04'),mk('09:08')],win,12);
ok&=eq(r.lanes,1,'密集->1 行（聚合成一个标记）');
ok&=eq(r.ticks.length,1,'密集->1 个标记');
ok&=eq(r.ticks[0].count,3,'标记里合并了 3 个');
ok&=eq(r.ticks[0].block.s,'09:00','标记取最早时刻');
ok&=eq(r.ticks[0].until,'09:08','标记带结束时刻');
ok&=eq(r.ticks[0].merged.length,3,'merged 保留全部条目（tooltip 用）');

// 聚合宽度上限 = minGapPct（18h 的 12% = 130 分钟）
r=layoutTicks([mk('07:00'),mk('09:00')],win,12);      // 120 分钟 -> 合并
ok&=eq(r.ticks.length,1,'120 分钟（11.1%）-> 合并');
r=layoutTicks([mk('07:00'),mk('09:50')],win,12);      // 170 分钟 -> 不合并
ok&=eq(r.ticks.length,2,'170 分钟（15.7%）-> 不合并');

// 大批量：25 分钟里 35 条（实测出现过）只能占 1 个标记，不是 24 行
const burst=[];
for(let i=0;i<35;i++){ const m=11*60+48+i; burst.push(mk(`${String(Math.floor(m/60)).padStart(2,'0')}:${String(m%60).padStart(2,'0')}`,'Orochi')); }
r=layoutTicks(burst,win,12);
ok&=eq(r.lanes,1,'35 条挤在 25 分钟内 -> 1 行');
ok&=eq(r.ticks.length,1,'35 条 -> 1 个标记');
ok&=eq(r.ticks[0].count,35,'标记计数 35');

// 靠右边缘要翻转标签
r=layoutTicks([mk('23:00')],win,12);
ok&=eq(r.ticks[0].flip,true,'右边缘翻转');
r=layoutTicks([mk('07:00')],win,12);
ok&=eq(r.ticks[0].flip,false,'左边缘不翻转');

// 排序
r=layoutTicks([mk('20:00'),mk('07:00')],win,12);
ok&=eq(r.ticks.map(t=>t.block.s),['07:00','20:00'],'按时间排序');

// 刻度
ok&=eq(stepFor([360,1440]),120,'18h->120min 刻度');
ok&=eq(stepFor([480,1200]),60,'12h->60min');
ok&=eq(stepFor(windowFor(6,800)),30,'6h->30min');
const ax=axisTicks([360,1440],120);
ok&=eq(ax.length,10,'06:00-24:00 每 2h -> 10 个刻度');
ok&=eq(ax[0].min,360,'首刻度 06:00');
ok&=eq(ax[ax.length-1].min,1440,'末刻度 24:00');

// 空
ok&=eq(layoutTicks([],win,12).lanes,1,'空输入仍返回 1 行');
ok&=eq(layoutTicks([],win,12).ticks.length,0,'空输入 0 个标记');
console.log(ok?'\nALL PASS':'\nFAIL');
process.exit(ok?0:1);
