/**
 * 写命令客户端（M1）。
 *
 * 契约（reference/event-contract.md §5/§6）：
 * - 命令返回 **202 + 回执**，绝不返回最终状态；
 * - 前端收到 202 后进入 loading，**等 `state.changed` 落地才更新界面**；
 * - 启动/停止带 `Idempotency-Key`（uuid），服务端 60s 内去重。
 *
 * 因此这里的函数只负责"发出请求 + 报告受理结果"，
 * 不负责改本地账号状态——那由 WS 事件驱动。
 */

/**
 * 默认**同源**（空字符串），由 Vite 的 `/api` 代理转发到 gateway。
 *
 * 之前硬拼 `${location.hostname}:8765`：从远程域名访问时，浏览器的
 * hostname 是不可达的域名，而 8765 端口并未对外暴露 —— 页面一打开就
 * 弹「与引擎断开」。改用同源相对路径后，本地/远程访问都正常。
 *
 * 需要直连别的后端点时，用 VITE_API 覆盖。
 */
export const API_BASE: string = (import.meta as any).env?.VITE_API ?? '';

export interface CommandResult {
  ok: boolean;
  /** 受理成功时的服务端回执（run_id 等） */
  receipt?: any;
  /** 失败码，如 ALREADY_RUNNING / NOT_RUNNING / INVALID_ACTION */
  code?: string;
  message?: string;
  hint?: string;
  /**
   * 动作是否**真正被执行**（处方动作专用）。
   * false 表示 gateway 受理了但没能力执行（如 switch_device 需要改配置），
   * 此时 `message` 是给用户看的原因，UI 应如实展示而非报"成功"。
   */
  executed?: boolean;
}

function uuid(): string {
  try {
    return crypto.randomUUID();
  } catch {
    return `k-${Date.now()}-${Math.random().toString(16).slice(2)}`;
  }
}

async function send(method: string, path: string, body?: any): Promise<CommandResult> {
  const headers: Record<string, string> = { 'Idempotency-Key': uuid() };
  if (body !== undefined) headers['Content-Type'] = 'application/json';
  try {
    const res = await fetch(`${API_BASE}${path}`, {
      method,
      headers,
      body: body === undefined ? undefined : JSON.stringify(body),
    });
    if (res.status === 202) {
      let receipt: any = null;
      try { receipt = await res.json(); } catch { /* 202 可无 body */ }
      return { ok: true, receipt };
    }
    let detail: any = {};
    try { detail = (await res.json()).detail ?? {}; } catch { /* ignore */ }
    if (typeof detail === 'string') detail = { message: detail };
    return {
      ok: false,
      code: detail.code ?? `HTTP_${res.status}`,
      message: detail.message ?? `请求失败（${res.status}）`,
      hint: detail.hint ?? '',
    };
  } catch (e: any) {
    return { ok: false, code: 'NETWORK', message: '无法连接引擎', hint: String(e?.message ?? e) };
  }
}

export const commands = {
  start: (id: string) => send('POST', `/api/accounts/${encodeURIComponent(id)}/runs`, { trigger: 'user' }),
  stop: (id: string) => send('DELETE', `/api/accounts/${encodeURIComponent(id)}/runs/current`),
  action: (id: string, act: string, span?: string) =>
    send('POST', `/api/accounts/${encodeURIComponent(id)}/actions/${encodeURIComponent(act)}`, span ? { span } : {}),
};
