import pytest

from app.security import (
    generate_api_key,
    hash_api_key,
    signature_header,
    validate_target_url,
    verify_signature,
)

BODY = b'{"id":"evt_1"}'


def test_signature_roundtrip():
    h = signature_header("whsec_x" * 4, BODY, timestamp=1000)
    assert verify_signature("whsec_x" * 4, h, BODY, now=1000)


def test_signature_rejects_tampered_body():
    h = signature_header("whsec_s", BODY, timestamp=1000)
    assert not verify_signature("whsec_s", h, b'{"id":"evt_2"}', now=1000)


def test_signature_rejects_wrong_secret():
    h = signature_header("whsec_a", BODY, timestamp=1000)
    assert not verify_signature("whsec_b", h, BODY, now=1000)


def test_signature_rejects_old_timestamp_replay():
    h = signature_header("whsec_s", BODY, timestamp=1000)
    assert not verify_signature("whsec_s", h, BODY, tolerance=300, now=1000 + 301)
    assert verify_signature("whsec_s", h, BODY, tolerance=300, now=1000 + 299)


@pytest.mark.parametrize("header", ["", "garbage", "t=abc,v1=ff", "v1=ff"])
def test_signature_rejects_malformed_header(header):
    assert not verify_signature("whsec_s", header, BODY)


def test_api_key_hash_is_stable_and_not_plaintext():
    key = generate_api_key()
    assert key.startswith("whk_")
    assert hash_api_key(key) == hash_api_key(key) != key


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1/x",
        "http://10.0.0.5/x",
        "http://169.254.169.254/latest/meta-data",
        "http://[::1]/x",
        "http://localhost/x",
        "ftp://example.com",
        "http://user:pw@8.8.8.8/",
        "not a url",
    ],
)
def test_ssrf_guard_blocks(url):
    with pytest.raises(ValueError):
        validate_target_url(url, allow_private=False)


def test_ssrf_guard_allows_public_ip_and_private_when_enabled():
    validate_target_url("https://8.8.8.8/hook", allow_private=False)
    validate_target_url("http://10.0.0.5/x", allow_private=True)
