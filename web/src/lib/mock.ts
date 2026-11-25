import type { Account, LogLine } from './types';

const NOW0 = 13*3600 + 24*60;
const L = (t:string,lv:string,task:string,text:string,rep=1):LogLine => ({t,lv,task,text,rep});

export const ACCOUNTS: Account[] = [
  {
    id:'datengu', name:'大天狗', emu:'MuMu 12 · 1280×720', state:'RUNNING',
    current:{task:'御魂·八岐大蛇', step:'第 37 轮 · 战斗中', progress:.62, startedAt:NOW0-8044},
    queue:[{task:'日常·悬赏封印', eta:'12 分钟'},{task:'日常·小猫咪',eta:'18 分钟'},{task:'寮突破',eta:'20:00'}],
    next:{task:'寮突破', at:'20:00'},
    health:[['游戏连接','正常','ok'],['模拟器响应','38 ms','ok'],['识别成功率','97.4%','ok'],['上次失败','昨天 21:12 · 体力耗尽','warn']],
    transitions:[
      {t:'12:58:40', from:'PREPARING', to:'RUNNING', by:'引擎', why:'模拟器就绪'},
      {t:'12:58:03', from:'IDLE', to:'PREPARING', by:'调度器', why:'到达计划时间 13:00'},
      {t:'11:44:37', from:'RUNNING', to:'RUNNING', by:'引擎', why:'OCR 重试成功（1/3）'},
      {t:'08:05:00', from:'WAITING', to:'RUNNING', by:'调度器', why:'签到'},
      {t:'昨天 22:10', from:'RUNNING', to:'IDLE', by:'你', why:'手动停止'}
    ],
    logs:[
      L('13:24:02','info','御魂·八岐大蛇','Round 37 / 50  战斗结算完成'),
      L('13:23:58','debug','御魂·八岐大蛇','识别到结算界面 2.1s',12),
      L('13:21:40','info','御魂·八岐大蛇','体力 -6，剩余 412'),
      L('13:18:11','warn','御魂·八岐大蛇','队伍 3 号位掉线，自动重连'),
      L('13:18:12','info','御魂·八岐大蛇','重连成功'),
      L('13:12:55','info','御魂·八岐大蛇','开始 Round 31，共 50'),
      L('13:02:10','info','御魂·八岐大蛇','Buff 检测：御魂加成 剩余 00:51:12'),
      L('12:58:03','info','—','run.started  来源：调度（每日 13:00）'),
      L('12:57:58','info','—','电量检查 82%，屏幕常亮已设置'),
      L('12:02:41','info','日常·悬赏封印','悬赏 5/5 完成，等待领取'),
      L('12:01:04','info','日常·悬赏封印','刷新悬赏 1 次'),
      L('11:44:37','error','日常·悬赏封印','OCR 置信度 0.41 低于阈值，重试 1/3'),
      L('11:44:44','info','日常·悬赏封印','重试成功'),
      L('11:10:22','info','日常·小猫咪','喂食 3 次，好感度 +6'),
      L('10:32:07','info','日常·小杂签到','签到完成，领取 300 勾玉'),
      L('10:30:00','info','—','run.started  来源：用户点击')
    ],
    schedule:[
      {task:'凌晨签到', s:'04:30', e:'04:40', st:'ok', day:'今天'},
      {task:'日常·小杂签到', s:'08:05', e:'08:20', st:'ok'},
      {task:'日常·悬赏封印', s:'08:20', e:'09:05', st:'ok'},
      {task:'日常·小猫咪',   s:'09:05', e:'09:35', st:'ok'},
      {task:'御魂·八岐大蛇', s:'13:00', e:'15:10', st:'running'},
      {task:'寮突破',        s:'20:00', e:'21:00', st:'planned'},
      {task:'每日签到',      s:'21:00', e:'21:10', st:'planned'},
      {task:'寮突破（明日）', s:'20:00', e:'21:00', st:'planned', day:'明日'},
      {task:'御魂·八岐大蛇', s:'08:00', e:'10:00', st:'planned', day:'明日'},
      {task:'排队·日常一键', s:'13:00', e:'14:20', st:'queued'}
    ],
    stats:{done:9, ok:8, fail:1, avg:'14m'},
    history:[
      {d:'今天', task:'御魂·八岐大蛇', r:'ok',   dur:'2h10m'},
      {d:'今天', task:'日常·悬赏封印', r:'ok',   dur:'45m'},
      {d:'今天', task:'日常·小杂签到', r:'ok',   dur:'15m'},
      {d:'昨天', task:'寮突破',       r:'ok',   dur:'1h02m'},
      {d:'昨天', task:'御魂·八岐大蛇', r:'bad',  dur:'12m', why:'体力耗尽'},
      {d:'昨天', task:'斗技',         r:'skip', dur:'—',   why:'非周一'}
    ]
  },
  {
    id:'xiaoA', name:'小号A', emu:'MuMu 12 · 1280×720', state:'QUEUED', queuePos:1, queueEta:'前方 1 个 · 预计 6 分钟',
    current:{task:'排队等待执行权', step:'大天狗 正在使用模拟器，排队模式已开启', progress:0, startedAt:NOW0-240},
    queue:[{task:'日常一键', eta:'约 1 小时 20 分'}],
    next:{task:'日常一键', at:'13:30'},
    health:[['游戏连接','正常','ok'],['模拟器响应','42 ms','ok'],['识别成功率','96.1%','ok'],['上次失败','3 天前 · 卡在结算界面','warn']],
    transitions:[
      {t:'13:20:04', from:'PREPARING', to:'QUEUED', by:'引擎', why:'执行权被 大天狗 持有'},
      {t:'13:19:58', from:'IDLE', to:'PREPARING', by:'调度器', why:'到达计划时间 13:30'}
    ],
    logs:[
      L('13:20:04','info','—','获取执行权失败，进入等待队列（位置 1）'),
      L('13:20:03','info','—','排队模式已开启，空闲释放阈值 10 分钟'),
      L('13:20:00','info','—','run.queued')
    ],
    schedule:[
      {task:'日常一键（排队）', s:'13:00', e:'14:20', st:'queued'},
      {task:'寮三十',          s:'19:00', e:'19:40', st:'planned'}
    ],
    stats:{done:2, ok:2, fail:0, avg:'11m'},
    history:[{d:'今天',task:'签到',r:'ok',dur:'4m'},{d:'昨天',task:'日常一键',r:'ok',dur:'1h18m'}]
  },
  {
    id:'xiaoB', name:'小号B', emu:'LDPlayer 9 · 1280×720', state:'NEEDS_HUMAN',
    issue:{code:'EMULATOR_UNREACHABLE', title:'模拟器未响应', desc:'连续 3 次重连失败（最后响应 13:12:40），任务已在第 4 步中断。'},
    current:{task:'日常·金币妖怪', step:'已中断于第 4 步 · 等待处理', progress:.35, startedAt:NOW0-1500},
    queue:[],
    next:{task:'—', at:'停用中'},
    health:[['游戏连接','已断开','warn'],['模拟器响应','无响应','warn'],['识别成功率','—','warn'],['上次失败','今天 13:18 · 模拟器未响应','warn']],
    transitions:[
      {t:'13:18:55', from:'RUNNING', to:'NEEDS_HUMAN', by:'引擎', why:'EmulatorNotRunning（重连 3/3 失败）'},
      {t:'13:18:50', from:'RUNNING', to:'RUNNING', by:'引擎', why:'第 4 步 进入副本'},
      {t:'12:30:00', from:'WAITING', to:'RUNNING', by:'调度器', why:'到达计划时间 12:30'}
    ],
    logs:[
      L('13:19:41','error','—','emu: connect failed (10061)  重试 3/3'),
      L('13:19:20','warn','—','emu: connect failed (10061)  重试 2/3'),
      L('13:19:01','warn','—','emu: connect failed (10061)  重试 1/3'),
      L('13:18:55','error','日常·金币妖怪','RequestHumanTakeover: EmulatorNotRunning'),
      L('13:18:50','info','日常·金币妖怪','第 4 步 进入副本')
    ],
    schedule:[
      {task:'日常·金币妖怪', s:'12:30', e:'13:18', st:'fail'},
      {task:'寮突破', s:'20:00', e:'21:00', st:'planned'}
    ],
    stats:{done:1, ok:1, fail:1, avg:'9m'},
    history:[{d:'今天',task:'日常·金币妖怪',r:'bad',dur:'48m',why:'模拟器未响应'},{d:'昨天',task:'日常·金币妖怪',r:'ok',dur:'22m'}]
  }
];

