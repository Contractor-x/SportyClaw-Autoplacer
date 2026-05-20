import asyncio
from dataclasses import dataclass
import importlib
import logging
import os
from typing import Any

from bot.parser import extract_bet_codes
from bot.x_listener.ocr import extract_text_from_image_urls

logger = logging.getLogger(__name__)

X_USERNAME_ENV_VARS = ("X_USERNAME_1", "X_USERNAME_2", "X_USERNAME_3")
X_LEGACY_USERS = os.getenv("X_USERNAMES", "").strip()
X_POLL_INTERVAL_SECONDS = int(os.getenv("X_POLL_INTERVAL_SECONDS", "300"))

_watcher_task: asyncio.Task | None = None
_last_seen_post_ids: dict[str, int] = {}
_twikit_guest_client: Any | None = None

@dataclass(frozen=True)
class XPost:
    post_id: int
    text: str
    media_urls: tuple[str, ...] = ()


def _parse_usernames(raw: str) -> list[str]:
    users: list[str] = []
    for part in raw.split(","):
        token = part.strip().lstrip("@")
        if token:
            users.append(token)
    return users


def _load_monitored_users() -> list[str]:
    users: list[str] = []
    for name in X_USERNAME_ENV_VARS:
        value = os.getenv(name, "").strip().lstrip("@")
        if value:
            users.append(value)

    users.extend(_parse_usernames(X_LEGACY_USERS))

    deduped: list[str] = []
    seen: set[str] = set()
    for user in users:
        if user in seen:
            continue
        seen.add(user)
        deduped.append(user)

    if len(deduped) > 3:
        logger.warning("Only the first 3 X usernames will be monitored; extra usernames will be ignored.")
        deduped = deduped[:3]

    return deduped


def _extract_tweet_text(tweet: Any) -> str:
    text = (
        getattr(tweet, "rawContent", None)
        or getattr(tweet, "content", None)
        or getattr(tweet, "text", None)
        or getattr(tweet, "full_text", "")
    )
    return str(text or "").strip()


def _extract_url_candidates(item: Any) -> list[str]:
    candidates: list[str] = []
    if isinstance(item, str) and item.strip():
        candidates.append(item.strip())
        return candidates

    for attr_name in (
        "fullUrl",
        "full_url",
        "url",
        "mediaUrl",
        "media_url",
        "thumbnailUrl",
        "thumbnail_url",
        "previewUrl",
        "preview_url",
        "src",
    ):
        value = getattr(item, attr_name, None)
        if isinstance(value, str) and value.strip():
            candidates.append(value.strip())

    return candidates


def _extract_media_urls(tweet: Any) -> tuple[str, ...]:
    media_urls: list[str] = []
    seen: set[str] = set()

    for attr_name in ("media", "photos", "images", "attachments"):
        items = getattr(tweet, attr_name, None)
        if not items:
            continue
        if isinstance(items, dict):
            iterable = items.values()
        elif isinstance(items, (list, tuple, set)):
            iterable = items
        else:
            iterable = (items,)

        for item in iterable:
            for candidate in _extract_url_candidates(item):
                if candidate in seen:
                    continue
                seen.add(candidate)
                media_urls.append(candidate)

    return tuple(media_urls)


async def _check_scraper_available() -> bool:
    try:
        await _get_twikit_guest_client()
        return True
    except Exception:
        logger.exception("twikit guest client initialization failed.")
        return False


async def _get_twikit_guest_client() -> Any:
    global _twikit_guest_client
    if _twikit_guest_client is not None:
        return _twikit_guest_client

    guest_module = importlib.import_module("twikit.guest")
    client = guest_module.GuestClient()
    await client.activate()
    _twikit_guest_client = client
    return client


async def _fetch_recent_posts(username: str, limit: int = 10) -> list[XPost]:
    try:
        client = await _get_twikit_guest_client()
    except Exception as exc:
        raise RuntimeError(
            "twikit is unavailable in this environment. Install it to monitor X usernames."
        ) from exc

    user = await client.get_user_by_screen_name(username)
    user_id = str(getattr(user, "id", None) or getattr(user, "rest_id", "")).strip()
    if not user_id:
        raise RuntimeError(f"Could not resolve X user id for @{username}")

    posts: list[XPost] = []
    tweets = await client.get_user_tweets(user_id, "Tweets", count=max(limit, 1))
    for tweet in tweets:
        text = _extract_tweet_text(tweet)
        tweet_id = int(getattr(tweet, "id"))
        posts.append(XPost(tweet_id, text, _extract_media_urls(tweet)))
        if len(posts) >= limit:
            break
    return posts


def _should_forward_post(text: str) -> bool:
    return bool(extract_bet_codes(text))


async def _prime_user(username: str) -> None:
    posts = await _fetch_recent_posts(username, 1)
    if not posts:
        logger.warning("No post found for @%s while priming watcher.", username)
        return
    post_id = posts[0].post_id
    _last_seen_post_ids[username] = post_id
    logger.info("Primed watcher for @%s at post id %s", username, post_id)


async def _poll_user(username: str) -> None:
    posts = await _fetch_recent_posts(username, 10)
    if not posts:
        return

    last_seen = _last_seen_post_ids.get(username)
    newest_post_id = posts[0].post_id

    if last_seen is None:
        _last_seen_post_ids[username] = newest_post_id
        return

    unseen_posts = [post for post in posts if post.post_id > last_seen]
    if not unseen_posts:
        return

    unseen_posts.sort(key=lambda item: item.post_id)
    _last_seen_post_ids[username] = max(post.post_id for post in unseen_posts)

    from bot.listener import enqueue_code_for_placement

    for post in unseen_posts:
        ocr_text = ""
        if post.media_urls:
            ocr_text = await asyncio.to_thread(extract_text_from_image_urls, list(post.media_urls))

        combined_text = "\n".join(part for part in (post.text, ocr_text) if part).strip()
        if not combined_text:
            logger.info("Skipping empty X post from @%s at id %s", username, post.post_id)
            continue

        codes = extract_bet_codes(combined_text)
        if not codes:
            logger.info("Skipping X post without valid booking codes from @%s at id %s", username, post.post_id)
            continue

        if not _should_forward_post(combined_text):
            logger.info("Skipping non-betting X post from @%s at id %s", username, post.post_id)
            continue

        logger.info("Queueing %s code(s) from X post @%s id %s for direct placement.", len(codes), username, post.post_id)
        for code in codes:
            await enqueue_code_for_placement(code)


async def _watch_loop() -> None:
    users = _load_monitored_users()
    if not users:
        logger.warning("No X usernames configured. Source watching is disabled.")
        return

    if not await _check_scraper_available():
        logger.warning(
            "twikit guest mode is unavailable in this Python environment, so X watching is disabled. "
            "Install twikit to enable source monitoring."
        )
        return

    logger.info("Watching X usernames: %s", ", ".join(f"@{user}" for user in users))

    for username in users:
        try:
            await _prime_user(username)
        except Exception:
            logger.exception("Failed to prime X watcher for @%s.", username)

    while True:
        for username in users:
            try:
                await _poll_user(username)
            except Exception:
                logger.exception("Failed polling X username @%s.", username)
        await asyncio.sleep(X_POLL_INTERVAL_SECONDS)


def start_x_listener() -> None:
    global _watcher_task
    if _watcher_task is None or _watcher_task.done():
        _watcher_task = asyncio.create_task(_watch_loop())
