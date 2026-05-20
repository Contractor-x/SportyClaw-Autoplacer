from bot.x_listener import watcher as source_watcher
from bot.x_listener import ocr as source_ocr


def test_extract_tweet_text_supports_twikit_text_field():
    class _Tweet:
        text = "  5C98NF  "

    assert source_watcher._extract_tweet_text(_Tweet()) == "5C98NF"


def test_load_monitored_users_supports_three_named_vars(monkeypatch):
    for name in ("X_USERNAME_1", "X_USERNAME_2", "X_USERNAME_3", "X_USERNAMES"):
        monkeypatch.delenv(name, raising=False)

    monkeypatch.setenv("X_USERNAME_1", "@alpha")
    monkeypatch.setenv("X_USERNAME_2", "beta")
    monkeypatch.setenv("X_USERNAME_3", "gamma")

    assert source_watcher._load_monitored_users() == ["alpha", "beta", "gamma"]


def test_load_monitored_users_caps_to_three_and_dedupes(monkeypatch):
    for name in ("X_USERNAME_1", "X_USERNAME_2", "X_USERNAME_3", "X_USERNAMES"):
        monkeypatch.delenv(name, raising=False)

    monkeypatch.setenv("X_USERNAME_1", "alpha")
    monkeypatch.setenv("X_USERNAME_2", "beta")
    monkeypatch.setenv("X_USERNAME_3", "gamma")
    monkeypatch.setenv("X_USERNAMES", "beta,delta")

    assert source_watcher._load_monitored_users() == ["alpha", "beta", "gamma"]


def test_extract_media_urls_reads_common_tweet_fields():
    class _Media:
        def __init__(self, full_url=None, url=None):
            self.fullUrl = full_url
            self.url = url

    class _Tweet:
        def __init__(self):
            self.media = [_Media(full_url="https://example.com/a.jpg"), _Media(url="https://example.com/b.jpg")]

    urls = source_watcher._extract_media_urls(_Tweet())

    assert urls == ("https://example.com/a.jpg", "https://example.com/b.jpg")


def test_extract_text_from_ocr_result_handles_rapidocr_shape():
    result = (
        [
            ([[0, 0], [1, 1]], "FIRST LINE", 0.99),
            ([[0, 0], [1, 1]], "SECOND LINE", 0.98),
        ],
        0.12,
    )

    assert source_ocr._extract_text_from_ocr_result(result) == "FIRST LINE\nSECOND LINE"


def test_strict_filter_requires_real_codes():
    assert source_watcher._should_forward_post("Converted to Sporty\n5C98NF\n5C99RS") is True
    assert source_watcher._should_forward_post("Converted to Sporty\nNo valid codes here") is False
