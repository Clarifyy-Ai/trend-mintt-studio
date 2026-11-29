"""Notifications: in-app inbox, per-event channel preferences, quiet hours and pluggable senders
(spec section 8.19). External channels (toast, email, push, chat) are injected callables; the
default records deliveries to an outbox so nothing is sent for real.
"""

from .store import EVENTS, CHANNELS, NotificationCenter, default_center
from .api import create_router

__all__ = ["EVENTS", "CHANNELS", "NotificationCenter", "default_center", "create_router"]
