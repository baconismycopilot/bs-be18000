"""Command-line interface for the router API client, built on click."""

from __future__ import annotations

import dataclasses
import json
import os
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

import click

from bs_be18000.client import RouterClient
from bs_be18000.exceptions import AsusRouterError


@dataclass
class Connection:
    """Everything needed to open a `RouterClient`, resolved once at CLI startup.

    `host`/`username` are left unvalidated here (and the password unprompted) so that `--help`
    works anywhere in the command tree without demanding credentials first. They're only
    required once a command actually needs to talk to the router — see `_router` below.
    """

    host: str | None
    username: str | None
    use_ssl: bool
    port: int | None
    ca_cert: str | None
    as_json: bool


@click.group()
@click.option("-H", "--host", envvar="BS_BE18000_HOST", help="Router hostname or IP.")
@click.option("-u", "--username", envvar="BS_BE18000_USERNAME", help="Router admin username.")
@click.option("--ssl/--no-ssl", "use_ssl", default=True, help="Connect over HTTPS.")
@click.option(
    "-P",
    "--port",
    type=click.IntRange(1, 65535),
    envvar="BS_BE18000_PORT",
    help="Router web port (default: 443 for HTTPS, 80 for HTTP; many routers use 8443).",
)
@click.option(
    "--ca-cert",
    envvar="BS_BE18000_CA_CERT",
    type=click.Path(exists=True, dir_okay=False),
    help="PEM file with the router's certificate (or its root CA) to trust; enables verification.",
)
@click.option("--json", "as_json", is_flag=True, help="Print raw JSON instead of formatted output.")
@click.pass_context
def cli(
    ctx: click.Context,
    host: str | None,
    username: str | None,
    use_ssl: bool,
    port: int | None,
    ca_cert: str | None,
    as_json: bool,
) -> None:
    """Query and control an ASUS ROG Strix GS-BE18000 router.

    The password is read from $BS_BE18000_PASSWORD, or prompted for. It is never accepted as a
    flag, because flags are visible in the process list and shell history.
    """
    ctx.obj = Connection(host, username, use_ssl, port, ca_cert, as_json)


def _require(value: str | None, message: str) -> str:
    if not value:
        raise click.ClickException(message)
    return value


@contextmanager
def _router(ctx: click.Context) -> Iterator[RouterClient]:
    """Open a logged-in `RouterClient`, translating API errors into CLI errors."""
    connection: Connection = ctx.obj
    host = _require(connection.host, "Missing router host: pass --host or set BS_BE18000_HOST.")
    username = _require(
        connection.username,
        "Missing router username: pass --username or set BS_BE18000_USERNAME.",
    )
    password = os.environ.get("BS_BE18000_PASSWORD") or click.prompt("Password", hide_input=True)
    if not connection.use_ssl:
        click.echo(
            "Warning: plain HTTP; login hash and session cookie are sent unencrypted.", err=True
        )
    elif connection.ca_cert is None:
        click.echo(
            "Warning: router TLS certificate not verified; pass --ca-cert to verify.", err=True
        )
    try:
        with RouterClient(
            host,
            username,
            password,
            use_ssl=connection.use_ssl,
            ca_cert=connection.ca_cert,
            port=connection.port,
        ) as router:
            yield router
    except AsusRouterError as exc:
        raise click.ClickException(str(exc)) from exc


def _print_fields(obj: Any) -> None:
    for field in dataclasses.fields(obj):
        click.echo(f"{field.name}: {getattr(obj, field.name)}")


def _print_json(data: Any) -> None:
    click.echo(json.dumps(_to_jsonable(data), indent=2))


def _to_jsonable(value: Any) -> Any:
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return dataclasses.asdict(value)
    if isinstance(value, list):
        return [_to_jsonable(item) for item in value]
    return value


def _print_table(rows: list[dict[str, str]]) -> None:
    if not rows:
        click.echo("(none)")
        return
    columns = list(rows[0].keys())
    widths = {column: max(len(column), *(len(row[column]) for row in rows)) for column in columns}
    click.echo("  ".join(column.ljust(widths[column]) for column in columns))
    click.echo("  ".join("-" * widths[column] for column in columns))
    for row in rows:
        click.echo("  ".join(row[column].ljust(widths[column]) for column in columns))


# -- device --------------------------------------------------------------------


@cli.group()
def device() -> None:
    """Device identity."""


