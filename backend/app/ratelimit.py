import logging
import math

import redis

log = logging.getLogger(__name__)

# Atomic token bucket. Runs inside Redis so concurrent API instances can't race.
# Uses Redis server time so API-node clock skew doesn't matter. Needs Redis >= 5.
TOKEN_BUCKET_LUA = """
local key = KEYS[1]
local capacity = tonumber(ARGV[1])
local refill = tonumber(ARGV[2])
local cost = tonumber(ARGV[3])
local t = redis.call('TIME')
local now = tonumber(t[1]) + tonumber(t[2]) / 1000000
local data = redis.call('HMGET', key, 'tokens', 'ts')
local tokens = tonumber(data[1])
local ts = tonumber(data[2])
if tokens == nil then
  tokens = capacity
  ts = now
end
tokens = math.min(capacity, tokens + math.max(0, now - ts) * refill)
local allowed = 0
local retry_after = 0
if tokens >= cost then
  tokens = tokens - cost
  allowed = 1
else
  retry_after = (cost - tokens) / refill
end
redis.call('HSET', key, 'tokens', tostring(tokens), 'ts', tostring(now))
redis.call('EXPIRE', key, math.ceil(capacity / refill) + 1)
return {allowed, tostring(retry_after)}
"""


class RateLimiter:
    def __init__(self, client: redis.Redis, capacity: int, refill_per_second: float):
        self._script = client.register_script(TOKEN_BUCKET_LUA)
        self.capacity = capacity
        self.refill = refill_per_second

    def check(self, tenant_id: str, cost: int = 1) -> tuple[bool, int]:
        """Returns (allowed, retry_after_seconds). Fails open if Redis is unavailable:
        dropping customer events because the limiter is down is worse than briefly
        not limiting."""
        try:
            allowed, retry_after = self._script(
                keys=[f"rl:{tenant_id}"], args=[self.capacity, self.refill, cost]
            )
        except redis.RedisError:
            log.warning("rate limiter unavailable, failing open")
            return True, 0
        return bool(int(allowed)), math.ceil(float(retry_after))
