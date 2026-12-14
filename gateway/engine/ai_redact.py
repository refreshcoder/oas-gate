"""发送给外部模型前的脱敏。

不追求密码学级别的 DLP，只拦最常出现在 OAS 日志/配置里的凭据形态，
避免把 Server 酱 key、AI key、GitHub PAT、Authorization 头直接发出去。
"""
from __future__ import annotations

import re

_PATTERNS = [
    (re.compile(r"\bsk-[A-Za-z0-9_-]{12,}\b"), "sk-***"),
    (re.compile(r"\bsctp[0-9A-Za-z]{8,}\b"), "sctp***"),
    (re.compile(r"\bsc3key\s*[:=]\s*[^\s,}]+", re.I), "sc3key=***"),
    (re.compile(r"\bghp_[A-Za-z0-9]{20,}\b"), "ghp_***"),
    (re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"), "github_pat_***"),
    (re.compile(r"(?i)(authorization\s*:\s*bearer\s+)[^\s]+"), r"\1***"),
    (re.compile(r"(?i)(x-oas-token\s*:\s*)[^\s]+"), r"\1***"),
    (re.compile(r"(?i)((?:password|passwd|secret|token)\s*[=:]\s*)[^\s,}]+"), r"\1***"),
    (re.compile(r"(?i)([?&](?:token|key|apikey|api_key)=)[^&\s]+"), r"\1***"),
    (re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"), "***@***"),
]


def redact(text: str) -> str:
    if not text:
        return ""
    out = str(text)
    for pat, repl in _PATTERNS:
        out = pat.sub(repl, out)
    return out
