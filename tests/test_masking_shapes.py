import base64
import io
import os
import re
import time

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


SLOW_SECONDS = 0.5


def best_time(text, repeats=3):
    spent = []
    for _ in range(repeats):
        began = time.perf_counter()
        view.concealed(text)
        spent.append(time.perf_counter() - began)
    return min(spent)


@pytest.mark.parametrize("text", ["\n" * 16000, " \n" * 16000, "\t\n" * 16000, "\r\n" * 16000, " " * 16000 + "x",
                                  "  \n" * 8000 + "tail"])
def test_blank_and_whitespace_lines_are_concealed_fast(text):
    assert best_time(text) < SLOW_SECONDS


@pytest.mark.parametrize("text", [
    "h:1:d:u:\n" * 1800,
    "h:1:d:u:" + "x" * 16000 + " y",
    ("aB1" * 13 + "\n") * 400,
    "aB1/" * 4000 + " ",
    "machine " * 2000,
    "machine" + " " * 16000 + "x" + " " * 16000,
    "default " * 2000,
    "-----BEGIN PRIVATE KEY-----\n" + "QUJD\n" * 3200,
    "-----BEGIN " * 1450,
    "\"password\":\"" * 1300,
    "\"token\"" + " " * 200 + ":" + " " * 200 + "x" * 16000,
])
def test_the_masking_patterns_stay_linear_on_hostile_input(text):
    assert best_time(text) < SLOW_SECONDS


@pytest.mark.parametrize("text", [
    '{"usage": {"prompt_tokens": 50, "completion_tokens": 20, "total_tokens": 70}}',
    '{"model": "x", "max_tokens": 4096, "temperature": 0.2}',
    '{"tokenizer_class": "LlamaTokenizer", "model_max_length": 4096}',
    '{"tokenizer": "gpt2", "tokenizer_config": "x.json"}',
    '{"password_min_length": 12, "passwordless": true}',
    '{"token": 12345}',
    '{"secret": true, "api_key": null}',
])
def test_json_token_counts_and_non_string_values_stay_readable(text):
    assert view.concealed(text) == text


def test_a_json_secret_string_is_still_masked():
    shown = view.concealed('{"api_key": "abcdef123456", "max_tokens": 4096}')
    assert "abcdef123456" not in shown and '"max_tokens": 4096' in shown


@pytest.mark.parametrize("text", [
    "The default password is set by the installer.",
    "machine learning password reset",
    "enter your password hunter2 now",
    "default password policy",
])
def test_prose_with_the_word_password_is_not_masked(text):
    assert view.concealed(text) == text


@pytest.mark.parametrize("text, secret", [
    ("machine api.example.com login me password hunter2hunter2", "hunter2hunter2"),
    ("machine api.example.com password hunter2hunter2", "hunter2hunter2"),
    ("default login me password hunter2hunter2", "hunter2hunter2"),
    ("machine a\n  login me\n  password hunter2hunter2", "hunter2hunter2"),
])
def test_netrc_structure_still_masks_its_password(text, secret):
    assert secret not in view.concealed(text)


@pytest.mark.parametrize("text", [
    "fe80:0000:0000:0000:0204:61ff:fe9d:f156",
    "2001:0:0:0:0:0:0:1",
    "2001:db8:85a3:8:8a2e:370:7334:1234",
    "db.local:5432:app:drew:abc12",
])
def test_ipv6_addresses_and_short_values_are_not_taken_for_pgpass_lines(text):
    assert view.concealed(text) == text


def test_a_pgpass_line_with_five_fields_is_masked_and_a_wildcard_port_too():
    assert "hunter2hunter2" not in view.concealed("db.example.com:5432:app:me:hunter2hunter2")
    assert "hunter2hunter2" not in view.concealed("*:*:app:me:hunter2hunter2")


def test_a_key_with_no_end_line_hides_only_the_base64_lines_that_follow():
    shown = view.concealed(pem_of("RSA PRIVATE KEY", 64, 600).rsplit("-----END", 1)[0] + "\nBuild finished ok\nnext: 3\n")
    assert "Build finished ok" in shown and "next: 3" in shown and view.MASK in shown
    assert not leaked_body_lines(pem_of("RSA PRIVATE KEY", 64, 600).rsplit("-----END", 1)[0])


def test_code_that_mentions_a_begin_marker_keeps_the_lines_after_it():
    text = 'BEGIN = "-----BEGIN RSA PRIVATE KEY-----"\ndef parse(text):\n    return text.split()\nprint("done")'
    shown = view.concealed(text)
    assert "def parse(text):" in shown and 'print("done")' in shown


def test_a_pgp_private_key_block_is_masked():
    block = pem_of("PGP PRIVATE KEY BLOCK", 64, 800).replace("-----BEGIN PGP PRIVATE KEY BLOCK-----",
                                                              "-----BEGIN PGP PRIVATE KEY BLOCK-----\nVersion: GnuPG v2\n")
    assert not leaked_body_lines(block)
    shown = view.concealed(block + "after\n")
    assert "-----BEGIN PGP PRIVATE KEY BLOCK-----" in shown and shown.endswith("after\n")


def test_a_pgp_public_key_block_is_not_masked():
    text = "-----BEGIN PGP PUBLIC KEY BLOCK-----\nmQENBFabcdefghijklmnop\n-----END PGP PUBLIC KEY BLOCK-----"
    assert view.concealed(text) == text
