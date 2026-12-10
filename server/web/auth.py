"""单口令登录 + 签名 cookie（DESIGN.md §9 的最小实现）。

三条约束：

1. **口令没配 = 写接口整体关闭**。只读回放照旧可用；一旦 ``AGENT_WEB_PASSWORD``
   设了，才允许发起 run / 审批。绝不提供一个"默认没密码"的写入口。
2. cookie 是「过期时间戳 + HMAC」，签名密钥由口令派生——改口令等于所有会话失效。
3. 登录失败按客户端 IP 限流，挡在线爆破。

这不是完整的用户体系（DESIGN §13 明确不做多租户），够挡住公网上的随手乱试。
"""

from __future__ import annotations

import hashlib
import hmac
import os
import time

from fastapi import HTTPException, Request

COOKIE = "agent_session"
TTL_SECONDS = 12 * 3600

_MAX_FAILS = 5
_FAIL_WINDOW = 300
#: 最多记住多少个客户端。超过就顺手把过期的清掉——
#: 否则公网长期被扫，这个 dict 只增不减（每个来源 IP 一条，永远不释放）。
_MAX_TRACKED_CLIENTS = 2000
_fails: dict[str, list[float]] = {}


def _prune_fails(now: float) -> None:
    """把过期的失败记录清掉；只在表变大时做，平常不付这个成本。"""
    if len(_fails) <= _MAX_TRACKED_CLIENTS:
        return
    for client, stamps in list(_fails.items()):
        fresh = [stamp for stamp in stamps if now - stamp < _FAIL_WINDOW]
        if fresh:
            _fails[client] = fresh
        else:
            _fails.pop(client, None)


def password() -> str | None:
    value = os.getenv("AGENT_WEB_PASSWORD")
    return value or None


def write_enabled() -> bool:
    return password() is not None


def _key() -> bytes:
    return hashlib.sha256(("agent-web\0" + (password() or "")).encode("utf-8")).digest()


def issue_token(now: float | None = None) -> str:
    exp = int((now if now is not None else time.time())) + TTL_SECONDS
    signature = hmac.new(_key(), str(exp).encode(), hashlib.sha256).hexdigest()
    return f"{exp}.{signature}"


def verify_token(token: str | None, now: float | None = None) -> bool:
    if not token or not write_enabled():
        return False
    try:
        exp_text, signature = token.split(".", 1)
        exp = int(exp_text)
    except (ValueError, AttributeError):
        return False
    if exp < (now if now is not None else time.time()):
        return False
    expected = hmac.new(_key(), exp_text.encode(), hashlib.sha256).hexdigest()
    return hmac.compare_digest(signature, expected)


def login(password_in: str, client: str) -> str:
    """校验口令并签发 token；失败抛 401 / 限流抛 429。"""
    if not write_enabled():
        raise HTTPException(status_code=403, detail="服务端没配置 AGENT_WEB_PASSWORD，写接口关闭")

    now = time.time()
    _prune_fails(now)
    recent = [stamp for stamp in _fails.get(client, []) if now - stamp < _FAIL_WINDOW]
    if len(recent) >= _MAX_FAILS:
        _fails[client] = recent
        raise HTTPException(status_code=429, detail="登录失败次数过多，请稍后再试")

    if not hmac.compare_digest(password_in, password() or ""):
        recent.append(now)
        _fails[client] = recent
        raise HTTPException(status_code=401, detail="口令不对")

    _fails.pop(client, None)
    return issue_token(now)


def authenticated(request: Request) -> bool:
    return verify_token(request.cookies.get(COOKIE))


def require(request: Request) -> None:
    """写接口的依赖：没登录一律 401。"""
    if not write_enabled():
        raise HTTPException(status_code=403, detail="服务端没配置 AGENT_WEB_PASSWORD，写接口关闭")
    if not authenticated(request):
        raise HTTPException(status_code=401, detail="需要先登录")
