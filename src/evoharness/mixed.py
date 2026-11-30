"""Model list for the 'mixed' preset: three solvers on different models, judged by a fourth.

A committee that runs every agent on one model shares one set of blind spots.
The list lives outside the repo (a flag or a user config file) and names API-key
environment variables, never keys.
"""
from __future__ import annotations

import json
import os
import re
from collections.abc import Mapping
from math import isfinite
from pathlib import Path
from typing import Any

_ENV_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
ALLOWED_FIELDS = {"name", "api_base", "api_key_env", "price_in", "price_out", "num_ctx", "think"}
HOW_TO = ("the mixed preset needs four models (three solvers, then the judge): pass "
          "--models a,b,c,judge or --models-file PATH, set EVOHARNESS_MODELS_FILE, or create "
          "~/.config/evoharness/models.json with {\"mixed\": [...]}")


def _entry(k: int, raw: Any) -> dict[str, Any]:
    if isinstance(raw, str):
        raw = {"name": raw}
    if not isinstance(raw, dict):
        raise ValueError(f"mixed model {k}: expected a provider/model string or an object with 'name'")
    if "api_key" in raw:
        raise ValueError(f"mixed model {k}: raw keys are not accepted; put the NAME of an environment "
                         "variable in 'api_key_env'")
    if set(raw) - ALLOWED_FIELDS:  # field names are not echoed: they come from the user's file
        raise ValueError(f"mixed model {k}: unknown field; allowed fields are {', '.join(sorted(ALLOWED_FIELDS))}")
    name = raw.get("name")
    if not isinstance(name, str) or not name.strip():
        raise ValueError(f"mixed model {k}: 'name' must be a provider/model string")
    out: dict[str, Any] = {"name": name.strip()}
    for key in ("api_base", "api_key_env"):
        value = raw.get(key)
        if value is not None:
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"mixed model {k}: '{key}' must be a non-empty string")
            out[key] = value.strip()
    if "api_key_env" in out and not _ENV_NAME.fullmatch(out["api_key_env"]):
        # Not echoed: the usual mistake here is pasting the key itself.
        raise ValueError(f"mixed model {k}: 'api_key_env' must be the NAME of an environment variable "
                         "(letters, digits, underscore), not a key")
    for key in ("price_in", "price_out"):
        value = raw.get(key)
        if value is not None:
            try:
                valid_price = (not isinstance(value, bool) and isinstance(value, (int, float))
                               and isfinite(value) and value >= 0)
            except OverflowError:
                valid_price = False
            if not valid_price:
                raise ValueError(f"mixed model {k}: '{key}' must be a finite, nonnegative number")
            out[key] = float(value)
    for key in ("num_ctx", "think"):
        if key not in raw:
            continue
        value = raw[key]
        if key == "num_ctx":
            ok = isinstance(value, int) and not isinstance(value, bool) and value > 0
            what = "a positive integer"
        else:
            ok = isinstance(value, bool)
            what = "true or false"
        if not ok:
            raise ValueError(f"mixed model {k}: '{key}' must be {what}")
        if not out["name"].startswith("ollama_chat/"):
            raise ValueError(f"mixed model {k}: '{key}' only applies to ollama_chat/ models")
        out[key] = value
    return out


def _identity(model: dict[str, Any]) -> str:
    """Compare names ignoring case, treating a leading ollama_chat/ as ollama/."""
    name = model["name"].lower()
    if name.startswith("ollama_chat/"):
        name = "ollama/" + name[len("ollama_chat/"):]
    return name


def validate_mixed(entries: Any, env: Mapping[str, str]) -> list[dict[str, Any]]:
    """Check a mixed model list and return it normalized. Raises ValueError before any request is made.

    Two entries with the same name are the same model, whatever endpoint they use;
    give genuinely different models different names. Other aliases for the same weights
    are not detected, apart from the ollama_chat/ and ollama/ prefixes.
    """
    if not isinstance(entries, list) or len(entries) != 4:
        raise ValueError("the mixed preset needs exactly four models: three solvers, then the judge")
    models = [_entry(k, raw) for k, raw in enumerate(entries)]
    identity = [_identity(m) for m in models]
    solvers, judge = identity[:3], identity[3]
    if len(set(solvers)) < 3:
        raise ValueError("the mixed preset needs three different solver models")
    if judge in solvers:
        raise ValueError("the mixed preset's judge (the fourth model) must not be one of the solvers")
    for k, m in enumerate(models):
        var = m.get("api_key_env")
        if var is not None and not env.get(var):
            raise ValueError(f"mixed model {k}: the environment variable named in 'api_key_env' is not set")
    return models


def _from_file(path: Path) -> Any:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ValueError(f"cannot read models file {path}: {exc.strerror or type(exc).__name__}") from None
    try:
        data = json.loads(text)
    except ValueError:
        raise ValueError(f"models file {path} is not valid JSON") from None  # never echo file contents
    if not isinstance(data, dict) or not isinstance(data.get("mixed"), list):
        raise ValueError(f"models file {path} needs a 'mixed' list of four models")
    return data["mixed"]


def resolve_mixed_models(*, models: str | None = None, models_file: str | None = None,
                         env: Mapping[str, str] | None = None, home: Path | None = None) -> list[dict[str, Any]]:
    """Find and validate the four models.

    ``models`` (comma-separated names) or ``models_file``, not both; otherwise
    ``$EVOHARNESS_MODELS_FILE``, then ``~/.config/evoharness/models.json``.
    """
    env = os.environ if env is None else env
    if models is not None and models_file is not None:
        raise ValueError("pass --models or --models-file, not both")
    if models is not None:
        source: Any = [name.strip() for name in models.split(",")]
        if not all(source):
            raise ValueError("--models has an empty name; give exactly four, separated by commas")
    elif models_file is not None:
        if not models_file.strip():
            raise ValueError("--models-file needs a path")
        source = _from_file(Path(models_file).expanduser())
    elif env.get("EVOHARNESS_MODELS_FILE"):
        source = _from_file(Path(env["EVOHARNESS_MODELS_FILE"]).expanduser())
    else:
        default = (Path.home() if home is None else Path(home)) / ".config" / "evoharness" / "models.json"
        if not default.is_file():
            raise ValueError(HOW_TO)
        source = _from_file(default)
    return validate_mixed(source, env)