export const CONFIG_GROUPS = [
  {name:'常用', open:true, items:[
    {k:'dungeon',  label:'目标副本', type:'select', value:'八岐大蛇', options:['八岐大蛇','业原火','日轮之城','永生之海','六道之门']},
    {k:'rounds',   label:'刷本次数', type:'number', value:50, unit:'次', help:'单次运行的轮数上限'},
    {k:'stopLow',  label:'体力不足时停止', type:'switch', value:true, help:'低于 30 体力停止该任务，改为下一个'},
    {k:'team',     label:'出战阵容', type:'text', value:'双拉·须佐', help:'阵容预设名（在游戏内保存）'}
  ]},
  {name:'调度', open:true, items:[
    {k:'rule',     label:'调度规则', type:'select', value:'Filter（按开发者规则）', options:['Filter（按开发者规则）','FIFO（先到先跑）','Priority（按优先级）'], help:'多个任务同时到点时谁先跑'},
    {k:'queueMode',label:'排队模式', type:'switch', value:false, help:'多实例排队依次执行，避免同时压服务器'},
    {k:'idle',     label:'空闲释放阈值', type:'number', value:10, unit:'分钟', dependsOn:'queueMode', help:'闲置多久后把执行权让给下一个实例'},
    {k:'empty',    label:'任务队列空时', type:'select', value:'回庭院', options:['回庭院','关闭游戏']}
  ]},
  {name:'模拟器', open:false, items:[
    {k:'shot', label:'截图方式', type:'select', value:'auto', options:['auto','ADB','ADB_nc','uiautomator2','scrcpy']},
    {k:'ctrl', label:'控制方式', type:'select', value:'minitouch', options:['minitouch','MaaTouch','uiautomator2','ADB']},
    {k:'lead', label:'启动模拟器提前量', type:'number', value:2, unit:'分钟'}
  ]},
  {name:'通知', open:false, items:[
    {k:'notifyErr',label:'出错时通知', type:'switch', value:true},
    {k:'notifyAll',label:'每次跑完都通知', type:'switch', value:false, help:'默认关闭：只在需要你处理时打扰'},
    {k:'channel',  label:'通知渠道', type:'select', value:'Server酱', options:['Server酱','Bark','钉钉','Telegram','无']}
  ]},
  {name:'高级', open:false, items:[
    {k:'shotInt',  label:'战斗截图间隔', type:'number', value:1.0, unit:'秒', restart:true, help:'改小更灵敏但更吃 CPU'},
    {k:'saveErr',  label:'出错时保存截图', type:'switch', value:true, restart:true},
    {k:'antiBan',  label:'防封随机延迟', type:'switch', value:true, help:'在操作之间插入 50–200ms 抖动'}
  ]}
];
export const PRESETS = {
  '新手推荐': {rule:'Filter（按开发者规则）', queueMode:false, stopLow:true, notifyAll:false, antiBan:true},
  '省电':     {shotInt:2.0, antiBan:true, notifyAll:false, saveErr:true},
  '极限':     {shotInt:0.6, rounds:100, antiBan:false}
};

export const ROUTINES = [
  {id:'daily', name:'日常一键', desc:'签到、悬赏、小猫咪、金币妖怪、花合战、地鬼', est:'约 3h20m', tasks:6},
  {id:'signin', name:'只签到', desc:'签到 + 领取邮件 + 花合战', est:'约 12m', tasks:3},
  {id:'full', name:'全部拉满', desc:'日常 + 御魂刷满 + 寮活动 + 斗技', est:'约 8h10m', tasks:23}
];
export const EMUS = [
  {id:'mumu', name:'MuMu 12', dd:'127.0.0.1:7555 · 已检测到'},
  {id:'ld',   name:'LDPlayer 9', dd:'127.0.0.1:5555 · 已检测到'},
  {id:'adb',  name:'其他 / 手动 ADB', dd:'填地址与端口'}
];
