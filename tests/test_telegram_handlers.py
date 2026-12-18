from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from alpinist.agent import Agent
from alpinist.config import Config
from alpinist.telegram_bot.app import _run_local_demo_simulator
from alpinist.telegram_bot.handlers import (
    TELEGRAM_MAX_MESSAGE_LENGTH,
    TelegramHandlers,
    split_telegram_message,
)


def _make_update(
    *,
    chat_id: int = 100,
    user_id: int = 200,
    text: str | None = "hello alpinist",
) -> SimpleNamespace:
    message = SimpleNamespace(text=text, reply_text=AsyncMock())
    return SimpleNamespace(
        message=message,
        effective_chat=SimpleNamespace(id=chat_id),
        effective_user=SimpleNamespace(id=user_id),
    )


def test_split_telegram_message_respects_limit_and_boundaries() -> None:
    short = "hello"
    assert split_telegram_message(short) == ["hello"]

    long_lines = ("a" * 3000) + "\n" + ("b" * 3000)
    chunks = split_telegram_message(long_lines)
    assert len(chunks) == 2
    assert all(len(chunk) <= TELEGRAM_MAX_MESSAGE_LENGTH for chunk in chunks)
    assert chunks[0] == "a" * 3000
    assert chunks[1] == "b" * 3000

    unbroken = "x" * 9000
    hard_chunks = split_telegram_message(unbroken)
    assert [len(c) for c in hard_chunks] == [4096, 4096, 808]


def test_telegram_handlers_allowlist_blocks_unauthorized_users() -> None:
    agent = Agent(config=Config(demo_mode=True))
    handlers = TelegramHandlers(
        agent=agent,
        demo_mode=True,
        allowed_user_ids={200},
        allowed_chat_ids={100},
    )

    bad_user_update = _make_update(chat_id=100, user_id=999, text="hello alpinist")
    bad_chat_update = _make_update(chat_id=999, user_id=200, text="hello alpinist")
    good_update = _make_update(chat_id=100, user_id=200, text="hello alpinist")

    async def scenario() -> None:
        await handlers.start(bad_user_update, None)  # type: ignore[arg-type]
        await handlers.handle_text(bad_user_update, None)  # type: ignore[arg-type]
        await handlers.reset(bad_chat_update, None)  # type: ignore[arg-type]
        await handlers.handle_text(good_update, None)  # type: ignore[arg-type]

    asyncio.run(scenario())

    bad_user_update.message.reply_text.assert_not_awaited()
    bad_chat_update.message.reply_text.assert_not_awaited()
    good_update.message.reply_text.assert_awaited_once()
    assert 999 not in handlers._chat_histories
    assert len(handlers._chat_histories[100]) == 2


def test_telegram_reset_waits_for_inflight_turn_lock() -> None:
    class SlowAgent(Agent):
        def __init__(self) -> None:
            super().__init__(config=Config(demo_mode=True))
            self.started = asyncio.Event()
            self.release = asyncio.Event()

        def run_once(self, prompt: str, history=None) -> str:
            _ = prompt
            # Signal test harness that worker is inside run_once, then sleep briefly.
            import time

            time.sleep(0.05)
            assert history is not None
            history.append({"role": "user", "content": "in-flight"})
            history.append({"role": "assistant", "content": "done"})
            return "done"

    agent = SlowAgent()
    handlers = TelegramHandlers(agent=agent, demo_mode=True)
    text_update = _make_update(chat_id=42, user_id=1, text="slow prompt")
    reset_update = _make_update(chat_id=42, user_id=1, text="/reset")

    async def scenario() -> None:
        task_text = asyncio.create_task(
            handlers.handle_text(text_update, None)  # type: ignore[arg-type]
        )
        await asyncio.sleep(0.01)
        task_reset = asyncio.create_task(
            handlers.reset(reset_update, None)  # type: ignore[arg-type]
        )
        await asyncio.gather(task_text, task_reset)

    asyncio.run(scenario())

    assert handlers._chat_histories[42] == []
    reset_update.message.reply_text.assert_awaited_once_with("History reset for this chat.")


def test_telegram_chunks_long_responses_and_catches_reply_errors() -> None:
    class LongAgent(Agent):
        def run_once(self, prompt: str, history=None) -> str:
            _ = prompt, history
            return ("word " * 1000).strip()

    handlers = TelegramHandlers(agent=LongAgent(config=Config(demo_mode=True)), demo_mode=True)
    update = _make_update(chat_id=7, user_id=1, text="give long reply")

    asyncio.run(handlers.handle_text(update, None))  # type: ignore[arg-type]

    assert update.message.reply_text.await_count == 2
    for call in update.message.reply_text.await_args_list:
        assert len(call.args[0]) <= TELEGRAM_MAX_MESSAGE_LENGTH

    # Verify reply_text failure is caught cleanly inside error handling
    failing_update = _make_update(chat_id=8, user_id=1, text="trigger failure")
    failing_update.message.reply_text = AsyncMock(
        side_effect=[RuntimeError("Telegram API error"), None]
    )
    asyncio.run(handlers.handle_text(failing_update, None))  # type: ignore[arg-type]
    assert failing_update.message.reply_text.await_count == 2
    assert "internal error" in failing_update.message.reply_text.await_args_list[1].args[0]


def test_telegram_bounds_tracked_chats() -> None:
    agent = Agent(config=Config(demo_mode=True))
    handlers = TelegramHandlers(agent=agent, demo_mode=True, max_tracked_chats=2)

    async def scenario() -> None:
        for cid in (1, 2, 3):
            await handlers.handle_text(
                _make_update(chat_id=cid, user_id=1, text="hello alpinist"),
                None,  # type: ignore[arg-type]
            )

    asyncio.run(scenario())

    assert list(handlers._chat_histories.keys()) == [2, 3]
    assert set(handlers._locks.keys()) == {2, 3}


def test_local_demo_simulator_handles_commands_and_exit(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    inputs = iter(["/start", "/help", "hello alpinist", "/reset", "/q"])
    monkeypatch.setattr("builtins.input", lambda _prompt="": next(inputs))

    agent = Agent(config=Config(demo_mode=True))
    asyncio.run(_run_local_demo_simulator(agent))

    captured = capsys.readouterr().out
    assert "Alpinist demo bot is online" in captured
    assert "Hello from Alpinist demo mode." in captured
    assert "History reset." in captured
    assert agent.history == []
