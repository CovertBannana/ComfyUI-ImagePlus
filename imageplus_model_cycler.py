"""
ImagePlus Model Cycler.

Picks one model per queue from a user-selected list and loads it,
outputting just MODEL.



Inputs:
  * model_type     — "checkpoints" or "diffusion_models".
                     "unet" is NOT a separate entry: in current ComfyUI
                     folder_paths maps the "unet" alias onto "diffusion_models",
                     so UNET is now in the diffusion list.
  * selected_models — one model filename per line, in cycle order.
                     Normally written by the JS checkbox list; typing
                     it by hand still works if the JS is not loaded.
                     Cycle order is the backend list order (alphabetical
                     within a folder) of the checked files — checking
                     selects, it does not reorder.
  * model_index    — INT with "control_after_generate": "increment"
                     (the starting mode; frontend >= 1.57 honours a
                     string here). This is the cycle mode: the small
                     dropdown on this widget offers fixed / increment
                     / decrement / randomize. Increment steps to the
                     next model each Generate and loops; decrement
                     steps backwards and wraps; fixed stays put;
                     randomize picks one at random. One Queue = one
                     model. To run every checked model, Queue once per
                     model, or queue the same prompt several times at
                     once (the count next to Queue Prompt) — each
                     queued prompt is a separate generation, so the
                     index advances once per copy. In fixed mode only
                     one model may be selected.
  * base_model     — combo of model types. Python ignores it. The
                     options come from the backend route and are built
                     from what is actually in the folder, but only
                     names from the static list below are ever
                     offered — ComfyUI validates the value against
                     that list when queuing, so anything else would
                     fail the workflow. A folder name maps to its
                     display spelling ("Krea2" -> "Krea 2"). The JS
                     checkbox list filters by it (a file's
                     architecture, or its filename/subfolder when no
                     architecture can be read).
  * GGUF models load with ComfyUI-GGUF's automatic dequant dtype
                     ("default" — ComfyUI-GGUF picks it).

Loading
-------
  * diffusion_models (.safetensors / .ckpt / .pt): comfy.sd.load_diffusion_model,
    default dtype.
  * checkpoints:      stock nodes.CheckpointLoaderSimple, MODEL output only
                      (CLIP/VAE it also loads are discarded).
  * diffusion_models (.gguf): ComfyUI-GGUF is REQUIRED for these
                      (city96/ComfyUI-GGUF, git clone into custom_nodes
                      + `pip install gguf`, restart). Stock ComfyUI cannot
                      load GGUF by itself. This node does NOT bundle GGUF
                      ops; it delegates to the installed pack's own
                      UnetLoaderGGUF.load_unet() found via
                      nodes.NODE_CLASS_MAPPINGS (the runtime registry
                      ComfyUI merges custom nodes into at startup), with a
                      direct gguf_sd_loader() fallback if that lookup
                      misses. If ComfyUI-GGUF is not installed, a .gguf
                      pick raises a clear error saying so. GGUF in the
                      checkpoints folder is refused: GGUF diffusion models
                      live in models/diffusion_models (the "unet" /
                      "unet_gguf" folder), not checkpoints.
  * Model discovery uses folder_paths.get_filename_list(), which honours
    extra_model_paths.yaml — so external model locations are included.
    For diffusion_models the "unet_gguf" list is merged in as well, because
    stock folder_paths never lists .gguf under diffusion_models (its
    supported extensions exclude .gguf) — ComfyUI-GGUF registers that
    separate key pointing at the same folders.

Backend route (for the JS list)
-------------------------------
GET /imageplus_model_cycler/models?folder=...&base_model=...
Returns {"folder", "base_models", "models": [{"name", "architecture",
"ext"}]}. Registered on PromptServer.instance.routes at import time;
if PromptServer is not available (e.g. importing this file for a
syntax check outside ComfyUI) registration is skipped with a console
note and the Python node still works — the JS list just shows an
error until ComfyUI is restarted with the file in place.

Install:
  1. Copy imageplus_model_cycler.py into ComfyUI/custom_nodes/ComfyUI-ImagePlus/
     (overwrites the old file — same name, same place).
  2. Copy js/imageplus_model_cycler.js into that folder's js/
     (overwrites the old file).
  3. __init__.py needs NO change: it already imports
     ImagePlusModelCyclerNode and registers it. If it does not, add
     `from .imageplus_model_cycler import ImagePlusModelCyclerNode`,
     add the class to NODE_CLASS_MAPPINGS, and add
     `"ImagePlusModelCyclerNode": "ImagePlus Model Cycler"` to
     NODE_DISPLAY_NAME_MAPPINGS (with quotes — the unquoted version
     is a syntax error that breaks the whole pack).
  4. Restart ComfyUI and hard-refresh the browser. Old workflows
     still load: model_folder / cycle_mode / weight_dtype / subfolder
     / gguf_dequant_dtype values in them are accepted and ignored,
     model_type defaults to diffusion_models if the workflow has no
     value for it.
"""

