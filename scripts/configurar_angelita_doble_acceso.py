"""Configura HTTP loopback + HTTPS público sin mostrar ni reemplazar secretos."""

import argparse
import os
import shutil
import stat
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--public-url", required=True)
    args = parser.parse_args()

    public_url = args.public_url.strip().rstrip("/")
    parsed = urlparse(public_url)
    if (parsed.scheme != "https" or not parsed.hostname or parsed.username
            or parsed.password or parsed.path or parsed.query or parsed.fragment):
        parser.error("--public-url debe ser solo un dominio HTTPS, sin ruta ni credenciales")

    env_path = Path(__file__).resolve().parents[1] / ".env"
    if not env_path.is_file():
        parser.error(f"No existe {env_path}")

    source = env_path.read_text(encoding="utf-8")
    lines = source.splitlines()
    current = {}
    for line in lines:
        if "=" in line and not line.lstrip().startswith("#"):
            key, value = line.split("=", 1)
            current[key.strip()] = value.strip()

    hosts = [h.strip() for h in current.get("ALLOWED_HOSTS", "").split(",") if h.strip()]
    if "*" in hosts:
        parser.error("ALLOWED_HOSTS contiene '*'; corregilo manualmente antes de continuar")
    hosts = list(dict.fromkeys([*hosts, "localhost", "127.0.0.1", parsed.hostname]))

    changes = {
        "DEBUG": "False",
        "SYNAP_LOCAL_HTTP": "False",
        "SYNAP_LOOPBACK_HTTP": "True",
        "SYNAP_BIND_ADDRESS": "127.0.0.1",
        "ALLOWED_HOSTS": ",".join(hosts),
        "SITE_URL": public_url,
    }
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup = env_path.with_name(f".env.before-dual-access-{stamp}")
    shutil.copy2(env_path, backup)

    kept = [
        line for line in lines
        if not ("=" in line and not line.lstrip().startswith("#")
                and line.split("=", 1)[0].strip() in changes)
    ]
    updated = "\n".join([*kept, "", "# Angelita: HTTP solo en loopback y HTTPS público", *(
        f"{key}={value}" for key, value in changes.items()
    )]) + "\n"
    temp = env_path.with_name(".env.synap-dual-access.tmp")
    try:
        temp.write_text(updated, encoding="utf-8")
        os.chmod(temp, stat.S_IMODE(env_path.stat().st_mode))
        os.replace(temp, env_path)
    finally:
        temp.unlink(missing_ok=True)

    print(f"Copia de .env: {backup}")
    print("Configurados: loopback HTTP, bind 127.0.0.1 y HTTPS público en " + public_url)
    print("No se mostraron ni modificaron las claves de .env.")


if __name__ == "__main__":
    main()
