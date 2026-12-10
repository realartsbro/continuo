"""A model file per role in an H3 Video submit (lane l130-video item 5; MOD-059 second part, MOD-021).

``args.files`` is ``{role: file}`` with the roles of the target's model table (generation/model_choice.roles: the
manifest's ``models`` block, e.g. diffusion_model, text_encoder, video_vae, audio_vae, turbo_lora, control_patch).
This module holds the shape rule only (no files, no engine): the submit route checks each file against its role
(model_choice.check: fits / unchecked go on, does_not_fit is refused with the reason before the ledger), writes it at
the role's loader (model_choice.apply) and records it on the take. The H3 hybrid model
(minimax_h3_hybrid_fl2va_ref2va_b25-49-int8, the artist's RC2 node 1361) is one diffusion_model file among others.

No package imports: loaded by path next to its consumers.
"""

from __future__ import annotations

import re
from typing import Any, Mapping

KEY = "files"
MAX_ROLES = 12
MAX_NAME = 400
_ROLE = re.compile(r"^[a-z0-9_]{1,64}$")
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


class H3FilesError(ValueError):
    reason_code = "invalid_request"


def normalize(value: Any, *, turbo: bool = True) -> dict[str, str]:
    """The ``files`` choice as ``{role: file}``; refuses a bad shape with the fact."""
    if not isinstance(value, Mapping) or not value:
        raise H3FilesError("files must name at least one role and its file, e.g. {\"diffusion_model\": \"<file>\"}")
    if len(value) > MAX_ROLES:
        raise H3FilesError(f"files names at most {MAX_ROLES} roles")
    out: dict[str, str] = {}
    for role, name in value.items():
        if type(role) is not str or not _ROLE.fullmatch(role):
            raise H3FilesError("a files role is a lowercase role name such as diffusion_model")
        if type(name) is not str or not name.strip() or len(name) > MAX_NAME or _CONTROL.search(name) or ".." in name.replace("\\", "/").split("/"):
            raise H3FilesError(f"files.{role} is not a model file name")
        out[role] = name
    if "turbo_lora" in out and not turbo:
        raise H3FilesError("files.turbo_lora needs turbo on (turbo off sends no turbo LoRA)")
    return out


__all__ = ["H3FilesError", "KEY", "MAX_ROLES", "normalize"]
