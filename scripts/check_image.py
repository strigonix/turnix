"""Verify the Turnix image with a disposable MariaDB container."""

import argparse
import os
import secrets
import subprocess
import time


def verify(image: str) -> None:
    """Require the image to apply both Alembic chains and seed the BOE history."""
    network = f"turnix-image-check-{secrets.token_hex(6)}"
    database = f"{network}-db"
    password = secrets.token_hex(24)
    env = os.environ | {
        "MARIADB_ROOT_PASSWORD": secrets.token_hex(24),
        "MARIADB_PASSWORD": password,
        "TURNIX_MIGRATION_DB_PASSWORD": password,
        "MYSQL_PWD": password,
    }

    def docker(
        *args: str, check: bool = True, quiet: bool = False
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["docker", *args], env=env, check=check, text=True, capture_output=quiet
        )

    docker("network", "create", network, quiet=True)
    try:
        docker(
            "run",
            "-d",
            "--name",
            database,
            "--network",
            network,
            "-e",
            "MARIADB_ROOT_PASSWORD",
            "-e",
            "MARIADB_PASSWORD",
            "-e",
            "MARIADB_USER=turnix_check",
            "-e",
            "MARIADB_DATABASE=turnix_image_test",
            "mariadb:11.8",
            quiet=True,
        )
        for _ in range(60):
            health = docker(
                "exec",
                database,
                "healthcheck.sh",
                "--connect",
                "--innodb_initialized",
                check=False,
                quiet=True,
            )
            if health.returncode == 0:
                break
            time.sleep(2)
        else:
            raise SystemExit("The disposable MariaDB did not become ready.")

        docker(
            "run",
            "--rm",
            "--network",
            network,
            "-e",
            f"TURNIX_DB_HOST={database}",
            "-e",
            "TURNIX_MIGRATION_DB_PASSWORD",
            "-e",
            "TURNIX_MIGRATION_DB_USER=turnix_check",
            "-e",
            "TURNIX_DB_NAME=turnix_image_test",
            image,
            "migrate",
        )
        sql = """
            SELECT
                (SELECT COUNT(*) FROM alembic_version),
                (SELECT COUNT(*) FROM alembic_version_boe),
                EXISTS(SELECT 1 FROM boe_publications),
                EXISTS(SELECT 1 FROM tariff_rates)
        """
        result = docker(
            "exec",
            "-e",
            "MYSQL_PWD",
            database,
            "mariadb",
            "--protocol=tcp",
            "-h",
            "127.0.0.1",
            "-u",
            "turnix_check",
            "-N",
            "-B",
            "turnix_image_test",
            "-e",
            sql,
            quiet=True,
        )
        if result.stdout.split() != ["1", "1", "1", "1"]:
            raise SystemExit(
                "The image did not apply both Alembic chains and seed the BOE history."
            )
        print("The image applied both Alembic chains and seeded the BOE history.")
    finally:
        docker("rm", "-fv", database, check=False, quiet=True)
        docker("network", "rm", network, check=False, quiet=True)


def main() -> None:
    """Read the candidate image tag from the command line."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image")
    verify(parser.parse_args().image)


if __name__ == "__main__":
    main()
