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
    '{"secret": true, "api_key": null}',
])
def test_json_token_counts_and_non_string_values_stay_readable(text):
    assert view.concealed(text) == text


def test_a_json_secret_string_is_still_masked():
    shown = view.concealed('{"api_key": "abcdef123456", "max_tokens": 4096}')
    assert "abcdef123456" not in shown and '"max_tokens": 4096' in shown


@pytest.mark.parametrize("text", [
    "enter your password hunter2 now",
    "reset the password from the settings page",
])
def test_prose_with_the_word_password_is_not_masked(text):
    assert view.concealed(text) == text


@pytest.mark.parametrize("text, secret", [
    ("machine h account a password Zq9Xw2LmN4pR7sT1", "Zq9Xw2LmN4pR7sT1"),
    ("machine example.com\n  login drew\n  account acme\n  password s3cr3tpw\n", "s3cr3tpw"),
    ("machine example.com\n    login drew password s3cr3tpw\n", "s3cr3tpw"),
    ("default\n    login drew password s3cr3tpw\n", "s3cr3tpw"),
    ("default\n  password s3cr3tpw", "s3cr3tpw"),
    ("machine example.com login drew password\n    s3cr3tpw\n", "s3cr3tpw"),
    ("default account acme password s3cr3tpw", "s3cr3tpw"),
    ("machine gitbox password letmein", "letmein"),
    ("machine example.com password abc", "abc"),
    ("default password hunter", "hunter"),
])
def test_netrc_passwords_the_receipts_hide_are_hidden_in_the_steps_view_too(text, secret):
    assert secret not in view.concealed(text)


@pytest.mark.parametrize("text", ["The default password is set by the installer.", "default password policy"])
def test_prose_shaped_like_a_netrc_default_line_is_masked_rather_than_risk_a_password(text):
    assert view.MASK in view.concealed(text)


