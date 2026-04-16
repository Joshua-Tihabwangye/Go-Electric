"""
EVENT BUS (INTERNAL NOTIFICATIONS)
The Event Bus is like a "Megaphone" for the application.
When something important happens (like a car starting to charge),
the system "shouts" it through the megaphone so that other parts 
(like a real-time map or a logging system) can hear it and react.
"""

from __future__ import annotations

import json
import logging
from typing import Any

logger = logging.getLogger(__name__)

# We use Redis as our "Megaphone" technology.
# It's a special fast database that is great at sending messages.
try:
    from redis.asyncio import Redis, from_url
except ImportError:  # pragma: no cover - optional runtime dependency
    Redis = Any  # type: ignore[assignment,misc]
    from_url = None  # type: ignore[assignment]


class RedisEventBus:
    """
    Handles sending (publishing) messages to Redis.
    """
    def __init__(self, redis_url: str, channel: str) -> None:
        self.redis_url = redis_url
        self.channel = channel
        self._redis: Any = None

    async def connect(self) -> None:
        """
        Connects to the Redis server.
        """
        if from_url is None:
            logger.warning("redis package not installed; event publishing disabled")
            return
        try:
            # Connect using the URL from our .env file.
            self._redis = from_url(self.redis_url, encoding="utf-8", decode_responses=True)
            # 'Ping' is like saying "Hello? Are you there?" to the server.
            if self._redis is not None:
                await self._redis.ping()
            logger.info("connected to redis", extra={"url": self.redis_url})
        except Exception as e:
            # If Redis isn't running, we don't crash. We just disable notifications.
            logger.warning("could not connect to redis; events will not be published: %s", e)
            self._redis = None

    async def close(self) -> None:
        """
        Disconnects from Redis when the app stops.
        """
        if self._redis is None:
            return
        await self._redis.aclose()
        self._redis = None

    async def publish(self, event_type: str, payload: dict[str, Any]) -> bool:
        """
        Shouts a message through the megaphone!
        
        event_type: What happened (e.g. "CONNECTED")
        payload: The details (e.g. "Charger ID: 123")
        """
        if self._redis is None:
            return False
            
        # We package the event into a single dictionary.
        message = {"event_type": event_type, "payload": payload}
        
        # json.dumps converts the Python dictionary into a String (Text).
        # We have to do this because Redis only understands text/bytes, not Python objects.
        await self._redis.publish(self.channel, json.dumps(message))
        return True