import asyncio
import hashlib
import inspect
import json
import os
import random
import re
import struct
import sys

# Default base_model options (INPUT_TYPES is static). The JS replaces
# them per folder with the route's base_models, which are built from
# what is actually in the folder — so a user with other model types
# (Hunyuan, HiDream, ...) gets those in the list instead of this one.
# "Krea" is not listed; "Krea 2" covers the same models.
BASE_MODELS = [
    "Any",
    "SD 1.5",
    "SDXL",
    "Flux",
    "SD3",
    "Qwen Image",
    "Qwen 2.1",
    "Krea 2",
    "Zimage",
    "Wan",
    "MiniMax H3",
    "MOSS",
    "Anima",
    "ideogram",
    "Kandinsky",
    "Ming",
]

# Substrings matched (lower-cased) against a file's architecture string
# (safetensors modelspec.architecture, or GGUF general.architecture)
# or against its filename (which includes its subfolder, e.g.
# "Krea2/krea2_turbo.safetensors"). Used ONLY by the backend route
# that feeds the JS checkbox list; the Python cycle() itself does not
# filter by base_model.
_BASE_MODEL_MARKERS = {
    "SD 1.5": ("stable-diffusion-v1", "sd-v1", "sd15", "sd-1.5", "sd1"),
    "SDXL": ("stable-diffusion-xl", "sdxl"),
    "Flux": ("flux",),
    "SD3": ("stable-diffusion-3", "sd3"),
    "Qwen Image": ("qwen-image", "qwen_image"),
    "Qwen 2.1": ("qwen2.1", "qwen21", "qwen 2.1"),
    "Krea 2": ("krea2", "krea-2", "krea 2"),
    "Zimage": ("zimage", "z-image", "z_image"),
    "Wan": ("wan",),
    "MiniMax H3": ("minimax", "minimaxh3", "h3"),
    "MOSS": ("moss",),
    "Anima": ("anima",),
    "ideogram": ("ideogram",),
    "Kandinsky": ("kandinsky",),
    "Ming": ("ming",),
}


def _norm(text):
    """Lower-cased text with all separators stripped, for matching
    names that differ only in spacing/punctuation: "MiniMaxH3",
    "MiniMax H3" and "minimax-h3" all normalise to "minimaxh3"."""
    return re.sub(r"[^a-z0-9]", "", str(text or "").lower())


# Markers looked up by normalised name, so a folder name like
# "MiniMaxH3" or "Krea2" finds the same markers as the display name
# "MiniMax H3" or "Krea 2".
_MARKERS_BY_NORM = {_norm(k): v for k, v in _BASE_MODEL_MARKERS.items()}


