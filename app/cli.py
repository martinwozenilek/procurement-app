"""flask user create / list / set-password, and flask seed"""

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
