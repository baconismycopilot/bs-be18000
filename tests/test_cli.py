"""Tests for the CLI, with the router mocked via respx (same approach as test_client.py)."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
import respx
from click.testing import CliRunner
from conftest import BASE_URL, HOST

from bs_be18000.cli import cli

BASE_ARGS = ["--host", HOST, "--username", "admin"]


@pytest.fixture(autouse=True)
def _password_env(monkeypatch: pytest.MonkeyPatch) -> None:
    # The CLI takes the password only from the environment or a prompt, never a flag.
    monkeypatch.setenv("BS_BE18000_PASSWORD", "hunter2")


def _mock_login() -> None:
    respx.post(f"{BASE_URL}/get_Nonce.cgi").mock(
        return_value=httpx.Response(200, json={"nonce": "test-nonce"})
    )
    respx.post(f"{BASE_URL}/login_v2.cgi").mock(
        return_value=httpx.Response(200, headers={"set-cookie": "asus_token=abc123; HttpOnly"})
    )
    respx.post(f"{BASE_URL}/Logout.asp").mock(return_value=httpx.Response(200))


@respx.mock
def test_device_info_prints_formatted_fields() -> None:
    _mock_login()
    respx.get(f"{BASE_URL}/appGet.cgi").mock(
        return_value=httpx.Response(
            200, json={"productid": "GS-BE18000", "firmver": "3.0.0.6", "buildno": "102"}
        )
    )

    result = CliRunner().invoke(cli, [*BASE_ARGS, "device", "info"])

    assert result.exit_code == 0, result.output
    assert "product_id: GS-BE18000" in result.output
    assert "firmware_version: 3.0.0.6" in result.output


@respx.mock
def test_device_info_json_flag_prints_json() -> None:
    _mock_login()
    respx.get(f"{BASE_URL}/appGet.cgi").mock(
        return_value=httpx.Response(
            200, json={"productid": "GS-BE18000", "firmver": "", "buildno": ""}
        )
    )

    result = CliRunner().invoke(cli, [*BASE_ARGS, "--json", "device", "info"])

    assert result.exit_code == 0, result.output
    # Warnings go to stderr, so stdout stays valid JSON.
    assert json.loads(result.stdout) == {
        "product_id": "GS-BE18000",
        "firmware_version": "",
        "build_number": "",
    }


@respx.mock
def test_clients_list_prints_table() -> None:
    _mock_login()
    respx.get(f"{BASE_URL}/appGet.cgi").mock(
        return_value=httpx.Response(
            200,
            json={
                "get_clientlist": {
                    "maclist": ["AA:BB:CC:DD:EE:FF"],
                    "AA:BB:CC:DD:EE:FF": {
                        "nickName": "Laptop",
                        "ip": "192.168.1.42",
                        "isOnline": "1",
                    },
                }
            },
        )
    )

    result = CliRunner().invoke(cli, [*BASE_ARGS, "clients", "list"])

    assert result.exit_code == 0, result.output
    assert "Laptop" in result.output
    assert "192.168.1.42" in result.output


@respx.mock
def test_nvram_get_prints_key_value_pairs() -> None:
    _mock_login()
    respx.get(f"{BASE_URL}/appGet.cgi").mock(
        return_value=httpx.Response(200, json={"productid": "GS-BE18000"})
    )

    result = CliRunner().invoke(cli, [*BASE_ARGS, "nvram", "get", "productid"])

    assert result.exit_code == 0, result.output
    assert "productid: GS-BE18000" in result.output


@respx.mock
def test_system_reboot_requires_confirmation() -> None:
    result = CliRunner().invoke(cli, [*BASE_ARGS, "system", "reboot"], input="n\n")

    assert result.exit_code != 0


@respx.mock
def test_system_reboot_with_yes_flag_skips_confirmation() -> None:
    _mock_login()
    route = respx.post(f"{BASE_URL}/applyapp.cgi").mock(return_value=httpx.Response(200, json={}))

    result = CliRunner().invoke(cli, [*BASE_ARGS, "system", "reboot", "--yes"])

    assert result.exit_code == 0, result.output
    assert route.called
    assert "Reboot triggered." in result.output


@respx.mock
def test_authentication_failure_reports_clean_error() -> None:
    respx.post(f"{BASE_URL}/get_Nonce.cgi").mock(
        return_value=httpx.Response(200, json={"nonce": "test-nonce"})
    )
    respx.post(f"{BASE_URL}/login_v2.cgi").mock(return_value=httpx.Response(200, json={}))

    result = CliRunner().invoke(cli, [*BASE_ARGS, "device", "info"])

    assert result.exit_code != 0
    assert "Login failed" in result.output


@respx.mock
def test_port_and_no_ssl_flags_select_base_url() -> None:
    base_url = f"http://{HOST}:8080"
    respx.post(f"{base_url}/get_Nonce.cgi").mock(
        return_value=httpx.Response(200, json={"nonce": "test-nonce"})
    )
    respx.post(f"{base_url}/login_v2.cgi").mock(
        return_value=httpx.Response(200, headers={"set-cookie": "asus_token=abc123; HttpOnly"})
    )
    respx.post(f"{base_url}/Logout.asp").mock(return_value=httpx.Response(200))
    respx.get(f"{base_url}/appGet.cgi").mock(
        return_value=httpx.Response(200, json={"productid": "GS-BE18000"})
    )

    result = CliRunner().invoke(
        cli,
        [*BASE_ARGS, "--no-ssl", "nvram", "get", "productid"],
        env={"BS_BE18000_PORT": "8080"},
    )

    assert result.exit_code == 0, result.output
    assert "productid: GS-BE18000" in result.output


def test_ca_cert_must_exist() -> None:
    result = CliRunner().invoke(
        cli, [*BASE_ARGS, "--ca-cert", "/nonexistent.pem", "device", "info"]
    )

    assert result.exit_code != 0
    assert "/nonexistent.pem" in result.output


@pytest.mark.parametrize("flag", ["--password", "-p", "--verify-ssl", "--no-verify-ssl"])
def test_removed_flags_are_rejected(flag: str) -> None:
    result = CliRunner().invoke(cli, [*BASE_ARGS, flag, "x", "device", "info"])

    assert result.exit_code != 0
    assert "No such option" in result.output


def test_ca_cert_with_no_ssl_fails_cleanly(tmp_path: Path) -> None:
    cert = tmp_path / "cert.pem"
    cert.write_text("not a cert")

    result = CliRunner().invoke(
        cli, [*BASE_ARGS, "--no-ssl", "--ca-cert", str(cert), "device", "info"]
    )

    assert result.exit_code != 0
    assert "require use_ssl" in result.output
    assert result.exception is None or isinstance(result.exception, SystemExit)


def test_bad_ca_cert_fails_cleanly(tmp_path: Path) -> None:
    cert = tmp_path / "cert.pem"
    cert.write_text("not a cert")

    result = CliRunner().invoke(cli, [*BASE_ARGS, "--ca-cert", str(cert), "device", "info"])

    assert result.exit_code != 0
    assert "Cannot load CA certificate" in result.output
    assert isinstance(result.exception, SystemExit)


@respx.mock
def test_unverified_https_prints_warning_to_stderr() -> None:
    _mock_login()
    respx.get(f"{BASE_URL}/appGet.cgi").mock(
        return_value=httpx.Response(200, json={"productid": "GS-BE18000"})
    )

    result = CliRunner().invoke(cli, [*BASE_ARGS, "nvram", "get", "productid"])

    assert result.exit_code == 0, result.output
    assert "certificate not verified" in result.stderr
    assert "certificate not verified" not in result.stdout


@respx.mock
def test_plain_http_prints_warning_to_stderr() -> None:
    base_url = f"http://{HOST}"
    respx.post(f"{base_url}/get_Nonce.cgi").mock(
        return_value=httpx.Response(200, json={"nonce": "test-nonce"})
    )
    respx.post(f"{base_url}/login_v2.cgi").mock(
        return_value=httpx.Response(200, headers={"set-cookie": "asus_token=abc123; HttpOnly"})
    )
    respx.post(f"{base_url}/Logout.asp").mock(return_value=httpx.Response(200))
    respx.get(f"{base_url}/appGet.cgi").mock(return_value=httpx.Response(200, json={}))

    result = CliRunner().invoke(cli, [*BASE_ARGS, "--no-ssl", "nvram", "get", "productid"])

    assert result.exit_code == 0, result.output
    assert "plain HTTP" in result.stderr


@pytest.mark.parametrize("port", ["0", "70000", "abc"])
def test_invalid_port_is_rejected(port: str) -> None:
    result = CliRunner().invoke(cli, [*BASE_ARGS, "-P", port, "device", "info"])

    assert result.exit_code == 2
    assert "--port" in result.output


@pytest.mark.parametrize("pair", ["foo", "=bar"])
def test_service_set_requires_key_value(pair: str) -> None:
    result = CliRunner().invoke(cli, [*BASE_ARGS, "service", "run", "restart_qos", "--set", pair])

    assert result.exit_code == 2
    assert "KEY=VALUE" in result.output


@respx.mock
def test_service_set_cannot_override_rc_service() -> None:
    _mock_login()
    route = respx.post(f"{BASE_URL}/applyapp.cgi").mock(return_value=httpx.Response(200, json={}))

    result = CliRunner().invoke(
        cli, [*BASE_ARGS, "service", "run", "restart_qos", "--set", "rc_service=reboot"]
    )

    assert result.exit_code != 0
    assert "Reserved form fields: rc_service" in result.output
    assert not route.called


@respx.mock
def test_hook_injection_is_rejected() -> None:
    _mock_login()
    route = respx.get(f"{BASE_URL}/appGet.cgi").mock(return_value=httpx.Response(200, json={}))

    result = CliRunner().invoke(cli, [*BASE_ARGS, "nvram", "get", "productid);reboot("])

    assert result.exit_code != 0
    assert "must not contain" in result.output
    assert not route.called
