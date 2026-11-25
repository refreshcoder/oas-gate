import { layoutTicks, axisTicks, stepFor } from '../src/lib/timeline.points.ts';
import { windowFor } from '../src/lib/timeline.ts';
const eq=(a,b,l)=>{const A=JSON.stringify(a),B=JSON.stringify(b);console.log(A===B?'✓':'✗',l,A===B?'':`got ${A} want ${B}`);return A===B;};
let ok=true;
const win=[360,1440]; // 18h
const mk=(s)=>({task:'T'+s,s,e:s,st:'planned'});

// 稀疏：三个任务间隔很大 -> 同一行
let r=layoutTicks([mk('07:00'),mk('12:00'),mk('20:00')],win,12);
ok&=eq(r.lanes,1,'稀疏->1 行');
ok&=eq(r.ticks.map(t=>t.lane),[0,0,0],'稀疏都在 lane0');

// 密集：三个任务 10 分钟内 -> 分行
r=layoutTicks([mk('09:00'),mk('09:04'),mk('09:08')],win,12);
ok&=eq(r.lanes,3,'密集 3 个->3 行');
ok&=eq(r.ticks.map(t=>t.lane),[0,1,2],'密集分别在不同行');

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
console.log(ok?'\nALL PASS':'\nFAIL');
process.exit(ok?0:1);
