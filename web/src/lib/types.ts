// Design tokens are in app.css
export type State = 'IDLE'|'QUEUED'|'PREPARING'|'RUNNING'|'WAITING'|'COOLDOWN'|'NEEDS_HUMAN';
export const STATE_TEXT: Record<State,string> = {IDLE:'空闲',QUEUED:'排队',PREPARING:'准备',RUNNING:'运行',WAITING:'等待',COOLDOWN:'冷却',NEEDS_HUMAN:'待处理'};
export type DisplayState = State | 'STANDBY';
export const DISPLAY_TEXT: Record<DisplayState,string> = { ...STATE_TEXT, STANDBY: '待命' };
export const STATE_DOT: Record<State,string> = {IDLE:'c-idle',QUEUED:'c-queue',PREPARING:'c-queue',RUNNING:'c-run',WAITING:'c-wait',COOLDOWN:'c-wait',NEEDS_HUMAN:'c-need'};

export interface LogLine { t:string; lv:string; task:string; task_label?:string; text:string; rep?:number; }
export interface Handling {
  active?: boolean;
  stage?: string;
  progress?: number;
  source?: string;
  detail?: string;
  channel?: string;
  started_at?: string;
  updated_at?: string;
}

export interface Account {
  id:string; name:string; emu:string; state:State;
  interaction_paused?: boolean;
  current:{task:string;task_label?:string;step:string;progress:number;startedAt:number};
  queue:{task:string;eta:string}[];
  next:{task:string;label?:string;at:string};
  health:[string,string,string][];
  transitions:{t:string;from:string;to:string;by:string;why:string}[];
  /** 实时日志流（不在快照里，由 store.logLines 提供） */
  logs:LogLine[];
  schedule:{task:string;s:string;e:string;st:string}[];
  stats:{done:number;total?:number;ok:number;fail:number;dur_s?:number;avg:string};
  /** 历史页自取，不在账号快照里 */
  history:{d:string;task:string;r:string;dur:string;why?:string}[];
  handling?: Handling | null;
  issue?:{
    code:string; title:string; desc:string; actions?:string[];
    has_screenshot?:boolean; at?:string;
    repair?:{channel:string;status:string;detail?:string;at?:string};
    domain?:string; fingerprint?:string; repeat?:number;
    /** 历史归因：上次哪个动作修好了（样本不足时不存在） */
    history_hint?:{text:string; action:string; tried:number; resolved:number; rate:number};
    handling?: Handling | null;
  };
}

export interface NotificationRepair {
  channel: string;
  status: string;
  detail?: string;
  at?: string;
}

/** AI 托管状态（GET /api/ai）。永远不会包含 API key 明文。 */
export interface AiStatus {
  ignored_accounts?: number;
  auto_learn?: boolean;
  enabled: boolean;
  mode: 'report' | 'auto';
  model: string;
  base_url: string;
  daily_limit: number;
  key_set: boolean;
  key_hint: string;
  trigger: { threshold: number; window_s: number; cooldown_s: number };
  accounts: { id: string; used: number; remaining: number }[];
}


export interface RunDetailStep { t: string; step: string; rel_s: number | null }
export interface RunDetailField { key: string; label: string; before: number; after: number; delta: number }
export interface RunDetail {
  id: string;
  task: string;
  label: string;
  result: string;
  duration_s: number | null;
  started_at: string | null;
  at: string | null;
  steps: RunDetailStep[];
  invites: { lines: string[]; failed: number; note: string };
  rewards: {
    fields: RunDetailField[];
    before_at: string | null;
    after_at: string | null;
    lines: string[];
    currencies: { name: string; value: number }[];
    battles: number;
    note: string;
  };
  warnings: string[];
  log_count: number;
}
