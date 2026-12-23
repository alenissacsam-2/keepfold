"""Adapter to `keepfold.localllm`: Ollama's and LM Studio's state for the Status board and
Setup. Every call is guarded, so a missing runner shows as "not available"."""

from __future__ import annotations

import json
import logging

from . import cache, facts

log = logging.getLogger(__name__)

__all__ = [
    "llm_settings",
    "ollama_models",
    "lms_path",
    "_lms_state",
    "llm",
    "lms_models",
]


# ---- local model (adapter to keepfold.localllm) -----------------------------------------------


def llm_settings() -> dict:
    """The `localllm` section of the config, or an empty dict."""
    c = facts.config().get("localllm")
    return c if isinstance(c, dict) else {}


def ollama_models() -> list[str] | None:
    """Ollama's local model names (cloud ones left out), or None when it does not answer."""
    try:
        from keepfold import localllm

        data = localllm._request("http://127.0.0.1:11434/api/tags", None, 0.5)
        names = [r.get("name") for r in data.get("models", []) if isinstance(r, dict)]
        return [n for n in names if isinstance(n, str) and not localllm._cloud(n)]
    except OSError, ValueError:  # not running (refused, timeout) or not JSON
        return None
    except Exception:  # noqa: BLE001  (a bug: logged, still "not available")
        log.exception("Ollama check failed")
        return None


def lms_path() -> str | None:
    """The `lms` program's path, or None when LM Studio is not installed."""
    try:
        from keepfold import localllm

        exe = localllm._lms_exe(llm_settings())
        return str(exe) if exe else None
    except OSError:
        return None
    except Exception:  # noqa: BLE001
        log.exception("lms lookup failed")
        return None


def _lms_state() -> dict:
    """LM Studio's server port, loaded models and localllm's error, read-only."""
    out = {"server_port": None, "loaded": [], "available": True, "error": None}
    try:
        from keepfold import localllm

        got = localllm.status(lms=True)  # read-only; "error": a cloud model or non-local url
        st, out["error"] = got["lmstudio"], got["error"]
        if st:
            out["server_port"] = st.get("port")
            out["loaded"] = [
                str(r.get("identifier") or r.get("modelKey")) for r in st.get("loaded") or []
            ]
    except ImportError:
        out["available"] = False
    except OSError, ValueError:  # lms missing a command, a slow LM Studio
        pass
    except Exception:  # noqa: BLE001
        log.exception("LM Studio state check failed")
    return out


def llm(quick: bool = False) -> dict:
    """The local model's settings and both runners' state; `quick`: the probes as `kept`."""
    c = llm_settings()
    key = json.dumps(c, sort_keys=True, default=str)  # a settings change asks again

    def probe(name, fn):
        return cache.kept((name, key), fn, slow=True) if quick else fn()

    return {
        "enabled": c.get("enabled") is True,
        "runner": c.get("runner") or "auto",
        "model": c.get("model") or None,
        "background_model": c.get("background_model") or None,
        "lms": probe("lms", lms_path),
        "ollama": probe("ollama", ollama_models),
        **probe("lms_state", _lms_state),
    }


def lms_models() -> list[dict]:
    """`lms ls`: the LLMs on this machine (never ones on another device)."""
    try:
        from keepfold import localllm

        exe = localllm._lms_exe(llm_settings())
        rows = (
            localllm._rows(localllm._lms(exe, "ls", "--json", timeout=localllm.LMS_PROBE_S * 3))
            if exe
            else []
        )
    except OSError:
        return []
    except Exception:  # noqa: BLE001
        log.exception("lms ls failed")
        return []
    return [
        {
            "key": str(r.get("modelKey")),
            "name": str(r.get("displayName") or r.get("modelKey")),
            "size": r.get("sizeBytes") if isinstance(r.get("sizeBytes"), int) else None,
            "params": str(r.get("paramsString") or ""),
        }
        for r in rows
        if r.get("modelKey") and r.get("type", "llm") == "llm" and not r.get("deviceIdentifier")
    ]
