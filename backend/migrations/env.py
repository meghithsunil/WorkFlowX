"""Alembic environment using shared metadata and supplied or app connections."""

from logging.config import fileConfig

from alembic import context

from app.database.base import Base
from app.database.types import UTCDateTime
import app.models  # noqa: F401 - register all shared metadata

target_metadata = Base.metadata


def render_item(type_: str, obj: object, autogenerate_context: object) -> str | bool:
    """Render the Python UTC adapter as its underlying database datetime type."""
    if type_ == "type" and isinstance(obj, UTCDateTime):
        return "sa.DateTime()"
    return False


def _configure_connection(connection) -> None:
    """Run migrations over an existing connection owned by the caller."""
    configure_options = {}
    if connection.dialect.name == "mysql":
        # MySQL dialect initialization may have cached default_schema_name=None
        # because an isolated harness first connects without selecting a DB.
        # Resolve the session's current schema explicitly for Alembic's version
        # table reflection and DDL.
        selected_schema = connection.exec_driver_sql(
            "SELECT DATABASE()"
        ).scalar_one_or_none()
        if not selected_schema:
            raise RuntimeError(
                "Alembic requires a selected MySQL database for online migrations."
            )
        configure_options["version_table_schema"] = selected_schema

    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        compare_type=True,
        render_item=render_item,
        **configure_options,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_offline() -> None:
    """Configure migration SQL generation without opening a connection."""
    # Import lazily. Privileged online migrations use the supplied connection
    # path and do not load the application's DATABASE_URL.
    from app.database.connection import engine

    context.configure(
        url=engine.url.render_as_string(hide_password=True),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
        render_item=render_item,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Use Config.attributes['connection'] or the existing app-engine fallback."""
    supplied_connection = context.config.attributes.get("connection")
    if supplied_connection is not None:
        _configure_connection(supplied_connection)
        return

    # Ordinary local migrations preserve their existing application settings.
    from app.database.connection import engine

    with engine.connect() as connection:
        _configure_connection(connection)


def run_migrations() -> None:
    """Alembic environment entry point."""
    config = context.config
    if config.config_file_name is not None:
        fileConfig(config.config_file_name)
    if context.is_offline_mode():
        run_migrations_offline()
    else:
        run_migrations_online()


run_migrations()
