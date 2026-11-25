/** FormSchema 纯逻辑：depends_on / 校验 / diff / 预设 / 搜索 */
import { isEnabled, validateItem, diffPending, applyPreset, presetNames, matchItems, flatten } from '../src/lib/form.ts';
const eq=(a,b,l)=>{const A=JSON.stringify(a),B=JSON.stringify(b);console.log(A===B?'✓':'✗',l,A===B?'':`got ${A} want ${B}`);return A===B;};
let ok=true;

const it=(o)=>({key:'g.k',label:'K',type:'text',value:'',...o});

// depends_on
ok&=eq(isEnabled(it({}), {}), true, '无依赖默认启用');
ok&=eq(isEnabled(it({depends_on:{'a.b':true}}), {'a.b':true}), true, '依赖满足');
ok&=eq(isEnabled(it({depends_on:{'a.b':true}}), {'a.b':false}), false, '依赖不满足置灰');
ok&=eq(isEnabled(it({depends_on:{'a.b':1,'a.c':'x'}}), {'a.b':1,'a.c':'x'}), true, '多条件全满足');
ok&=eq(isEnabled(it({depends_on:{'a.b':1,'a.c':'x'}}), {'a.b':1,'a.c':'y'}), false, '多条件缺一');

// 数字校验
const num=it({type:'number',validate:{min:0,max:6,message:'0–6'}});
ok&=eq(validateItem(num, 3), null, '范围内通过');
ok&=eq(validateItem(num, 7), '0–6', '超上限报自定义文案');
ok&=eq(validateItem(num, -1), '0–6', '低于下限');
ok&=eq(validateItem(num, ''), '不能为空', '空值');
ok&=eq(validateItem(it({type:'number'}), 'abc'), '请输入数字', '非数字');

// time 校验
const tm=it({type:'time'});
ok&=eq(validateItem(tm, '2026-11-25 13:00:00'), null, '完整时间通过');
ok&=eq(validateItem(tm, '13:00'), null, 'HH:MM 通过');
ok&=eq(validateItem(tm, 'garbage') !== null, true, '非法时间报错');

// select 校验：原值放行（上游数据 value 不在 option 里的情况）
const sel=it({type:'select',value:'campaign_main',options:[{value:'campaign_main',label:'x'}]});
ok&=eq(validateItem(sel,'campaign_main'), null, '原值通过');
const sel2=it({type:'select',value:'a',options:[{value:'a',label:'A'}]});
ok&=eq(validateItem(sel2,'b'), '不在可选范围内', '非原值非法项报错');
ok&=eq(validateItem(sel2,'a'), null, '合法项通过');

// diff
const items={'a.x':it({requires_restart:false}), 'a.y':it({requires_restart:true})};
const base={'a.x':1,'a.y':2};
ok&=eq(diffPending(items, base, {'a.x':1,'a.y':2}), [], '无改动');
const d=diffPending(items, base, {'a.x':9,'a.y':2});
ok&=eq(d.length, 1, '只记录改动的项');
ok&=eq(d[0].key, 'a.x', '改动 key 正确');
ok&=eq(d[0].requiresRestart, false, '不需重启');
const d2=diffPending(items, base, {'a.x':1,'a.y':8});
ok&=eq(d2[0].requiresRestart, true, '需重启标记正确');

// 预设
const pit={'a.x':it({presets:{省电:2,极限:3}}), 'a.y':it({presets:{省电:1}}), 'a.z':it({})};
ok&=eq(applyPreset(pit,'省电'), {'a.x':2,'a.y':1}, '套用省电');
ok&=eq(applyPreset(pit,'不存在'), {}, '未知预设返回空');
ok&=eq(presetNames(pit).sort(), ['极限','省电'], '预设名并集');

// 搜索
const groups=[
  {id:'g1',name:'G1',order:1,items:[it({key:'g1.PtLimit',label:'PtLimit'}), it({key:'g1.Other',label:'Other'})]},
  {id:'g2',name:'G2',order:2,items:[it({key:'g2.Coin',label:'Coin'})]},
];
const m=matchItems(groups,'limit');
ok&=eq(m.length, 1, '只命中一组');
ok&=eq(m[0].keys, ['g1.PtLimit'], '命中正确 key');
ok&=eq(matchItems(groups,''), [], '空查询不展开');
ok&=eq(matchItems(groups,'zzz'), [], '无命中');

// flatten
ok&=eq(Object.keys(flatten(groups)).length, 3, 'flatten 展平');

console.log(ok?'\nALL PASS':'\nFAIL');
process.exit(ok?0:1);