def _markers_for(base_model):
    """Marker substrings for a base_model filter. Known names use
    their alias list; anything else (a subfolder name from another
    user's setup, e.g. "Hunyuan") matches on its own lower-cased and
    normalised forms."""
    base = (base_model or "Any").strip()
    known = _MARKERS_BY_NORM.get(_norm(base))
    if known:
        return tuple(dict.fromkeys(
            list(known) + [base.lower(), _norm(base)]))
    return (base.lower(), _norm(base))

_MODEL_FOLDERS = ["checkpoints", "diffusion_models"]


# Family names as the ImagePlus Family Loader calls them, keyed
# by this node's base_model filter names.
_FAMILY_NAMES = {
    "SD 1.5": "SD 1.5",
    "SDXL": "SDXL",
    "Flux": "Flux.1",
    "Qwen Image": "Qwen Image",
    "Qwen 2.1": "Qwen Image 2.1",
    "Krea 2": "Krea 2",
    "Zimage": "Z-Image",
    "Wan": "Wan",
    "MiniMax H3": "MiniMax H3",
    "MOSS": "MOSS Image",
    "Anima": "Anima",
    "ideogram": "Ideogram 4",
    "Kandinsky": "Kandinsky",
    "Ming": "Ming",
}

# Detection order matters: specific families before the ones
# whose markers are substrings of theirs (Qwen 2.1 before Qwen
# Image, Flux.2 before Flux, MiniMax H3 before generic "h3").
_FAMILY_DETECT = [
    ("MiniMax H3", ("minimaxh3", "minimax")),
    ("Qwen Image 2.1", ("qwen21", "qwenimage21")),
    ("Krea 2", ("krea2",)),
    ("Z-Image", ("zimage",)),
    ("MOSS Image", ("moss",)),
    ("Ideogram 4", ("ideogram",)),
    ("Flux.2 Klein", ("flux2", "flux2klein")),
    ("Qwen Image", ("qwenimage", "qwen")),
    ("SDXL", ("sdxl", "stablediffusionxl")),
    ("SD 1.5", ("sd15", "stablediffusionv1", "sdv1")),
    ("Flux.1", ("flux",)),
    ("Wan", ("wan21", "wan22", "wan")),
    ("Anima", ("anima",)),
    ("Kandinsky", ("kandinsky",)),
    ("Ming", ("ming",)),
]


def _detect_family(name, architecture=None, base_model_filter=None):
    """Family Loader name for one model file, or "" if unknown.

    Matches architecture metadata and filename/subfolder with
    separators stripped, so "Krea2\\turbo.safetensors",
    "Qwen2.1\\..." and "MiniMaxH3\\..." all detect from the
    folder alone. Falls back to the base_model filter when the
    file itself says nothing.
    """
    haystack = _norm(f"{architecture or ''} {name or ''}")
    for family, markers in _FAMILY_DETECT:
        if any(_norm(marker) in haystack for marker in markers):
            return family
    if base_model_filter and base_model_filter != "Any":
        return _FAMILY_NAMES.get(base_model_filter,
                                 base_model_filter)
    return ""


def _parse_selection(selected_models):
    """One filename per line, in cycle order; blanks and #-comments dropped,
    duplicates removed keeping first occurrence."""
    picked = []
    seen = set()
    for line in str(selected_models or "").splitlines():
        name = line.strip()
        if not name or name.startswith("#"):
            continue
        if name not in seen:
            seen.add(name)
            picked.append(name)
    return picked


def _read_safetensors_architecture(path):
    """Return the lower-cased modelspec architecture string from a
    .safetensors header, or None if unreadable / absent. Header-only read;
    the weights are never loaded."""
    try:
        with open(path, "rb") as f:
            header_len = struct.unpack("<Q", f.read(8))[0]
            if header_len <= 0 or header_len > 64 * 1024 * 1024:
                return None
            header = json.loads(f.read(header_len))
    except Exception:
        return None
    metadata = (header or {}).get("__metadata__") or {}
    for key in ("modelspec.architecture", "base_model", "modelspec.title"):
        value = metadata.get(key)
        if value:
            return str(value).strip().lower()
    return None


