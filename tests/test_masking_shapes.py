import base64
import io
import os
import re

import pytest

from arty_cli import agent, cli, models, view

BASE64_BODY = re.compile(r"^[A-Za-z0-9+/=]{8,}$")


def pem_of(label: str, width: int, size: int) -> str:
    encoded = base64.b64encode(os.urandom(size)).decode()
    rows = [encoded[start:start + width] for start in range(0, len(encoded), width)]
    return "\n".join([f"-----BEGIN {label}-----", *rows, f"-----END {label}-----"]) + "\n"


def leaked_body_lines(pem: str) -> list[str]:
    shown = view.concealed(pem)
    body = [line for line in pem.splitlines() if BASE64_BODY.match(line)]
    return [line for line in body if any(part in shown for part in re.split(r"[+/=]", line) if len(part) >= 6)]


@pytest.mark.parametrize("label, width, size", [("RSA PRIVATE KEY", 64, 1190), ("OPENSSH PRIVATE KEY", 70, 400),
                                                ("PRIVATE KEY", 64, 1200), ("EC PRIVATE KEY", 64, 120)])
def test_private_key_bodies_are_masked(label, width, size):
    pem = pem_of(label, width, size)
    assert not leaked_body_lines(pem)
    shown = view.concealed(pem)
    assert f"-----BEGIN {label}-----" in shown and f"-----END {label}-----" in shown and view.MASK in shown


def test_a_private_key_cut_off_before_its_end_line_is_masked_to_the_end():
    pem = pem_of("RSA PRIVATE KEY", 64, 1190).rsplit("-----END", 1)[0]
    assert not leaked_body_lines(pem)


def test_text_after_a_private_key_block_stays_readable():
    shown = view.concealed(pem_of("RSA PRIVATE KEY", 64, 600) + "done copying\n")
    assert shown.endswith("done copying\n")


def test_a_public_key_is_not_masked():
    text = "-----BEGIN PUBLIC KEY-----\nMFwwDQYJKoZIhvcNAQEBBQADSwAwSAJBAL\n-----END PUBLIC KEY-----"
    assert view.concealed(text) == text


@pytest.mark.parametrize("text, secret", [
    ("wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY", "bPxRfiCYEXAMPLEKEY"),
    ("Secret: wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY", "bPxRfiCYEXAMPLEKEY"),
    ("machine api.example.com login me password hunter2hunter2", "hunter2hunter2"),
    ("default login me password hunter2hunter2", "hunter2hunter2"),
    ("db.example.com:5432:app:me:hunter2hunter2", "hunter2hunter2"),
    ('{\n  "password":\n    "hunter2hunter2"\n}', "hunter2hunter2"),
    ('{"client_secret":\n\n\n   "hunter2hunter2", "id": 4}', "hunter2hunter2"),
])
def test_common_secret_shapes_are_masked(text, secret):
    assert secret not in view.concealed(text)


@pytest.mark.parametrize("text", [
    "src/some/long/directory/with/files/names.py",
    "id: 4, name: app, size: 12",
    "localhost:8080:status:ok:fine",
    "the password prompt appeared",
])
def test_ordinary_text_is_not_masked_by_the_new_shapes(text):
    assert view.concealed(text) == text


@pytest.mark.parametrize("text, kept", [
    ("commit 3f9c2a1b7d4e5f60718293a4b5c6d7e8f9012345", "3f9c2a1b7d4e5f60718293a4b5c6d7e8f9012345"),
    ("container 123e4567-e89b-12d3-a456-426614174000 started", "123e4567-e89b-12d3-a456-426614174000"),
    ("e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855  empty.txt",
     "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"),
])
def test_ordinary_ids_in_output_stay_readable(text, kept):
    assert kept in view.concealed(text)


def test_a_uuid_beside_a_secret_keeps_the_uuid_and_masks_the_secret():
    shown = view.concealed("id 123e4567-e89b-12d3-a456-426614174000 token=abcdef123456")
    assert "123e4567-e89b-12d3-a456-426614174000" in shown and "abcdef123456" not in shown


def test_literal_hidden_word_in_output_is_not_turned_into_a_mask():
    assert "[hidden]" in view.concealed("print('[hidden]')")
    assert "[hidden]" in view.concealed("print('[hidden]') token=abcdef123456")


@pytest.mark.parametrize("mark", "‪‫‬‭‮⁦⁧⁨⁩‎‏؜")
def test_bidi_and_format_controls_are_stripped_everywhere_text_is_shown(mark):
    assert mark not in view.readable(f"user{mark}name")
    assert mark not in view.concealed(f"user{mark}name")
    assert mark not in models.one_line(f"arty/{mark}gpj.evil")


def test_a_helper_step_line_is_masked_like_a_main_step_line():
    terminal = cli.Terminal(io.StringIO(), io.StringIO())
    command = {"command": "curl -H 'Authorization: Bearer abc123def456ghi789' https://x.io"}
    agent.show_step(terminal, "run_command", command)
    agent.show_step(agent.Quiet(terminal), "run_command", command)
    main_line, helper_line = [line for line in terminal.err.getvalue().splitlines() if "curl" in line]
    assert "abc123def456ghi789" not in main_line and "abc123def456ghi789" not in helper_line