@device.command("info")
@click.pass_context
def device_info(ctx: click.Context) -> None:
    """Show product ID and firmware version."""
    with _router(ctx) as router:
        info = router.get_device_info()
    _print_json(info) if ctx.obj.as_json else _print_fields(info)


# -- wan -------------------------------------------------------------------------


@cli.group()
def wan() -> None:
    """WAN (internet) connection."""


@wan.command("status")
@click.pass_context
def wan_status(ctx: click.Context) -> None:
    """Show WAN connection state, IP, gateway, and DNS."""
    with _router(ctx) as router:
        status = router.get_wan_status()
    _print_json(status) if ctx.obj.as_json else _print_fields(status)


# -- clients -----------------------------------------------------------------------


@cli.group()
def clients() -> None:
    """Devices connected to the router."""


@clients.command("list")
@click.pass_context
def clients_list(ctx: click.Context) -> None:
    """List devices currently connected to the router."""
    with _router(ctx) as router:
        devices = router.get_clients()
    if ctx.obj.as_json:
        _print_json(devices)
        return
    _print_table(
        [
            {
                "mac_address": device.mac_address,
                "name": device.name,
                "ip_address": device.ip_address,
                "online": "yes" if device.is_online else "no",
            }
            for device in devices
        ]
    )


# -- nvram -------------------------------------------------------------------------


@cli.group()
def nvram() -> None:
    """Raw NVRAM access."""


@nvram.command("get")
@click.argument("keys", nargs=-1, required=True)
@click.pass_context
def nvram_get(ctx: click.Context, keys: tuple[str, ...]) -> None:
    """Fetch one or more raw NVRAM values by name."""
    with _router(ctx) as router:
        values = router.get_nvram(*keys)
    if ctx.obj.as_json:
        _print_json(values)
        return
    for key, value in values.items():
        click.echo(f"{key}: {value}")


# -- hook (escape hatch) ------------------------------------------------------------


@cli.group()
def hook() -> None:
    """Raw hook queries — an escape hatch for anything not wrapped above."""


@hook.command("run")
@click.argument("calls", nargs=-1, required=True)
@click.pass_context
def hook_run(ctx: click.Context, calls: tuple[str, ...]) -> None:
    """Run one or more raw hook calls, e.g. 'nvram_get=productid' 'nvram_get=firmver'."""
    hooks = [_parse_hook_call(call) for call in calls]
    with _router(ctx) as router:
        result = router.query_hooks(hooks)
    _print_json(result)


def _parse_hook_call(call: str) -> tuple[str, str]:
    name, _, args = call.partition("=")
    if not name:
        raise click.BadParameter(f"missing function name in {call!r}", param_hint="CALLS")
    return name, args


# -- service (escape hatch) ---------------------------------------------------------


@cli.group()
def service() -> None:
    """Raw rc_service actions — an escape hatch for anything not wrapped above."""


@service.command("run")
@click.argument("name")
@click.option(
    "--set",
    "extra_pairs",
    multiple=True,
    metavar="KEY=VALUE",
    help="Extra form fields to send alongside the service call.",
)
@click.pass_context
def service_run(ctx: click.Context, name: str, extra_pairs: tuple[str, ...]) -> None:
    """Trigger an rc_service action by name, e.g. 'restart_qos'."""
    extra: dict[str, str] = {}
    for pair in extra_pairs:
        key, sep, value = pair.partition("=")
        if not sep or not key:
            raise click.BadParameter(f"expected KEY=VALUE, got {pair!r}", param_hint="--set")
        extra[key] = value
    with _router(ctx) as router:
        result = router.run_service(name, **extra)
    _print_json(result)


# -- system ------------------------------------------------------------------------


@cli.group()
def system() -> None:
    """Whole-device actions."""


@system.command("reboot")
@click.option("--yes", "-y", is_flag=True, help="Skip the confirmation prompt.")
@click.pass_context
def system_reboot(ctx: click.Context, yes: bool) -> None:
    """Reboot the router."""
    if not yes:
        click.confirm("Reboot the router now?", abort=True)
    with _router(ctx) as router:
        router.reboot()
    click.echo("Reboot triggered.")


@system.command("restart-wireless")
@click.pass_context
def system_restart_wireless(ctx: click.Context) -> None:
    """Restart the wireless radios."""
    with _router(ctx) as router:
        router.restart_wireless()
    click.echo("Wireless restart triggered.")
