"""Async Telegram command/message handlers."""

from __future__ import annotations

import asyncio
import logging
from collections import OrderedDict
from collections.abc import Collection

from telegram import Update
from telegram.ext import Application, CommandHandler, ContextTypes, MessageHandler, filters

from alpinist.agent import Agent

LOGGER = logging.getLogger(__name__)
TELEGRAM_MAX_MESSAGE_LENGTH = 4096
DEFAULT_MAX_TRACKED_CHATS = 1000


def split_telegram_message(text: str, max_length: int = TELEGRAM_MAX_MESSAGE_LENGTH) -> list[str]:
    """Split text into Telegram-safe chunks of at most ``max_length`` characters."""
    if max_length <= 0:
        raise ValueError("max_length must be positive.")
    if len(text) <= max_length:
        return [text]

    chunks: list[str] = []
    remaining = text
    while len(remaining) > max_length:
        window = remaining[:max_length]
        split_at = window.rfind("\n")
        if split_at <= 0:
            split_at = window.rfind(" ")

        if split_at > 0:
            chunk = remaining[:split_at].rstrip()
            rest = remaining[split_at + 1 :]
            if chunk:
                chunks.append(chunk)
                remaining = rest
                continue

        chunks.append(remaining[:max_length])
        remaining = remaining[max_length:]

    if remaining:
        chunks.append(remaining)
    return chunks or [text[:max_length]]


class TelegramHandlers:
    """Collection of handlers with per-chat history, locks, and access control."""

    def __init__(
        self,
        agent: Agent,
        demo_mode: bool,
        allowed_user_ids: Collection[int] = (),
        allowed_chat_ids: Collection[int] = (),
        max_tracked_chats: int = DEFAULT_MAX_TRACKED_CHATS,
    ) -> None:
        self._agent = agent
        self._demo_mode = demo_mode
        self._allowed_user_ids = frozenset(allowed_user_ids)
        self._allowed_chat_ids = frozenset(allowed_chat_ids)
        self._max_tracked_chats = max(1, max_tracked_chats)
        self._chat_histories: OrderedDict[int, list[dict[str, str]]] = OrderedDict()
        self._locks: OrderedDict[int, asyncio.Lock] = OrderedDict()

    def register(self, application: Application) -> None:
        application.add_handler(CommandHandler("start", self.start))
        application.add_handler(CommandHandler("help", self.help_command))
        application.add_handler(CommandHandler("reset", self.reset))
        application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, self.handle_text))

    def _is_authorized(self, update: Update) -> bool:
        if self._allowed_user_ids:
            user_id = update.effective_user.id if update.effective_user else None
            if user_id not in self._allowed_user_ids:
                LOGGER.warning("Rejected unauthorized Telegram user_id=%s", user_id)
                return False
        if self._allowed_chat_ids:
            chat_id = update.effective_chat.id if update.effective_chat else None
            if chat_id not in self._allowed_chat_ids:
                LOGGER.warning("Rejected unauthorized Telegram chat_id=%s", chat_id)
                return False
        return True

    def _evict_old_chats(self) -> None:
        for stale_chat_id in list(self._chat_histories.keys()):
            if len(self._chat_histories) <= self._max_tracked_chats:
                break
            lock = self._locks.get(stale_chat_id)
            if lock is not None and lock.locked():
                continue
            self._chat_histories.pop(stale_chat_id, None)
            self._locks.pop(stale_chat_id, None)

        for stale_chat_id in list(self._locks.keys()):
            if len(self._locks) <= self._max_tracked_chats:
                break
            lock = self._locks[stale_chat_id]
            if not lock.locked() and stale_chat_id not in self._chat_histories:
                self._locks.pop(stale_chat_id, None)

    def _lock_for(self, chat_id: int) -> asyncio.Lock:
        lock = self._locks.get(chat_id)
        if lock is None:
            lock = asyncio.Lock()
            self._locks[chat_id] = lock
        else:
            self._locks.move_to_end(chat_id)
        return lock

    def _get_or_create_history(self, chat_id: int) -> list[dict[str, str]]:
        history = self._chat_histories.get(chat_id)
        if history is None:
            history = []
            self._chat_histories[chat_id] = history
        else:
            self._chat_histories.move_to_end(chat_id)
        self._evict_old_chats()
        return history

    async def start(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        _ = context
        if not update.message:
            return
        if not self._is_authorized(update):
            return
        mode = "demo" if self._demo_mode else "real"
        await update.message.reply_text(
            "Alpinist bot is online.\n"
            f"Mode: {mode}\n"
            "Send any text to chat, or use /help for commands."
        )

    async def help_command(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        _ = context
        if not update.message:
            return
        if not self._is_authorized(update):
            return
        await update.message.reply_text(
            "/start - show bot status\n"
            "/help - show commands\n"
            "/reset - clear chat history for this chat\n"
            "Send plain text to get a response."
        )

    async def reset(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        _ = context
        if not update.message or not update.effective_chat:
            return
        if not self._is_authorized(update):
            return
        chat_id = update.effective_chat.id
        async with self._lock_for(chat_id):
            history = self._get_or_create_history(chat_id)
            self._agent.reset_history(history=history)
        await update.message.reply_text("History reset for this chat.")

    async def handle_text(self, update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
        _ = context
        if not update.message or not update.effective_chat:
            return
        if not self._is_authorized(update):
            return

        chat_id = update.effective_chat.id
        prompt = (update.message.text or "").strip()
        if not prompt:
            await update.message.reply_text("Please send a non-empty message.")
            return

        lock = self._lock_for(chat_id)
        async with lock:
            history = self._get_or_create_history(chat_id)
            try:
                response = await asyncio.to_thread(self._agent.run_once, prompt, history)
                for chunk in split_telegram_message(response):
                    await update.message.reply_text(chunk)
            except Exception:  # noqa: BLE001 - keep bot alive on any processing or reply failures
                LOGGER.exception("Failed to process or send message for chat_id=%s", chat_id)
                try:
                    await update.message.reply_text(
                        "Sorry, I hit an internal error. Please try again."
                    )
                except Exception:  # noqa: BLE001 - avoid crashing if fallback reply fails
                    LOGGER.exception("Failed to send error reply for chat_id=%s", chat_id)
