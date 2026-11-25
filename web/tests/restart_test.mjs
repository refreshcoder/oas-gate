/** 需重启批次条状态：promote / merge / undo / summary */
import { promoteToAwaiting, mergeAwaiting, clearAwaiting, undoValues, restartSummary } from '../src/lib/restart.ts';
const eq=(a,b,l)=>{const A=JSON.stringify(a),B=JSON.stringify(b);console.log(A===B?'✓':'✗',l,A===B?'':`got ${A} want ${B}`);return A===B;};
let ok=true;

// promote：只挑需重启的
const pend=[
  {key:'a.x', to:2, requiresRestart:true},
  {key:'a.y', to:3, requiresRestart:false},
  {key:'a.z', to:4, requiresRestart:true},
];
const p=promoteToAwaiting(pend, 1000);
ok &= eq(p.length, 2, '只推进需重启的项');
ok &= eq(p.map(x=>x.key), ['a.x','a.z'], 'key 正确');
ok &= eq(p[0].at, 1000, '记录时间戳');

// merge：同 key 覆盖不重复
let aw=mergeAwaiting([], p);
ok &= eq(aw.length, 2, '首次合并');
aw=mergeAwaiting(aw, [{key:'a.x', savedValue:9, at:2000}]);
ok &= eq(aw.length, 2, '同 key 不重复');
ok &= eq(aw.find(x=>x.key==='a.x').savedValue, 9, '同 key 取新值');

// clear
ok &= eq(clearAwaiting().length, 0, '清空');

// undo：回滚到生效中的旧值
const effective={'a.x':1,'a.z':3,'other':99};
const back=undoValues([{key:'a.x',savedValue:2,at:0},{key:'a.z',savedValue:4,at:0}], effective);
ok &= eq(back, {'a.x':1,'a.z':3}, '只回滚 awaiting 里的 key');
ok &= eq(undoValues([{key:'ghost',savedValue:1,at:0}], effective), {}, '失效 key 不产生回滚');

// summary
ok &= eq(restartSummary([]), '', '空摘要');
ok &= eq(restartSummary([{key:'A.B.Shot',savedValue:1,at:0},{key:'A.C.Fps',savedValue:2,at:0}]), 'Shot、Fps', '两项摘要');
ok &= eq(restartSummary([1,2,3].map(i=>({key:`A.B.K${i}`,savedValue:i,at:0})), 2), 'K1、K2 等 3 项', '超限显示等 N 项');

console.log(ok?'\nALL PASS':'\nFAIL');
process.exit(ok?0:1);