# GGUF value types (ggml gguf spec): 0 uint8, 1 int8, 2 uint16, 3 int16,
# 4 uint32, 5 int32, 6 float32, 7 bool, 8 string, 9 array, 10 uint64,
# 11 int64, 12 float64.
_GGUF_FIXED_FORMATS = {0: "<B", 1: "<b", 2: "<H", 3: "<h", 4: "<I",
                       5: "<i", 6: "<f", 7: "<?", 10: "<Q", 11: "<q",
                       12: "<d"}


def _read_gguf_value(f, value_type):
    """Read one GGUF metadata value from the open binary file."""
    if value_type == 8:  # string: uint64 length + bytes
        length = struct.unpack("<Q", f.read(8))[0]
        if length > 1_000_000:
            raise ValueError("GGUF string too long")
        return f.read(length).decode("utf-8", "replace")
    if value_type == 9:  # array: uint32 element type + uint64 count
        elem_type = struct.unpack("<I", f.read(4))[0]
        count = struct.unpack("<Q", f.read(8))[0]
        if count > 10_000:
            raise ValueError("GGUF array too long")
        return [_read_gguf_value(f, elem_type) for _ in range(count)]
    fmt = _GGUF_FIXED_FORMATS.get(value_type)
    if fmt is None:
        raise ValueError(f"unknown GGUF value type {value_type}")
    data = f.read(struct.calcsize(fmt))
    if len(data) != struct.calcsize(fmt):
        raise ValueError("truncated GGUF value")
    return struct.unpack(fmt, data)[0]


def _read_gguf_architecture(path):
    """Return the lower-cased general.architecture string from a GGUF
    file's metadata, or the general.name as a fallback, or None if
    unreadable / absent. Metadata-only read; tensors are never touched."""
    try:
        with open(path, "rb") as f:
            if f.read(4) != b"GGUF":
                return None
            version = struct.unpack("<I", f.read(4))[0]
            if version == 2:
                # v2 layout: tensor_count uint32, metadata_count uint32.
                f.read(4)  # tensor_count
                metadata_count = struct.unpack("<I", f.read(4))[0]
            elif version == 3:
                f.read(8)  # tensor_count uint64
                metadata_count = struct.unpack("<Q", f.read(8))[0]
            else:
                return None
            if metadata_count > 10_000:
                return None
            name = None
            for _ in range(metadata_count):
                key = _read_gguf_value(f, 8)
                value_type = struct.unpack("<I", f.read(4))[0]
                value = _read_gguf_value(f, value_type)
                if not isinstance(key, str):
                    continue
                key = key.lower()
                if key == "general.architecture" and value:
                    return str(value).strip().lower()
                if key == "general.name" and value and name is None:
                    name = str(value).strip().lower()
            return name
    except Exception:
        return None


def _read_architecture(path):
    """Architecture string for a model file, safetensors or GGUF, or None."""
    lower = str(path or "").lower()
    if lower.endswith(".gguf"):
        return _read_gguf_architecture(path)
    if lower.endswith(".safetensors"):
        return _read_safetensors_architecture(path)
    return None


def _matches_base_model(architecture, base_model, name=None):
    """True if a file should be SHOWN for a base_model filter.

    A file matches if any marker appears in its architecture string
    OR in its filename (which includes its subfolder, e.g.
    "Krea2/krea2_turbo.safetensors"). Both are checked, because
    some files carry no modelspec.architecture, and because
    a folder name like "MiniMaxH3" is itself the model type for
    files whose architecture only says "minimax". Matching is done
    on both the raw lower-cased text and a separator-stripped form
    (both forms are in the marker and haystack lists), so "z-image"
    matches a "Zimage" filter and vice versa. When there is nothing
    to match against at all — no architecture and no filename — the
    file is shown, never hidden. Otherwise a file whose architecture
    and filename both lack the filter's marker is hidden; the
    subfolder in the filename is what identifies a file whose
    architecture could not be read, so a file in a family folder
    still matches that family's filter."""
    base_model = (base_model or "Any").strip()
    if base_model == "Any":
        return True
    markers = [m for m in _markers_for(base_model) if m]
    if not markers:
        return True
    haystacks = []
    for value in (architecture, name):
        if value:
            lowered = str(value).lower()
            haystacks.append(lowered)
            haystacks.append(_norm(lowered))
    if not haystacks:
        return True
    return any(m in h for h in haystacks for m in markers)


