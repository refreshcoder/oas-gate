import { groupByTask, sortGroups } from '../src/lib/loggroup.ts';
const eq=(a,b,l)=>{const A=JSON.stringify(a),B=JSON.stringify(b);console.log(A===B?'✓':'✗',l,A===B?'':`got ${A} want ${B}`);return A===B;};
let ok=true;

const L=(t,lv,text,task,rep)=>({t,lv,text,task,rep});

// 基本聚合
{
  const g = groupByTask([L('10:00','info','a','Orochi'), L('10:01','info','b','Orochi'), L('10:02','info','c','Restart')]);
  ok &= eq(g.length, 2, '两个任务两组');
  ok &= eq(g[0].task, 'Orochi', '保持首次出现顺序');
  ok &= eq(g[0].count, 2, 'Orochi 两条');
  ok &= eq(g[0].first, '10:00', 'first 时间');
  ok &= eq(g[0].last, '10:01', 'last 时间');
}

// 无任务名归到「系统」
{
  const g = groupByTask([L('10:00','info','a',''), L('10:01','info','b',undefined)]);
  ok &= eq(g.length, 1, '空任务名合并');
  ok &= eq(g[0].task, '系统', '归到系统组');
}

// 错误/警告计数
{
  const g = groupByTask([L('10:00','error','e','X'), L('10:01','warn','w','X'), L('10:02','info','i','X')]);
  ok &= eq(g[0].errors, 1, 'error 计数');
  ok &= eq(g[0].warns, 1, 'warn 计数');
}

// critical 也算错误
{
  const g = groupByTask([L('10:00','critical','c','X')]);
  ok &= eq(g[0].errors, 1, 'critical 计入 errors');
}

// rep 折叠计入总数
{
  const g = groupByTask([L('10:00','info','x','X',5)]);
  ok &= eq(g[0].count, 5, 'rep=5 计 5 条');
}

// 排序：错误多的在前
{
  const g = sortGroups(groupByTask([
    L('10:00','info','a','A'),
    L('10:01','error','b','B'),
    L('10:02','error','c','B'),
  ]));
  ok &= eq(g[0].task, 'B', '有错误的组排前');
}

// 同错误数按条数降序
{
  const g = sortGroups(groupByTask([
    L('10:00','info','a','A'),
    L('10:01','info','b','A'),
    L('10:02','info','c','B'),
  ]));
  ok &= eq(g[0].task, 'A', '条数多的在前');
}

// 空输入
ok &= eq(groupByTask([]).length, 0, '空输入返回空');

console.log(ok?'ALL PASS':'FAIL');
process.exit(ok?0:1);
