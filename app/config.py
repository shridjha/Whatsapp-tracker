import os

SET_BY_HOST = {"BASE_URL": "RENDER_EXTERNAL_URL"}  # Render sets its own address; BASE_URL overrides it


def env(name: str) -> str:
    value = os.environ.get(name) or os.environ.get(SET_BY_HOST.get(name, ""))
    if not value:
        raise RuntimeError(f"Missing environment variable {name} (see .env.example)")
    return value