def _available_names(folder_type):
    """Filenames ComfyUI can see in a folder, including GGUF files for
    diffusion_models (stock diffusion_models never lists .gguf)."""
    import folder_paths

    names = list(folder_paths.get_filename_list(folder_type))
    if folder_type == "diffusion_models":
        for alt in ("unet_gguf", "unet"):
            try:
                for n in folder_paths.get_filename_list(alt):
                    if n not in names:
                        names.append(n)
            except Exception:
                pass
    return names


def _full_path_for(folder_type, name):
    """Resolve a model filename to a full path, trying the GGUF alias
    too. Returns None if it cannot be resolved."""
    import folder_paths

    for key in (folder_type, "unet_gguf", "unet", "diffusion_models"):
        try:
            path = folder_paths.get_full_path(key, name)
        except Exception:
            path = None
        if path:
            return path
    return None


def _base_model_options(entries):
    """The base_model filter options for a folder, built from what is
    actually in it — so the list adapts to any user's setup instead
    of offering every hard-coded name. entries is
    [(name, architecture), ...]. A name is offered when it matches
    at least one file here (by architecture or filename) OR when a
    first-level subfolder has the same normalised name (e.g. the
    folder "Krea2" offers "Krea 2", the folder "SD1.5" offers
    "SD 1.5").

    Only names from BASE_MODELS — the static INPUT_TYPES list — are
    ever returned. That is a hard rule, not a preference: ComfyUI
    validates a combo widget's value against its static options
    when a workflow is queued, and a value that is not in the list
    fails the whole workflow with "Invalid input … base_model".
    A folder whose name matches no static name gets no filter
    option — its models still show under "Any" and in search.
    To offer a new family,
    add one line to BASE_MODELS (matching already works by folder
    name once it is there)."""
    subfolder_norms = {
        _norm(name.replace("\\", "/").split("/")[0])
        for name, _arch in entries
        if "/" in name.replace("\\", "/")
    }
    options = []
    for base in BASE_MODELS[1:]:
        if _norm(base) in subfolder_norms:
            options.append(base)
        elif any(_matches_base_model(arch, base, name)
                 for name, arch in entries):
            options.append(base)
    return ["Any"] + sorted(options, key=str.lower)


def _list_models(folder_type, base_model="Any", subfolder=None):
    """The data behind GET /imageplus_model_cycler/models: the files in
    a folder (after base_model filtering), each with its architecture
    string when one could be read, plus the base_model options for
    that folder. Pure apart from folder_paths / disk header reads, so
    it is unit-testable. (subfolder is accepted and ignored, for
    compatibility with older workflows.)"""
    all_names = _available_names(folder_type)
    entries = []
    for name in all_names:
        path = _full_path_for(folder_type, name)
        entries.append((name, _read_architecture(path) if path else None))
    models = []
    hidden = 0
    for name, arch in entries:
        if not _matches_base_model(arch, base_model, name):
            hidden += 1
            continue
        models.append({
            "name": name,
            "architecture": arch,
            "ext": os.path.splitext(name)[1].lower(),
        })
    # One summary line, not one per hidden file: with a filter active
    # the per-file lines were console spam on every fetch.
    if hidden:
        noun = "file" if hidden == 1 else "files"
        verb = "is" if hidden == 1 else "are"
        print(f"[ImagePlus Model Cycler] hiding {hidden} {noun} "
              f"that {verb} not {base_model}")
    return {
        "folder": folder_type,
        "base_models": _base_model_options(entries),
        "models": models,
    }


