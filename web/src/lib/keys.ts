/**
 * 键盘与浮层的公共设施（UI-SPEC §2.3 / §2.4）。
 *
 * 核心原则：**单键不抢输入焦点**。用户在搜索框里打 "s" 不应该触发"启动"，
 * 在命令面板里打 "g" 不应该跳去账号墙。
 */

/** 当前焦点是否在可输入元素里 */
export function isTypingTarget(el: EventTarget | null): boolean {
  if (!(el instanceof HTMLElement)) return false;
  const tag = el.tagName;
  if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return true;
  if (el.isContentEditable) return true;
  // role=textbox 之类的自定义输入
  if (el.getAttribute('role') === 'textbox') return true;
  return false;
}

export function isMac(): boolean {
  if (typeof navigator === 'undefined') return false;
  return /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent);
}

export function modKey(): string {
  return isMac() ? '⌘' : 'Ctrl';
}

/**
 * 生成一组「命令面板」用的模糊匹配分数。返回 -1 表示不匹配。
 *
 * 规则：
 * - 子串命中得分最高（越靠前越高）
 * - 否则按字符顺序子序列匹配（camel / 拼音首字母式）
 * - 连续命中有额外加成（更接近人预期）
 */
export function fuzzyScore(query: string, text: string): number {
  const q = query.trim().toLowerCase();
  const t = text.toLowerCase();
  if (!q) return 0;
  const idx = t.indexOf(q);
  if (idx !== -1) return 1000 - idx * 5 - (t.length - q.length);

  let score = 0;
  let ti = 0;
  let streak = 0;
  for (const ch of q) {
    const found = t.indexOf(ch, ti);
    if (found === -1) return -1;
    streak = found === ti ? streak + 1 : 1;
    score += 10 + streak * 5;
    ti = found + 1;
  }
  return score;
}

/** 把命中的片段包成高亮区间，供渲染用（不引入 v-html，避免 XSS）。 */
export function splitHighlight(text: string, query: string): { text: string; hit: boolean }[] {
  const q = query.trim();
  if (!q) return [{ text, hit: false }];
  const lower = text.toLowerCase();
  const idx = lower.indexOf(q.toLowerCase());
  if (idx === -1) return [{ text, hit: false }];
  return [
    { text: text.slice(0, idx), hit: false },
    { text: text.slice(idx, idx + q.length), hit: true },
    { text: text.slice(idx + q.length), hit: false },
  ].filter((p) => p.text.length > 0);
}
