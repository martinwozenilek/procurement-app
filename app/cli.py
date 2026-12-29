"""flask user create / list / set-password, flask token create / list / revoke, and flask seed"""

import click
from flask import current_app
from flask.cli import AppGroup
from sqlalchemy import select

from .extensions import db
from .models import User

user_cli = AppGroup("user", help="Manage login users.")


def _get_user(username: str) -> User:
    user = db.session.scalar(select(User).where(User.username == username))
    if user is None:
        raise click.ClickException(f"User '{username}' not found.")
    return user


@user_cli.command("create")
@click.argument("username")
@click.option("--display-name", default="", help="Name shown in the header.")
@click.option(
    "--language",
    type=click.Choice(["de", "en"]),
    default=lambda: current_app.config["BABEL_DEFAULT_LOCALE"],
    show_default="de",
)
@click.password_option(help="Prompted for if not given.")
def create_user(username: str, display_name: str, language: str, password: str) -> None:
    """Create a login user."""
    username = username.strip()
    if db.session.scalar(select(User).where(User.username == username)):
        raise click.ClickException(f"User '{username}' already exists.")
    user = User(username=username, display_name=display_name or username, language=language)
    user.set_password(password)
    db.session.add(user)
    db.session.commit()
    click.echo(f"Created user '{username}'.")


@user_cli.command("list")
def list_users() -> None:
    """List all users."""
    users = db.session.scalars(select(User).order_by(User.username)).all()
    if not users:
        click.echo("No users.")
    for u in users:
        click.echo(f"{u.username}\t{u.display_name}\t{u.language}")


@user_cli.command("set-password")
@click.argument("username")
@click.password_option(help="Prompted for if not given.")
def set_password(username: str, password: str) -> None:
    """Set a new password for a user."""
    user = _get_user(username)
    user.set_password(password)
    db.session.commit()
    click.echo(f"Password for '{username}' updated.")


token_cli = AppGroup("token", help="Manage API tokens.")


@token_cli.command("create")
@click.argument("username")
@click.option("--name", required=True, help="What the token is for, e.g. 'MCP server'.")
def create_token_command(username: str, name: str) -> None:
    """Create an API token for a user. The token is shown only once."""
    from .services.tokens import create_token

    if not name.strip():
        raise click.ClickException("--name must not be empty.")
    row, token = create_token(_get_user(username), name)
    db.session.commit()
    click.echo(f"Created token {row.token_prefix} ('{row.name}') for '{username}'. Store it now, it is not shown again:")
    click.echo(token)


@token_cli.command("list")
@click.option("--user", "username", help="Only this user's tokens.")
def list_tokens(username: str | None) -> None:
    """List API tokens (prefix, user, name, created, last used, revoked)."""
    from .models import ApiToken

    query = select(ApiToken).join(ApiToken.user).order_by(User.username, ApiToken.created_at)
    if username:
        query = query.where(ApiToken.user_id == _get_user(username).id)
    rows = db.session.scalars(query).all()
    if not rows:
        click.echo("No tokens.")
    fmt = lambda d: d.strftime("%Y-%m-%d %H:%M") if d else "-"  # noqa: E731
    for t in rows:
        state = f"revoked {fmt(t.revoked_at)}" if t.revoked_at else "active"
        click.echo(f"{t.token_prefix}\t{t.user.username}\t{t.name}\tcreated {fmt(t.created_at)}"
                   f"\tlast used {fmt(t.last_used_at)}\t{state}")


@token_cli.command("revoke")
@click.argument("prefix")
def revoke_token_command(prefix: str) -> None:
    """Revoke a token by its prefix (see `flask token list`)."""
    from .models import ApiToken
    from .services.tokens import revoke_token

    row = db.session.scalar(select(ApiToken).where(ApiToken.token_prefix == prefix))
    if row is None:
        raise click.ClickException(f"Token '{prefix}' not found.")
    revoke_token(row)
    db.session.commit()
    click.echo(f"Token {prefix} revoked.")


@click.command("seed")
@click.option("--user", "username", help="Set this user as the creator of the sample procurements.")
def seed_command(username: str | None) -> None:
    """Add sample procurements (skips those that already exist)."""
    from .seed import seed

    user_id = _get_user(username).id if username else None
    created, skipped = seed(db.session, current_app.config["REFERENCE_PREFIX"], user_id)
    for ref in created:
        click.echo(f"Created {ref}")
    for ref in skipped:
        click.echo(f"Skipped {ref} (already exists)")