def _find_gguf_loader():
    """Return ComfyUI-GGUF's UnetLoaderGGUF class if it is loaded, else
    None. ComfyUI merges custom nodes into nodes.NODE_CLASS_MAPPINGS at
    startup, so that is the primary lookup; sys.modules is the fallback
    for packs loaded under a different module name."""
    try:
        import nodes

        cls = (getattr(nodes, "NODE_CLASS_MAPPINGS", {}) or {}).get(
            "UnetLoaderGGUF")
        if cls is not None:
            return cls
    except Exception:
        pass
    for mod in list(sys.modules.values()):
        try:
            cls = getattr(mod, "UnetLoaderGGUF", None)
        except Exception:
            continue
        if cls is not None and getattr(cls, "load_unet", None) is not None:
            return cls
    return None


def _load_gguf_model(name, dequant_dtype="default"):
    """Load a .gguf diffusion model via the installed ComfyUI-GGUF pack.
    Delegates to its own UnetLoaderGGUF.load_unet(), so differences
    in the GGUF loader's return shape stay that pack's problem, not
    this node's. Falls back to calling gguf_sd_loader() directly if
    the loader class cannot be found but its helpers are already
    imported."""
    import folder_paths

    path = None
    for key in ("unet", "unet_gguf", "diffusion_models"):
        try:
            path = folder_paths.get_full_path(key, name)
        except Exception:
            path = None
        if path:
            break
    if not path:
        raise RuntimeError(
            f"ImagePlus Model Cycler: GGUF model '{name}' not found in "
            f"the diffusion_models / unet folders."
        )

    loader_cls = _find_gguf_loader()
    if loader_cls is not None:
        try:
            return loader_cls().load_unet(
                name, dequant_dtype=dequant_dtype)[0]
        except TypeError:
            # Older ComfyUI-GGUF load_unet() takes no dequant kwargs.
            return loader_cls().load_unet(name)[0]

    # Direct fallback: ComfyUI-GGUF's helpers are imported but its node
    # class was not found in the registry.
    gguf_sd_loader = None
    ggml_ops = None
    gguf_patcher = None
    for mod in list(sys.modules.values()):
        try:
            if gguf_sd_loader is None:
                gguf_sd_loader = getattr(mod, "gguf_sd_loader", None)
            if ggml_ops is None:
                ggml_ops = getattr(mod, "GGMLOps", None)
            if gguf_patcher is None:
                gguf_patcher = getattr(mod, "GGUFModelPatcher", None)
        except Exception:
            continue
    if gguf_sd_loader is None or ggml_ops is None:
        raise RuntimeError(
            f"ImagePlus Model Cycler: '{name}' is a GGUF model, but "
            f"ComfyUI-GGUF is not installed/loaded. Install it "
            f"(git clone https://github.com/city96/ComfyUI-GGUF "
            f"into ComfyUI/custom_nodes/, then pip install gguf), "
            f"restart ComfyUI, and try again."
        )

    import torch
    import comfy.sd

    ops = ggml_ops()
    deq = dequant_dtype or "default"
    if deq in ("default", None):
        ops.Linear.dequant_dtype = None
    elif deq == "target":
        ops.Linear.dequant_dtype = deq
    else:
        ops.Linear.dequant_dtype = getattr(torch, deq)

    sd_result = gguf_sd_loader(path)
    if isinstance(sd_result, tuple):
        sd = sd_result[0]
        extra = sd_result[1] if len(sd_result) > 1 else {}
    else:
        sd, extra = sd_result, {}
    kwargs = {}
    try:
        valid = inspect.signature(
            comfy.sd.load_diffusion_model_state_dict).parameters
        if "metadata" in valid:
            kwargs["metadata"] = (extra or {}).get("metadata", {})
    except Exception:
        pass
    model = comfy.sd.load_diffusion_model_state_dict(
        sd, model_options={"custom_operations": ops}, **kwargs)
    if model is None:
        raise RuntimeError(
            f"ImagePlus Model Cycler: could not detect the model type "
            f"of GGUF file '{name}' ({path})."
        )
    if gguf_patcher is not None:
        try:
            model = gguf_patcher.clone(model)
        except Exception:
            pass
    return model