@pytest.mark.parametrize("text, secret", [
    ("machine api.example.com login me password hunter2hunter2", "hunter2hunter2"),
    ("machine api.example.com password hunter2hunter2", "hunter2hunter2"),
    ("default login me password hunter2hunter2", "hunter2hunter2"),
    ("machine a\n  login me\n  password hunter2hunter2", "hunter2hunter2"),
    ("default password hunter2", "hunter2"),
    ("default password hunterhunter", "hunterhunter"),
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


def test_a_key_with_no_end_line_hides_everything_after_its_header_on_a_plain_line():
    shown = view.concealed(pem_of("RSA PRIVATE KEY", 64, 600).rsplit("-----END", 1)[0] + "\nBuild finished ok\n")
    assert "Build finished ok" not in shown and view.MASK in shown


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


def cut_key_shapes():
    pem = pem_of("PRIVATE KEY", 64, 1200).rsplit("-----END", 1)[0]
    header, *rows = pem.splitlines()
    return {
        "escaped-newline": ("\\n".join([header, *rows]), rows),
        "gcp-json": ('{"private_key": "' + "\\n".join([header, *rows]), rows),
        "escaped-crlf": ("\\r\\n".join([header, *rows]), rows),
        "numbered": ("\n".join(f"{number:>6}\t{line}" for number, line in enumerate([header, *rows], 1)), rows),
        "comment-first": ("\n".join([header, "# not a body line", *rows]), rows),
        "same-line": (header + " " + " ".join(rows), rows),
        "plain": ("\n".join([header, *rows]), rows),
    }


@pytest.mark.parametrize("shape", list(cut_key_shapes()))
def test_a_key_cut_before_its_end_line_never_shows_its_body(shape):
    text, rows = cut_key_shapes()[shape]
    shown = view.concealed(text)
    assert rows and not any(part in shown for line in rows for part in re.split(r"[+/=]", line) if len(part) >= 6)


def test_the_steps_view_row_cut_inside_a_one_line_json_key_never_shows_the_body():
    import json
    from arty_cli import tui
    key = pem_of("PRIVATE KEY", 64, 3000)
    step = view.Step("Read sa.json", "read_file", {"path": "sa.json"},
                     "     1\t" + json.dumps({"type": "service_account", "private_key": key, "client_email": "a@b"}))
    browser = tui.StepBrowser([step])
    browser.toggle()
    rows = "\n".join(text for text, _ in browser.window(40))
    body = [line for line in key.splitlines() if BASE64_BODY.match(line)]
    assert body and not any(line[:20] in rows for line in body)


@pytest.mark.parametrize("text", [
    "grep: key.py: re.compile('-----BEGIN PRIVATE KEY-----')",
    'PEM_HEADER = "-----BEGIN RSA PRIVATE KEY-----"',
    "(-----BEGIN PRIVATE KEY-----)",
    "the header -----BEGIN PRIVATE KEY-----",
])
def test_a_key_header_quoted_in_code_or_ending_the_text_stays_readable(text):
    assert view.concealed(text) == text


@pytest.mark.parametrize("text, secret", [
    ('{"password": 83749261}', "83749261"),
    ('{"user": "a", "secret_pin": 4821937}', "4821937"),
    ('{"token": 12345}', "12345"),
    ('{"api_key": -1.5e3}', "1.5"),
    ('{\n  "client_secret" :\n   99887766 }', "99887766"),
])
def test_numeric_values_of_secret_named_keys_are_masked(text, secret):
    assert secret not in view.concealed(text)


@pytest.mark.parametrize("text", [
    '{"max_tokens": 4096, "total_tokens": 70, "prompt_tokens": 50, "completion_tokens": 20}',
    '{"tokenizer_vocab": 32000, "tokens": 120, "token_count": 7, "token_limit": 9000}',
    '{"count": 3, "port": 8080, "ok": true, "secret": true, "api_key": null}',
])
def test_token_counts_and_flags_stay_readable(text):
    assert view.concealed(text) == text


@pytest.mark.parametrize("text, secret", [
    ('{"secret_message": 123456}', "123456"),
    ('{"password_manager_pin": 4821}', "4821"),
    ('{"secret_lens": 99}', "99"),
    ('{"secretMessage": 765432}', "765432"),
    ('{"passwordStage": 31337}', "31337"),
    ('{"api-key-limitless": 271828}', "271828"),
    ('{"token.agenda": 161803}', "161803"),
])
def test_a_readable_word_hidden_inside_a_longer_key_word_does_not_unmask_a_secret_number(text, secret):
    assert secret not in view.concealed(text)


@pytest.mark.parametrize("text", [
    '{"password_min_length": 12, "passwordMaxAge": 90, "token_ttl": 3600, "tokenTTL": 60}',
    '{"secret-size": 32, "api_key.count": 2, "password_expires_in": 30, "tokenExpiry": 5}',
    '{"PASSWORD_MAX_LEN": 64, "secret_limit": 3, "private_key_age": 7, "tokenTTLSeconds": 9}',
])
def test_counts_limits_ttl_and_lengths_named_as_whole_key_words_stay_readable(text):
    assert view.concealed(text) == text


@pytest.mark.parametrize("text", [
    '{"token_usage": 812, "tokenUsage": 640, "token_sizes": 4, "password_lengths": 12}',
    '{"token_limits": 3, "secret_counts": 2, "api_key_sizes": 16, "PASSWORD_LENGTHS": 8}',
])
def test_usage_and_plural_counts_limits_sizes_and_lengths_stay_readable(text):
    assert view.concealed(text) == text


@pytest.mark.parametrize("text, secret", [
    ('{"tokenSeed": 555123}', "555123"),
    ('{"tokenSalt": 902107}', "902107"),
    ('{"tokenSerial": 314159}', "314159"),
    ('{"token_countersign": 271828}', "271828"),
    ('{"token_limitless": 161803}', "161803"),
])
def test_a_token_key_that_only_starts_like_tokens_count_or_limit_has_its_number_masked(text, secret):
    assert secret not in view.concealed(text)


@pytest.mark.parametrize("text", [
    '{"tokens": 120, "MAX_TOKENS": 4096, "prompt_tokens": 50, "max_new_tokens": 256, "tokensPerSecond": 31}',
    '{"token_count": 7, "token_counts": 9, "token_limit": 9000, "tokenTTL": 60, "tokenizer_vocab": 32000}',
])
def test_token_counts_limits_and_ttl_stay_readable_with_the_case_aware_token_rule(text):
    assert view.concealed(text) == text


@pytest.mark.parametrize("text, secret", [
    ('{"TOKENSALT": 902107}', "902107"),
    ('{"TOKENSEED": 555123}', "555123"),
])
def test_an_upper_case_token_key_that_only_starts_like_tokens_has_its_number_masked(text, secret):
    assert secret not in view.concealed(text)


def test_upper_case_token_counts_limits_and_usage_stay_readable():
    text = ('{"MAX_TOKENS": 4096, "TOKENS": 120, "PROMPT_TOKENS": 50, "TOKENS_PER_SECOND": 31, '
            '"TOKEN_LIMITS": 3, "TOKEN_USAGE": 812}')
    assert view.concealed(text) == text


@pytest.mark.parametrize("text, secret", [
    ('{"secret_usage_salt": 731904}', "731904"),
    ('{"api_key_limits_pin": 4821}', "4821"),
    ('{"token_counts_seed": 662817}', "662817"),
    ('{"passwordUsageSalt": 519283}', "519283"),
    ('{"password_count_salt": 384756}', "384756"),
])
def test_a_secret_sounding_word_after_a_readable_word_keeps_the_number_masked(text, secret):
    assert secret not in view.concealed(text)


def test_readable_number_keys_without_a_secret_sounding_word_stay_readable():
    text = ('{"token_usage": 812, "token_count_total": 9, "token_ttl_seconds": 60, "password_length": 12, '
            '"tokenExpiresAt": 1700000000}')
    assert view.concealed(text) == text


@pytest.mark.parametrize("text, secret", [
    ('{"privatekey": 1E9}', "1E9"),
    ('{"privatekey": 4.8e3}', "4.8e3"),
    ('{"privatekey": -2.5E+7, "n": 1}', "2.5E+7"),
    ('{"privatekey": 6e-4}', "6e-4"),
])
def test_a_secret_number_written_with_an_exponent_is_masked(text, secret):
    assert secret not in view.concealed(text)


@pytest.mark.parametrize("text, secret", [
    ("machine localhost password s3cretpass", "s3cretpass"),
    ("machine api.example.com\n  password s3cretpass", "s3cretpass"),
    ("machine api.example.com\n  login drew\n  password s3cretpass", "s3cretpass"),
    ("machine a.b.c login me password s3cretpass", "s3cretpass"),
])
def test_netrc_without_a_dot_or_a_login_line_is_masked(text, secret):
    assert secret not in view.concealed(text)


@pytest.mark.parametrize("text, secret", [
    ("db:5432:app:drew:pa\\:ss\\:word1", "word1"),
    ("db:5432:app:drew:pa\\\\ssword1", "ssword1"),
    ("db\\:x:5432:app\\:y:dr\\:ew:hunter2hunter2", "hunter2hunter2"),
    ("*:65535:*:drew:s3cretpass", "s3cretpass"),
])
def test_pgpass_with_escaped_colons_is_masked(text, secret):
    assert secret not in view.concealed(text)


@pytest.mark.parametrize("text", [
    "2026:12:10:drew:started_ok",
    "12:30:45:worker:finished_fine",
    "host:0:db:user:abcdefgh",
    "host:65536:db:user:abcdefgh",
    "host:80808:db:user:abcdefgh",
    "host:08:db:user:abcdefgh",
])
def test_log_lines_that_look_like_pgpass_are_not_masked(text):
    assert view.concealed(text) == text


@pytest.mark.parametrize("size", [16_000, 100_000])
@pytest.mark.parametrize("text", [
    "machine " + "a." * 8000,
    ("machine " + "a." * 50 + " ") * 150,
    "machine " * 2000 + "x",
    "machine a\n" * 1600,
    "machine a password " * 800,
    "db:5432:a:b:" * 1300,
    "\\:" * 8000,
    "a:1:" + "\\:" * 8000,
    '"token":' + " " * 400 + "1" * 16000 + "x",
    '"password": 1' * 1300,
    "-----BEGIN PRIVATE KEY-----" * 570,
], ids=["dots", "many-dotted", "spaces", "machine-lines", "password-runs", "pgpass-runs", "escapes", "escaped-tail",
        "digits", "number-runs", "headers"])
def test_the_new_patterns_stay_linear_at_16k_and_100k(text, size):
    repeated = (text * (size // len(text) + 1))[:size]
    assert best_time(repeated) < SLOW_SECONDS * (size // 16_000)


def key_rows(size=600):
    return [line for line in pem_of("RSA PRIVATE KEY", 64, size).splitlines() if BASE64_BODY.match(line)]


def quoted_header_without_a_footer_shapes() -> dict[str, tuple[str, list[str]]]:
    header, rows = "-----BEGIN RSA PRIVATE KEY-----", key_rows()
    grep_rows = "".join(f'\nkey.py-{number}-    "{row}",' for number, row in enumerate(rows[:3], start=4))
    return {
        "grep -A3": (f'key.py:3:    "{header}",{grep_rows}', rows[:3]),
        "python list": ('KEY = [\n    "' + header + '",\n' + "".join(f'    "{row}",\n' for row in rows), rows),
        "implicit concatenation": ('KEY = (\n    "' + header + '"\n' + "".join(f'    "{row}"\n' for row in rows), rows),
        "escaped newlines": ('KEY = (\n    "' + header + '\\n"\n' + "".join(f'    "{row}\\n"\n' for row in rows), rows),
        "single quotes": ("KEY = [\n    '" + header + "',\n" + "".join(f"    '{row}',\n" for row in rows), rows),
        "last line cut before its quote": ('KEY = (\n    "' + header + '"\n' + "".join(f'    "{row}"\n' for row in rows[:-1])
                                           + f'    "{rows[-1]}', rows),
        "quote glued after the header": (header + '"\n' + "".join(f'"{row}",\n' for row in rows[:-1]) + f'"{rows[-1]},\n', rows),
    }


@pytest.mark.parametrize("shape", list(quoted_header_without_a_footer_shapes()))
def test_quoted_key_lines_after_a_quoted_header_with_no_footer_are_hidden(shape):
    text, rows = quoted_header_without_a_footer_shapes()[shape]
    shown = view.concealed(text)
    assert rows and not any(part in shown for line in rows for part in re.split(r"[+/=]", line) if len(part) >= 6)
    assert "-----BEGIN RSA PRIVATE KEY-----" in shown and view.MASK in shown


def test_a_list_of_quoted_key_headers_followed_by_code_stays_readable():
    text = ('HEADERS = [\n    "-----BEGIN RSA PRIVATE KEY-----",\n    "-----BEGIN EC PRIVATE KEY-----",\n]\n'
            'names = ["short", "words"]\nprint(len(HEADERS))')
    assert view.concealed(text) == text
