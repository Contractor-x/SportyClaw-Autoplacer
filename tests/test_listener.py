import asyncio

import pytest

pytest.importorskip("telethon")

from bot import listener, main as main_module


class _FakeHealthEvent:
    def __init__(self):
        self.responses = []
        self.replies = []
        self.chat_id = -1001234567890

    async def respond(self, text: str):
        self.responses.append(text)

    async def reply(self, text: str):
        self.replies.append(text)


@pytest.mark.asyncio
async def test_health_uses_bot_api_when_token_is_configured(monkeypatch):
    event = _FakeHealthEvent()
    monkeypatch.setattr(listener, "HEALTH_REFRESH_BALANCE", False)
    monkeypatch.setattr(listener, "BOT_TOKEN", "123:abc")
    monkeypatch.setattr(main_module, "is_bankroll_ready", lambda: True)
    main_module.daily_stats.update({"placed": 1, "won": 0, "lost": 0, "ongoing": 1, "profit": 0.0, "loss": 0.0})

    calls = []
    monkeypatch.setattr(listener, "_bot_api_send_message", lambda chat_id, text: calls.append((chat_id, text)))

    await listener._handle_health_command(event)

    assert not event.responses
    assert not event.replies
    assert len(calls) == 1
    chat_id, text = calls[0]
    assert chat_id == event.chat_id
    assert "Bankroll initialized: yes" in text


@pytest.mark.asyncio
async def test_health_falls_back_to_respond_without_bot_token(monkeypatch):
    event = _FakeHealthEvent()
    monkeypatch.setattr(listener, "HEALTH_REFRESH_BALANCE", False)
    monkeypatch.setattr(listener, "BOT_TOKEN", "")
    monkeypatch.setattr(main_module, "is_bankroll_ready", lambda: True)

    await listener._handle_health_command(event)

    assert len(event.responses) == 1
    assert not event.replies


def test_allowed_sender_single_or_many_ids(monkeypatch):
    monkeypatch.setattr(listener, "ALLOWED_USER_IDS", {"42", "99"})
    assert listener._is_allowed_sender(42)
    assert listener._is_allowed_sender(99)
    assert not listener._is_allowed_sender(100)


def test_get_telethon_credentials_supports_aliases(monkeypatch):
    monkeypatch.delenv("API_ID", raising=False)
    monkeypatch.delenv("API_HASH", raising=False)
    monkeypatch.setenv("TELETHON_API_ID", "123456")
    monkeypatch.setenv("TELETHON_API_HASH", "hash-value")

    api_id, api_hash = listener._get_telethon_credentials()

    assert api_id == 123456
    assert api_hash == "hash-value"


def test_get_telethon_credentials_rejects_bad_api_id(monkeypatch):
    monkeypatch.setenv("API_ID", "not-a-number")
    monkeypatch.setenv("API_HASH", "hash-value")

    with pytest.raises(RuntimeError, match="Invalid Telegram API_ID"):
        listener._get_telethon_credentials()


def test_load_monitored_chats_supports_three_named_vars(monkeypatch):
    for name in ("TELETHON_CHAT_1", "TELETHON_CHAT_2", "TELETHON_CHAT_3", "TELETHON_CHATS"):
        monkeypatch.delenv(name, raising=False)

    monkeypatch.setenv("TELETHON_CHAT_1", "group-one")
    monkeypatch.setenv("TELETHON_CHAT_2", "group-two")
    monkeypatch.setenv("TELETHON_CHAT_3", "group-three")

    assert listener._load_monitored_chats() == ["group-one", "group-two", "group-three"]


def test_load_monitored_chats_caps_to_three_and_dedupes(monkeypatch):
    for name in ("TELETHON_CHAT_1", "TELETHON_CHAT_2", "TELETHON_CHAT_3", "TELETHON_CHATS"):
        monkeypatch.delenv(name, raising=False)

    monkeypatch.setenv("TELETHON_CHAT_1", "group-one")
    monkeypatch.setenv("TELETHON_CHAT_2", "group-two")
    monkeypatch.setenv("TELETHON_CHAT_3", "group-three")
    monkeypatch.setenv("TELETHON_CHATS", "group-two, group-four")

    assert listener._load_monitored_chats() == ["group-one", "group-two", "group-three"]


@pytest.mark.asyncio
async def test_run_placement_success_updates_stats(monkeypatch):
    monkeypatch.setattr(main_module, "wait_for_bankroll_ready", lambda timeout_seconds=0.0: _true())
    monkeypatch.setattr(main_module, "ensure_bankroll_initialized", lambda force=False: _ok())
    monkeypatch.setattr(listener, "has_available_allocation", lambda: True)
    monkeypatch.setattr(listener, "reserve_stake", lambda: 100.0)
    monkeypatch.setattr(listener, "place_bet_with_code", lambda code, stake: (True, "ok"))

    main_module.daily_stats.update({"placed": 0, "won": 0, "lost": 0, "ongoing": 0, "profit": 0.0, "loss": 0.0})
    success, _ = await listener._run_placement("ABC123")

    assert success is True
    assert main_module.daily_stats["placed"] == 1
    assert main_module.daily_stats["ongoing"] == 1


@pytest.mark.asyncio
async def test_run_placement_releases_stake_on_failure(monkeypatch):
    released = {"amount": 0.0}

    monkeypatch.setattr(main_module, "wait_for_bankroll_ready", lambda timeout_seconds=0.0: _true())
    monkeypatch.setattr(main_module, "ensure_bankroll_initialized", lambda force=False: _ok())
    monkeypatch.setattr(listener, "has_available_allocation", lambda: True)
    monkeypatch.setattr(listener, "reserve_stake", lambda: 50.0)
    monkeypatch.setattr(listener, "release_stake", lambda amount: released.__setitem__("amount", amount))
    monkeypatch.setattr(listener, "place_bet_with_code", lambda code, stake: (False, "failed"))

    success, _ = await listener._run_placement("ABC123")

    assert success is False
    assert released["amount"] == 50.0


async def _true():
    return True


async def _ok():
    return {"ok": True}


@pytest.mark.asyncio
async def test_enqueue_code_for_placement_accepts_valid_code(monkeypatch):
    drained = []
    monkeypatch.setattr(listener, "_placement_queue", asyncio.Queue())

    accepted = await listener.enqueue_code_for_placement("abc123")
    assert accepted is True

    queued = await listener._placement_queue.get()
    drained.append(queued)
    assert drained[0][0] == "ABC123"


@pytest.mark.asyncio
async def test_enqueue_code_for_placement_rejects_invalid_code(monkeypatch):
    monkeypatch.setattr(listener, "_placement_queue", asyncio.Queue())

    accepted = await listener.enqueue_code_for_placement("not-a-code")
    assert accepted is False
    assert listener._placement_queue.empty()
