"""Every sampler and scheduler the installed ComfyUI offers, for every H3 mode with a sampler (lane l130-video item 2).

VID-005 / VID-008 / GEM-224: the artist's RC2 graph picks from KSamplerSelect / BasicScheduler's full lists (er_sde /
beta there; res_multistep, Shark's RES4LYF names elsewhere). Stored list: ComfyUI 0.45.0 ``/object_info`` of
``KSamplerSelect.sampler_name`` (64) and ``BasicScheduler.scheduler`` (11) on the artist's machine (with
RES4LYF installed: it adds the res_* / deis_* / rk names and the beta57 / bong_tangent schedulers). The Frames,
References and Continuation targets accept any stored name; a name outside the pinned three / two of 1.2.6 is checked
against the live engine before the ledger (``live_problem``), so a ComfyUI without RES4LYF refuses its names in words.

No package imports: loaded by path next to its consumers.
"""

from __future__ import annotations

from typing import Any, Mapping

SOURCE = "ComfyUI 0.45.0 /object_info KSamplerSelect.sampler_name, BasicScheduler.scheduler (2026-12-09)"
SAMPLERS = (
    "euler", "euler_cfg_pp", "euler_ancestral", "euler_ancestral_cfg_pp", "heun", "heunpp2", "exp_heun_2_x0",
    "exp_heun_2_x0_sde", "dpm_2", "dpm_2_ancestral", "lms", "dpm_fast", "dpm_adaptive", "dpmpp_2s_ancestral",
    "dpmpp_2s_ancestral_cfg_pp", "dpmpp_sde", "dpmpp_sde_gpu", "dpmpp_2m", "dpmpp_2m_cfg_pp", "dpmpp_2m_sde",
    "dpmpp_2m_sde_gpu", "dpmpp_2m_sde_heun", "dpmpp_2m_sde_heun_gpu", "dpmpp_3m_sde", "dpmpp_3m_sde_gpu", "ddpm", "lcm",
    "ipndm", "ipndm_v", "deis", "cfgpp_ud10_ab", "res_multistep", "res_multistep_cfg_pp", "res_multistep_ancestral",
    "res_multistep_ancestral_cfg_pp", "gradient_estimation", "gradient_estimation_cfg_pp", "er_sde", "seeds_2", "seeds_3",
    "sa_solver", "sa_solver_pece", "ddim", "uni_pc", "uni_pc_bh2", "legacy_rk", "rk", "rk_beta", "deis_3m_ode",
    "deis_2m_ode", "deis_3m", "deis_2m", "res_6s_ode", "res_5s_ode", "res_3s_ode", "res_2s_ode", "res_3m_ode",
    "res_2m_ode", "res_6s", "res_5s", "res_3s", "res_2s", "res_3m", "res_2m",
)
SCHEDULERS = ("simple", "sgm_uniform", "karras", "exponential", "ddim_uniform", "beta", "normal", "linear_quadratic",
              "kl_optimal", "beta57", "bong_tangent")
# The names 1.2.6 offered (checked by its tests without a live engine); every other name is checked live at submit.
PINNED_SAMPLERS = ("er_sde", "res_multistep", "euler")
PINNED_SCHEDULERS = ("beta", "simple")


def ordered(first: tuple[str, ...], names: tuple[str, ...] = SAMPLERS) -> tuple[str, ...]:
    """``names`` with ``first`` in front (the catalog default stays the first option)."""
    return tuple(first) + tuple(n for n in names if n not in first)


def _options(spec: Any) -> list[str]:
    if isinstance(spec, (list, tuple)) and spec:
        if isinstance(spec[0], (list, tuple)):
            return [str(o) for o in spec[0]]
        if len(spec) > 1 and isinstance(spec[1], Mapping) and isinstance(spec[1].get("options"), (list, tuple)):
            return [str(o) for o in spec[1]["options"]]
    return []


def live_lists(info: Mapping[str, Any] | None) -> dict[str, list[str] | None]:
    """The live sampler / scheduler names (None where the engine did not answer the class)."""
    out: dict[str, list[str] | None] = {"samplers": None, "schedulers": None}
    for key, class_type, field in (("samplers", "KSamplerSelect", "sampler_name"), ("schedulers", "BasicScheduler", "scheduler")):
        node = info.get(class_type) if isinstance(info, Mapping) else None
        if isinstance(node, Mapping):
            inputs = node.get("input") or {}
            out[key] = _options((inputs.get("required") or {}).get(field))
    return out


def needs_live_check(sampler: Any, scheduler: Any) -> bool:
    return sampler not in PINNED_SAMPLERS or scheduler not in PINNED_SCHEDULERS


def live_problem(sampler: str, scheduler: str, info: Mapping[str, Any] | None) -> str | None:
    """None when the live engine offers both names, else the fact in words."""
    lists = live_lists(info)
    if sampler not in PINNED_SAMPLERS and (lists["samplers"] is None or sampler not in lists["samplers"]):
        return f"The engine's KSamplerSelect does not offer the sampler {sampler}"
    if scheduler not in PINNED_SCHEDULERS and (lists["schedulers"] is None or scheduler not in lists["schedulers"]):
        return f"The engine's BasicScheduler does not offer the scheduler {scheduler}"
    return None


__all__ = ["PINNED_SAMPLERS", "PINNED_SCHEDULERS", "SAMPLERS", "SCHEDULERS", "SOURCE", "live_lists", "live_problem",
           "needs_live_check", "ordered"]
