"""Dónde vive el estado del orquestador respecto a la raíz del repositorio.

Un producto puede declarar `.agent-team.json` en la raíz de su repo con `{"state": "knowledge"}`
(ruta relativa a esa raíz). Entonces `board.json`, `docs/`, `packets/`, `tickets/`, `specs/`,
`memory/` y `help/` viven bajo esa carpeta y el código sigue en la raíz. Sin el fichero, o sin
`state`, el estado es la propia raíz: el comportamiento histórico no cambia.

Convención: las rutas que se escriben DENTRO de un packet, ficha o tablero (memoria, ficha,
packet, spec, write set) son siempre relativas a la raíz del repo, para que un worker las lea
tal cual desde su worktree. Las herramientas usan `state_root` solo para localizar los ficheros
del orquestador y `repo_root` para el código y los worktrees.
"""

from __future__ import annotations

import json
import pathlib

CONFIG = ".agent-team.json"


def state_dir(repo_root: pathlib.Path) -> str:
    """Subcarpeta de estado declarada ('' si no hay) con `/` final omitido."""
    config = repo_root / CONFIG
    if not config.is_file():
        return ""
    try:
        data = json.loads(config.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise SystemExit(f"'{config}' no es JSON válido")
    raw = data.get("state") if isinstance(data, dict) else None
    if not raw:
        return ""
    if not isinstance(raw, str) or pathlib.PurePath(raw).is_absolute() or ".." in pathlib.PurePath(raw).parts:
        raise SystemExit(f"'{config}': 'state' debe ser una ruta relativa dentro del repo")
    return pathlib.PurePath(raw).as_posix().strip("/").removeprefix("./")


def state_root(repo_root: pathlib.Path) -> pathlib.Path:
    sub = state_dir(repo_root)
    return repo_root / sub if sub else repo_root


def state_prefix(repo_root: pathlib.Path) -> str:
    """Prefijo (con `/`) para escribir una ruta del estado relativa a la raíz del repo."""
    sub = state_dir(repo_root)
    return f"{sub}/" if sub else ""


def strip_state_prefix(repo_root: pathlib.Path, raw: str) -> str:
    """Quita el prefijo de estado de una ruta guardada (tolera `knowledge/specs/x`)."""
    prefix = state_prefix(repo_root)
    return raw[len(prefix):] if prefix and raw.replace("\\", "/").startswith(prefix) else raw


def resolve_state(repo_root: pathlib.Path, raw: str) -> pathlib.Path:
    """Ruta guardada DENTRO de un fichero de estado (tablero, ficha, ticket): relativa al estado."""
    path = pathlib.Path(raw)
    if path.is_absolute():
        return path
    return state_root(repo_root) / strip_state_prefix(repo_root, raw)


def to_repo_path(repo_root: pathlib.Path, raw: str) -> str:
    """Ruta de estado reescrita relativa a la raíz del repo, para que la lea un worker."""
    if pathlib.Path(raw).is_absolute():
        return raw
    return f"{state_prefix(repo_root)}{strip_state_prefix(repo_root, raw)}"


def roots(repo_root: pathlib.Path) -> tuple[pathlib.Path, pathlib.Path]:
    return repo_root, state_root(repo_root)


def find_repo_root(start: pathlib.Path) -> pathlib.Path | None:
    """Sube desde `start` hasta el directorio que declara `.agent-team.json`, si lo hay."""
    start = start.resolve()
    for candidate in (start, *start.parents):
        if (candidate / CONFIG).is_file():
            return candidate
    return None
