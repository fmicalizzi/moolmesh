"""hub.tmux.redact: one test per credential pattern plus normal text."""
from hub.tmux.redact import REDACTED, redact


def test_sk_key():
    out = redact("key sk-AbCdEf0123456789_-XYZ here")
    assert REDACTED in out and "AbCdEf0123456789" not in out


def test_github_tokens():
    for token in ("ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2",
                  "github_pat_" + "A1b2C3d4E5f6G7h8I9j0K1l2"):
        out = redact(f"token={token} done")
        assert REDACTED in out and token not in out


def test_slack_token():
    token = "xoxb-1234567890-abcdef"
    out = redact(f"slack {token}!")
    assert REDACTED in out and token not in out


def test_aws_access_key():
    token = "AKIAIOSFODNN7EXAMPLE"
    out = redact(f"aws {token} end")
    assert REDACTED in out and token not in out


def test_bearer_keeps_the_word():
    out = redact("Authorization: Bearer abcdefgh12345678")
    assert out == f"Authorization: Bearer {REDACTED}"


def test_jwt():
    token = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abcdefghijklmnopqrstuv"
    out = redact(f"jwt {token} ok")
    assert REDACTED in out and token not in out


def test_private_key_block_with_end():
    text = ("before\n-----BEGIN OPENSSH PRIVATE KEY-----\nAAABBBCCC\naGVsbG8=\n"
            "-----END OPENSSH PRIVATE KEY-----\nafter")
    out = redact(text)
    assert "AAABBBCCC" not in out and "aGVsbG8=" not in out
    assert out.startswith("before\n") and out.endswith("\nafter")


def test_private_key_block_without_end_goes_to_the_end():
    text = "before\n-----BEGIN RSA PRIVATE KEY-----\nAAABBBCCC\nmore secret\n"
    out = redact(text)
    assert "AAABBBCCC" not in out and "more secret" not in out
    assert out.startswith("before\n")


def test_env_lines_keep_the_name():
    out = redact('API_KEY=supersecret\nexport DB_PASSWORD="my pass"\nmy_token: abcdef\n')
    assert out == (f"API_KEY={REDACTED}\n"
                   f"export DB_PASSWORD={REDACTED}\n"
                   f"my_token: {REDACTED}\n")


def test_hex_and_base64_strings():
    hexed = "0123456789abcdef0123456789abcdef"
    b64 = "QWxhZGRpbjpvcGVuIHNlc2FtZQ1234567890=="
    out = redact(f"h {hexed} b {b64} end")
    assert hexed not in out and b64 not in out
    assert out == f"h {REDACTED} b {REDACTED} end"


def test_normal_text_is_unchanged():
    text = ("/Users/u/work/reference-clones/widget-services/src/app.py\n"
            "git status && pytest -q tests/test_foo.py\n"
            "2026-12-23 08:30:15 ERROR error en línea 12\n"
            "Claude corre la suite de tests de moolmesh")
    assert redact(text) == text


def test_env_secret_assignment_mid_line_is_redacted():
    secret = "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY"
    out = redact(f"usa AWS_SECRET_ACCESS_KEY={secret} ahora")
    assert secret not in out and REDACTED in out
    assert out.startswith("usa AWS_SECRET_ACCESS_KEY=")