class ImagePlusModelCyclerNode:
    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "model_type": (
                    _MODEL_FOLDERS,
                    {
                        "tooltip": (
                            "Which model type to cycle: checkpoints or "
                            "diffusion_models (UNET lives in "
                            "diffusion_models)."
                        ),
                    },
                ),
                "selected_models": (
                    "STRING",
                    {
                        "multiline": True,
                        "default": "",
                        "tooltip": (
                            "One model filename per line, in cycle order. "
                            "Normally written by the JS checkbox list; "
                            "typing it by hand still works if the JS "
                            "is not loaded."
                        ),
                    },
                ),
                "model_index": (
                    "INT",
                    {
                        "default": 0,
                        "min": 0,
                        "max": 9999,
                        # String starting mode, honoured by frontend
                        # >= 1.57. This dropdown is the cycle mode:
                        # fixed / increment / decrement / randomize.
                        # The JS also sets it to "increment" when a
                        # node is first added, in case the frontend
                        # does not apply the string default.
                        "control_after_generate": "increment",
                        "tooltip": "Position in the checked list, starting at 0 for the first model. The control after generate dropdown steps it automatically.",
                    },
                ),
                "base_model": (
                    BASE_MODELS,
                    {
                        "default": "Any",
                        "tooltip": "Filters the checkbox list by model architecture (falling back to the filename when no architecture can be read).",
                    },
                ),
            },
        }

    RETURN_TYPES = ("MODEL", "STRING", "CLIP", "VAE")
    RETURN_NAMES = ("model", "base_model", "clip", "vae")
    FUNCTION = "cycle"
    CATEGORY = "imageplus"

    @classmethod
    def IS_CHANGED(cls, model_type=None,
                   selected_models=None, model_index=None,
                   base_model=None, **kwargs):
        # base_model is deliberately NOT in the fingerprint: Python
        # ignores it, so changing it alone must not re-run the load.
        # model_folder / cycle_mode / weight_dtype / subfolder /
        # gguf_dequant_dtype are accepted only so workflows saved
        # with earlier versions do not break on load.
        fingerprint = "|".join([
            str(model_type or kwargs.get("model_folder") or ""),
            str(selected_models or ""),
            str(model_index or 0),
        ])
        return hashlib.sha256(fingerprint.encode("utf-8")).hexdigest()

    def cycle(self, model_type=None,
              selected_models="", model_index=0, base_model="Any",
              model_folder=None, cycle_mode=None, weight_dtype=None,
              subfolder=None, gguf_dequant_dtype=None, **kwargs):
        # base_model is ignored in Python; the JS checkbox list is
        # what filters by it. (model_folder / cycle_mode /
        # weight_dtype / subfolder / gguf_dequant_dtype: compatibility
        # only — GGUF models always load with ComfyUI-GGUF's
        # automatic "default" dequant dtype.)
        _ = cycle_mode
        _ = weight_dtype
        _ = subfolder
        _ = gguf_dequant_dtype
        if model_type is None:
            model_type = model_folder or "diffusion_models"
        model_type = str(model_type)

        picked = _parse_selection(selected_models)
        if not picked:
            raise ValueError(
                "ImagePlus Model Cycler: no models are checked. "
                "Tick at least one model in the checkbox list (or list "
                "one model filename per line in 'selected_models')."
            )
        # Warn (don't fail) on names ComfyUI can't see right now — e.g. a
        # file moved since the list was typed — and cycle the rest.
        # For diffusion_models this includes .gguf files, which stock
        # folder_paths only exposes via the "unet_gguf" key.
        import folder_paths

        available = set(_available_names(model_type))
        missing = [n for n in picked if n not in available]
        for name in missing:
            print(f"[ImagePlus Model Cycler] not found in "
                  f"'{model_type}': {name} (skipped)")
        picked = [n for n in picked if n in available]
        if not picked:
            raise ValueError(
                f"ImagePlus Model Cycler: none of the selected models "
                f"exist in '{model_type}' (checked via "
                f"folder_paths, including extra_model_paths.yaml). "
                f"Missing: {', '.join(missing)}"
            )

        # The control-after-generate dropdown on model_index does the
        # stepping (increment / decrement / randomize / fixed); Python
        # just wraps the index, so increment loops and decrement wraps
        # backwards. One Queue = one model.
        n = len(picked)
        index = int(model_index) % n
        name = picked[index]
        next_name = picked[(index + 1) % n]
        print(f"[ImagePlus Model Cycler] {index + 1}/{n}: {name} "
              f"(next: {next_name})")

        if name.lower().endswith(".gguf"):
            if model_type != "diffusion_models":
                raise RuntimeError(
                    f"ImagePlus Model Cycler: '{name}' is a GGUF model, "
                    f"but GGUF diffusion models live in "
                    f"models/diffusion_models (unet), not checkpoints. "
                    f"Move the file there, or set model_type to "
                    f"'diffusion_models'."
                )
            model = _load_gguf_model(name)  # dequant_dtype="default": automatic
            baked_clip = baked_vae = None
        elif model_type == "diffusion_models":
            import comfy.sd

            path = folder_paths.get_full_path_or_raise(
                "diffusion_models", name)
            model = comfy.sd.load_diffusion_model(path)
            baked_clip = baked_vae = None
        else:  # checkpoints
            import nodes

            model, baked_clip, baked_vae = \
                nodes.CheckpointLoaderSimple().load_checkpoint(name)
            # Baked CLIP/VAE pass through: checkpoint finetunes
            # (SDXL/SD1.5) are tuned to their own encoder/VAE,
            # external generic ones produce a mess. Wire clip/vae
            # to the Family Loader's baked_clip/baked_vae; they
            # are None for diffusion_models, where the Loader
            # falls back to the family's external files.

        # Family of the model actually loaded, for the Family
        # Loader's auto-switch input. Architecture metadata first,
        # filename/subfolder second, filter last.
        architecture = None
        try:
            model_path = folder_paths.get_full_path(model_type, name)
            if model_path:
                architecture = _read_architecture(model_path)
        except Exception:
            architecture = None
        family = _detect_family(name, architecture, base_model)
        print(f"[ImagePlus Model Cycler] family: "
              f"{family or 'unknown'}")

        return {
            "result": (model, family, baked_clip, baked_vae),
            "ui": {
                "current_model": [name],
                "current_index": [index + 1],
                "next_model": [next_name],
                "total_count": [n],
            },
        }


# --- Backend route for the JS checkbox list -------------------------------
# Registered at import time, guarded so the file still imports (and
# py_compiles / unit-tests) outside ComfyUI, where there is no server.
try:
    from server import PromptServer
    from aiohttp import web

    if PromptServer.instance is not None:
        @PromptServer.instance.routes.get("/imageplus_model_cycler/models")
        async def _imageplus_model_cycler_models(request):
            folder = request.query.get("folder", "diffusion_models")
            if folder not in _MODEL_FOLDERS:
                return web.json_response(
                    {"error": f"unknown folder '{folder}'"}, status=400)
            base_model = request.query.get("base_model", "Any")
            data = await asyncio.to_thread(
                _list_models, folder, base_model)
            return web.json_response(data)
    else:
        print("[ImagePlus Model Cycler] PromptServer.instance is None; "
              "the /imageplus_model_cycler/models route was not registered.")
except Exception as _route_error:  # noqa: BLE001 - import-time guard
    print(f"[ImagePlus Model Cycler] model-list route not registered: "
          f"{_route_error}")
