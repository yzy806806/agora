"""Edit the on-disk config of a *selected profile*, not the active process config."""
from __future__ import annotations

from copy import deepcopy
import os
from pathlib import Path
import tempfile

try:
    from hermes_yaml import safe_dump, safe_load
except ModuleNotFoundError as exc:  # Older hosts used PyYAML themselves.
    if exc.name != "hermes_yaml":
        raise
    from yaml import safe_dump, safe_load


class ProfileConfigError(ValueError):
    """Safe to show to the operator: never include config values/parser excerpts."""


def read_config(path: Path) -> dict:
    if path.is_symlink():
        raise ProfileConfigError("Refusing to read a symlinked profile config.yaml")
    try:
        obj = safe_load(path.read_text(encoding="utf-8-sig"))
    except OSError:
        raise
    except Exception as exc:
        raise ProfileConfigError("Unable to parse profile config.yaml") from exc
    if obj is None:
        return {}
    if not isinstance(obj, dict):
        raise ProfileConfigError("Profile config.yaml must contain a mapping")
    return obj


def save_config(path: Path, cfg: dict) -> None:
    # Do not edit through a symlink to another profile, expose a copied config,
    # or truncate the good file if serialisation/disk write fails.
    if path.is_symlink():
        raise ProfileConfigError("Refusing to replace a symlinked profile config.yaml")
    tmp = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                         prefix=".agora-config-", delete=False) as out:
            tmp = Path(out.name)
            try:
                safe_dump(cfg, out, sort_keys=False, allow_unicode=True)
            except OSError:
                raise
            except Exception as exc:
                raise ProfileConfigError("Unable to serialize profile config.yaml") from exc
        if read_config(tmp) != cfg:
            raise ProfileConfigError("Profile config.yaml did not round-trip")
        os.replace(tmp, path)
    finally:
        if tmp is not None:
            tmp.unlink(missing_ok=True)


def section(cfg: dict, key: str) -> dict:
    if cfg.get(key) is None:
        cfg[key] = {}
    if not isinstance(cfg[key], dict):
        raise ProfileConfigError(f"Profile section {key!r} is not a mapping")
    return cfg[key]


def configure_worker(path: Path, *, shared_skills: str | None = None,
                     toolsets: list[str] | None = None, model: str | None = None,
                     in_place: bool = True) -> None:
    original = read_config(path)
    cfg = deepcopy(original)
    if in_place:
        section(cfg, "compression")["in_place"] = True
    if shared_skills is not None:
        skills = section(cfg, "skills")
        dirs = skills.setdefault("external_dirs", [])
        if not isinstance(dirs, list):
            raise ProfileConfigError("skills.external_dirs must be a list")
        if shared_skills not in dirs:
            dirs.append(shared_skills)
    if toolsets is not None:
        section(cfg, "platform_toolsets")["cli"] = list(toolsets)
    if model:
        if isinstance(cfg.get("model"), str):  # old scalar form
            cfg["model"] = {}
        section(cfg, "model")["default"] = model
    if cfg != original:
        save_config(path, cfg)
    if read_config(path) != cfg:
        raise ProfileConfigError("Worker configuration did not match after writing")
