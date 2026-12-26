"""ImagePlus Family Loader node.

One node that loads the text encoder (CLIP) and VAE that belong
to a model family, so the pairing does not have to be remembered
per workflow. Pick the family; the encoder, second encoder (for
dual-CLIP families), CLIP type and VAE default to the family's
known combination, matched against the files actually installed.
Every field can be overridden, and the JS remembers overrides
per family in the node's properties.

Loading itself is delegated to the stock CLIPLoader /
DualCLIPLoader / VAELoader nodes (and the ComfyUI-GGUF loaders
when a .gguf encoder is picked), so behaviour matches the nodes
this replaces.
"""

import json
import os

try:
    import folder_paths
except Exception:  # importable outside ComfyUI (tests, tooling)
    folder_paths = None


# Family table. "clip" / "clip2" / "vae" / "vae2" are preference
# lists of filename fragments, matched case-insensitively against
# installed files; first match wins. Exact stock filenames come
# first, then known variants. "type" is the stock CLIPLoader type.
FAMILIES = {
    "Krea 2": {
        "clip": ["qwen3vl4babliterated", "qwen3vl_4b", "qwen3-vl-4b"],
        "type": "krea2",
        "vae": ["wan2_1_vae", "wan_2.1_vae", "qwen_image_vae"],
    },
    "Z-Image": {
        "clip": ["qwen_3_4b", "qwen3-4b", "qwen3_4b"],
        "type": "lumina2",
        "vae": ["ae.safetensors", "flux_vae"],
    },
    "Qwen Image 2.1": {
        "clip": ["qwen3vl_8b", "qwen3-vl-8b"],
        "type": "qwen_image",
        "vae": ["qwen_image_2.1_vae", "qwen_image_vae"],
    },
    "Qwen Image": {
        "clip": ["qwen2.5_vl_7b", "qwen_2.5_vl_7b", "qwen3vl_8b"],
        "type": "qwen_image",
        "vae": ["qwen_image_vae"],
    },
    "MOSS Image": {
        "clip": ["qwen3.5_9b_moss", "qwen3.5_9b"],
        "type": "moss_image",
        "vae": ["flux2_vae", "flux2-vae"],
    },
    "Ideogram 4": {
        "clip": ["qwen3vl_8b", "qwen3-vl-8b"],
        "type": "ideogram4",
        "vae": ["flux2_vae", "flux2-vae"],
    },
    "Flux.2 Klein": {
        "clip": ["qwen_3_4b", "qwen3_8b", "qwen_3_8b"],
        "type": "flux2",
        "vae": ["flux2_vae", "flux2-vae_small"],
    },
    "Flux.1": {
        "clip": ["clip_l"],
        "clip2": ["t5xxl", "t5-v1_1-xxl", "t5_xxl"],
        "type": "flux",
        "vae": ["ae.safetensors", "flux_vae"],
    },
    "Chroma": {
        "clip": ["t5xxl", "t5-v1_1-xxl", "t5_xxl"],
        "type": "chroma",
        "vae": ["ae.safetensors", "flux_vae"],
    },
    "MiniMax H3": {
        "clip": ["qwen3vl_32b", "qwen3-vl-32b", "qwen3.5_9b"],
        "type": "minimax",
        "vae": ["minimax_h3_video_vae", "minimax_h3_image"],
        "vae2": ["minimax_h3_audio_vae"],
    },
    "SDXL": {
        "clip": ["clip_l"],
        "clip2": ["clip_g"],
        "type": "sdxl",
        "vae": ["sdxl_vae", "ponydiffusionv6xl_vae"],
    },
    "SD 1.5": {
        "clip": ["clip_l", "vit-l-14-text"],
        "type": "stable_diffusion",
        "vae": ["vaeftmse840000ema", "sd_vae"],
    },
    "Anima": {
        "clip": ["qwen_3_06b_base", "qwen3_06b", "qwen_3_0.6b"],
        # Shipped Anima workflows load the Qwen3-0.6B encoder
        # with type stable_diffusion; some GGUF packs say
        # lumina2. Override clip_type if your build differs.
        "type": "stable_diffusion",
        "vae": ["qwen_image_vae"],
    },
    "Wan": {
        "clip": ["umt5_xxl", "umt5-xxl"],
        "type": "wan",
        "vae": ["wan2_1_vae", "wan_2.1_vae", "wan2.2_vae"],
    },
}

CLIP_TYPES = [
    "Auto", "stable_diffusion", "stable_cascade", "sd3", "flux",
    "flux2", "sdxl", "lumina2", "wan", "chroma", "qwen_image",
    "krea2", "moss_image", "ideogram4", "minimax", "boogu",
    "hunyuan_image", "omnigen2", "pixart", "cosmos", "ltxv",
    "mochi", "hidream", "ace", "stable_audio", "cogvideox",
    "longcat_image", "ovis", "lens", "pixeldit", "joyimage",
    "mage", "yue2", "flux3", "fibo2", "pan2",
]


def _installed(kind):
    if folder_paths is None:
        return []
    try:
        return list(folder_paths.get_filename_list(kind))
    except Exception:
        return []


def _match(preferences, installed):
    """First installed file matching a preference fragment."""
    # safetensors before legacy .pt/.ckpt twins of the same file.
    installed = sorted(
        installed,
        key=lambda n: 0 if n.lower().endswith(".safetensors")
        else 1)
    lowered = [(name, name.replace("\\", "/").lower())
               for name in installed]
    for pref in preferences or []:
        pref = pref.lower()
        # Exact basename match first, then fragment match, so
        # "ae.safetensors" does not grab "flux2-vae_small" style
        # near misses and short fragments stay predictable.
        for name, low in lowered:
            if low.rsplit("/", 1)[-1] == pref:
                return name
        for name, low in lowered:
            if pref in low:
                # mmproj files are vision projectors, never the
                # encoder itself.
                if "mmproj" in low:
                    continue
                return name
    return None



def _families():
    """Built-in family table merged with user config.

    Copy imageplus_family_config.json.example to
    imageplus_family_config.json beside this file to override
    any family's encoder/VAE preference fragments or CLIP type,
    or add a new family, without editing code:

        {"families": {
            "Krea 2": {"clip": ["my_encoder_file"],
                       "type": "krea2",
                       "vae": ["my_vae_file"]},
            "My Family": {"clip": ["encoder_fragment"],
                          "type": "stable_diffusion",
                          "vae": ["vae_fragment"]}}}

    "clip" / "clip2" / "vae" are filename fragments matched
    case-insensitively against installed files, first match
    wins, exact basename before fragment. Read fresh each call,
    so edits apply on the next family switch; a brand-new
    family appears in the dropdown after a restart.
    """
    merged = {name: dict(spec) for name, spec in FAMILIES.items()}
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "imageplus_family_config.json")
    try:
        with open(path, encoding="utf-8") as f:
            config = json.load(f)
        families = config.get("families") if isinstance(
            config, dict) else None
        if isinstance(families, dict):
            for name, spec in families.items():
                if isinstance(spec, dict):
                    merged.setdefault(name, {}).update(spec)
    except Exception:
        pass
    return merged


def resolve_family(base_model, encoders=None, vaes=None):
    """Resolved {clip, clip2, type, vae, vae2} for a family.

    Values are installed filenames or None when nothing installed
    matches. Pure function of the file lists, for tests.
    """
    spec = _families().get(base_model) or {}
    if encoders is None:
        encoders = _installed("text_encoders")
    if vaes is None:
        vaes = _installed("vae")
    return {
        "clip": _match(spec.get("clip"), encoders),
        "clip2": _match(spec.get("clip2"), encoders),
        "type": spec.get("type", "stable_diffusion"),
        "vae": _match(spec.get("vae"), vaes),
        "vae2": _match(spec.get("vae2"), vaes),
    }


def _pick(value, resolved, installed=None):
    """Widget value wins unless it is Auto / None / empty.

    A remembered override naming a file this system does not
    have (shared workflow from another machine) falls back to
    the resolved family file instead of failing the load.
    """
    if value and value not in ("Auto", "None"):
        if installed is not None and value not in installed \
                and resolved:
            print(f"[Model Family Loader] '{value}' not "
                  f"installed here, using '{resolved}'")
            return resolved
        return value
    return resolved



def _family_from_string(value):
    """Family name from a base_model_in value. Accepts a family
    name ("Anima") or a model filename/path
    ("Anima\\animaV1TurboAIO_v31.safetensors", i.e. the Cycler's
    model_name output wired instead of base_model). None if
    neither recognisable."""
    text = str(value or "").strip()
    if not text:
        return None
    if text in _families():
        return text
    import re
    # Folder segment wins over the filename: a checkpoint at
    # SD1.5\revAnimated... contains "anima" in its filename but
    # is not an Anima model.
    segments = [seg for seg in re.split(r"[\\/]", text) if seg]
    haystacks = []
    if len(segments) > 1:
        haystacks.append(re.sub(r"[^a-z0-9]", "",
                                segments[0].lower()))
    haystacks.append(re.sub(r"[^a-z0-9]", "", text.lower()))
    markers = [
        ("MiniMax H3", ("minimaxh3", "minimax")),
        ("Qwen Image 2.1", ("qwen21", "qwenimage21")),
        ("Krea 2", ("krea2",)),
        ("Z-Image", ("zimage",)),
        ("MOSS Image", ("moss",)),
        ("Ideogram 4", ("ideogram",)),
        ("Flux.2 Klein", ("flux2",)),
        ("Anima", ("anima",)),
        ("Qwen Image", ("qwenimage", "qwen")),
        ("SDXL", ("sdxl", "stablediffusionxl")),
        ("SD 1.5", ("sd15", "stablediffusionv1")),
        ("Flux.1", ("flux",)),
        ("Wan", ("wan21", "wan22", "wan")),
        ("Kandinsky", ("kandinsky",)),
        ("Ming", ("ming",)),
    ]
    for haystack in haystacks:
        for family, needles in markers:
            if family in _families() and any(
                    n in haystack for n in needles):
                return family
    return None


class ImagePlusFamilyLoaderNode:
    """CLIP + VAE loader keyed by model family."""

    @classmethod
    def INPUT_TYPES(cls):
        encoders = ["Auto"] + _installed("text_encoders")
        vaes = ["Auto"] + _installed("vae")
        return {
            "required": {
                "base_model": (list(_families()), {
                    "default": "Krea 2",
                    "tooltip": "Model family. Sets the text encoder, "
                               "CLIP type and VAE to that family's "
                               "combination; override any field "
                               "below and it is remembered for "
                               "this family.",
                }),
                "clip_name": (encoders, {
                    "tooltip": "Text encoder. Auto = the family's "
                               "encoder from your installed files.",
                }),
                "clip_name_2": (["Auto", "None"] + encoders[1:], {
                    "tooltip": "Second encoder for dual-CLIP "
                               "families (Flux.1, SDXL). Auto = "
                               "family default, None = single.",
                }),
                "clip_type": (CLIP_TYPES, {
                    "default": "Auto",
                    "tooltip": "CLIPLoader type. Auto = the "
                               "family's type.",
                }),
                "vae_name": (vaes, {
                    "tooltip": "VAE. Auto = the family's VAE.",
                }),
                "device": (["default", "cpu"], {
                    "advanced": True,
                    "tooltip": "Device for the text encoder, as "
                               "on the stock CLIPLoader.",
                }),
                "use_baked": ("BOOLEAN", {
                    "default": True,
                    "label_on": "baked CLIP/VAE",
                    "label_off": "external CLIP/VAE",
                    "tooltip": "Checkpoint families: use the "
                               "checkpoint's baked CLIP and VAE "
                               "when wired from the Model "
                               "Cycler. Turn off to force the "
                               "external encoder/VAE fields "
                               "above instead.",
                }),
            },
            "optional": {
                "base_model_in": ("STRING", {
                    "forceInput": True,
                    "tooltip": "Connect the Model Cycler's "
                               "base_model output here and the "
                               "encoder/VAE follow whichever "
                               "family the cycler loads, "
                               "overriding the dropdown above.",
                }),
                "baked_clip": ("CLIP", {
                    "tooltip": "Connect the Model Cycler's clip "
                               "output. When a checkpoint supplies "
                               "a baked CLIP it passes through "
                               "instead of loading an external "
                               "encoder; None (diffusion models) "
                               "falls back to the family files.",
                }),
                "baked_vae": ("VAE", {
                    "tooltip": "Connect the Model Cycler's vae "
                               "output. Baked checkpoint VAE "
                               "passes through; None falls back "
                               "to the family VAE.",
                }),
            },
        }

    RETURN_TYPES = ("CLIP", "VAE", "STRING")
    RETURN_NAMES = ("clip", "vae", "info")
    FUNCTION = "load"
    CATEGORY = "imageplus"
    DESCRIPTION = (
        "Loads the text encoder and VAE for a model family. "
        "Pick the family; encoder, CLIP type and VAE follow, "
        "with per-family overrides remembered."
    )
    SEARCH_ALIASES = ["family", "clip", "vae", "text encoder",
                      "loader", "krea", "z-image", "qwen"]

    def load(self, base_model, clip_name="Auto",
              clip_name_2="Auto", clip_type="Auto",
              vae_name="Auto", vae_name_2="Auto",
              device="default", use_baked=True,
              family_picks_json="",
              base_model_in=None, baked_clip=None,
              baked_vae=None):
        # Auto-switch: a connected base_model_in (the Cycler's
        # output) wins over the dropdown. The visible clip/vae
        # fields then belong to the dropdown's family, so they
        # must not leak into the auto family — use that family's
        # remembered picks, or its defaults.
        auto_family = _family_from_string(base_model_in)
        if str(base_model_in or "").strip():
            if auto_family is None:
                raise RuntimeError(
                    f"ImagePlus Family Loader: the connected "
                    f"base_model '{base_model_in}' is not a family "
                    "this node knows yet. Disconnect "
                    "base_model_in and pick the encoder/VAE "
                    "manually for that family, or cycle only "
                    "supported families.")
            if auto_family != base_model:
                picks = {}
                try:
                    picks = json.loads(family_picks_json or "{}")
                except Exception:
                    picks = {}
                saved = picks.get(auto_family) or {}
                clip_name = saved.get("clip_name", "Auto")
                clip_name_2 = saved.get("clip_name_2", "Auto")
                clip_type = saved.get("clip_type", "Auto")
                vae_name = saved.get("vae_name", "Auto")
                vae_name_2 = saved.get("vae_name_2", "Auto")
            base_model = auto_family
        if not use_baked:
            baked_clip = baked_vae = None
        resolved = resolve_family(base_model)
        encoders = _installed("text_encoders")
        vaes = _installed("vae")
        clip_file = _pick(clip_name, resolved["clip"], encoders)
        clip2_file = None
        if clip_name_2 != "None":
            clip2_file = _pick(clip_name_2, resolved["clip2"],
                               encoders)
        vae_file = _pick(vae_name, resolved["vae"], vaes)
        vae2_file = None
        if vae_name_2 != "None":
            vae2_file = _pick(vae_name_2, resolved["vae2"])
        type_name = _pick(clip_type, resolved["type"])

        missing = []
        if not clip_file and baked_clip is None:
            missing.append(
                f"text encoder for {base_model} "
                f"(looked for {_families()[base_model].get('clip')})")
        if not vae_file and baked_vae is None:
            missing.append(
                f"VAE for {base_model} "
                f"(looked for {_families()[base_model].get('vae')})")
        if missing:
            raise RuntimeError(
                "ImagePlus Family Loader: no installed "
                + " or ".join(missing)
                + ". Install it, or pick a file manually in the "
                  "node instead of Auto.")

        clip = baked_clip if baked_clip is not None else \
            self._load_clip(clip_file, clip2_file, type_name,
                            device)
        vae = baked_vae if baked_vae is not None else \
            self._load_vae(vae_file)
        clip_label = ("baked CLIP (checkpoint)"
                      if baked_clip is not None else
                      f"{clip_file}"
                      + (f" + {clip2_file}" if clip2_file else "")
                      + f" ({type_name})")
        vae_label = ("baked VAE (checkpoint)"
                     if baked_vae is not None else vae_file)
        print(f"[ImagePlus Family Loader] {base_model}: "
              f"clip={clip_label} vae={vae_label}")
        info = f"{base_model}: {clip_label} / {vae_label}"
        return {
            "result": (clip, vae, info),
            "ui": {"imageplus_family": [base_model, info]},
        }

    @staticmethod
    def _stock(name):
        import nodes
        cls = getattr(nodes, name, None)
        if cls is None:
            cls = nodes.NODE_CLASS_MAPPINGS.get(name)
        if cls is None:
            raise RuntimeError(
                f"ImagePlus Family Loader: stock node {name} "
                "not available in this ComfyUI build.")
        return cls()

    @classmethod
    def _load_clip(cls, clip_file, clip2_file, type_name, device):
        gguf = clip_file.lower().endswith(".gguf") or (
            clip2_file and clip2_file.lower().endswith(".gguf"))
        # Call whatever method the loader class declares in
        # FUNCTION: DualCLIPLoader's is "load_clip" in current
        # ComfyUI, not "load_dual_clip", and GGUF variants have
        # their own names. Guessing method names broke SDXL.
        if clip2_file:
            loader = cls._stock(
                "DualCLIPLoaderGGUF" if gguf else "DualCLIPLoader")
            method = getattr(loader,
                             getattr(loader, "FUNCTION",
                                     "load_clip"))
            try:
                return method(clip_file, clip2_file, type_name,
                              device)[0]
            except TypeError:
                return method(clip_file, clip2_file,
                              type_name)[0]
        loader = cls._stock(
            "CLIPLoaderGGUF" if gguf else "CLIPLoader")
        method = getattr(loader,
                         getattr(loader, "FUNCTION", "load_clip"))
        try:
            return method(clip_file, type_name, device)[0]
        except TypeError:
            return method(clip_file, type_name)[0]

    @classmethod
    def _load_vae(cls, vae_file):
        loader = cls._stock("VAELoader")
        method = getattr(loader,
                         getattr(loader, "FUNCTION", "load_vae"))
        return method(vae_file)[0]



# Sampler presets per family: steps / cfg / sampler / scheduler /
# AuraFlow shift (0 = no shift patch). These are starting points,
# not gospel — variants differ (Anima base vs Turbo, Krea Raw vs
# Turbo). Overrides are remembered per family by the JS, and a
# imageplus_family_presets.json beside this file can override any
# entry without editing code, e.g.
#   {"Anima": {"steps": 6, "cfg": 1.0, "sampler": "euler",
#              "scheduler": "sgm_uniform", "shift": 3.0}}
# Families absent here have no preset; fields stay as set.
SAMPLER_PRESETS = {
    "Krea 2": {"steps": 8, "cfg": 1.0, "sampler": "res_multistep",
               "scheduler": "simple", "shift": 0.0},
    "Z-Image": {"steps": 9, "cfg": 1.0, "sampler": "euler",
                "scheduler": "simple", "shift": 3.0},
    # Proven on Bazz's Anima finetunes: euler/simple, no shift,
    # CLIP type stable_diffusion. Documented base settings
    # (30/CFG 4.5/er_sde/shift 3) produced noise in his flow
    # combined with a lumina2 type override; his working chain
    # is the default here.
    "Anima": {"steps": 20, "cfg": 6.0, "sampler": "euler",
              "scheduler": "simple", "shift": 0.0},
    "Qwen Image": {"steps": 30, "cfg": 4.0, "sampler": "euler",
                   "scheduler": "simple", "shift": 3.0},
    "Qwen Image 2.1": {"steps": 30, "cfg": 4.0,
                       "sampler": "euler",
                       "scheduler": "simple", "shift": 3.0},
    "MOSS Image": {"steps": 50, "cfg": 3.0, "sampler": "euler",
                   "scheduler": "simple", "shift": 5.0},
    "Flux.2 Klein": {"steps": 4, "cfg": 1.0, "sampler": "euler",
                     "scheduler": "simple", "shift": 0.0},
    "Flux.1": {"steps": 20, "cfg": 1.0, "sampler": "euler",
               "scheduler": "simple", "shift": 0.0},
    "Chroma": {"steps": 30, "cfg": 4.0, "sampler": "euler",
               "scheduler": "simple", "shift": 0.0},
    "SDXL": {"steps": 25, "cfg": 7.0, "sampler": "dpmpp_2m",
             "scheduler": "karras", "shift": 0.0},
    "SD 1.5": {"steps": 25, "cfg": 7.0,
               "sampler": "euler_ancestral",
               "scheduler": "normal", "shift": 0.0},
}


def family_preset(base_model):
    """Sampler preset for a family, config file winning over the
    built-in table. Read fresh each call so editing the JSON
    takes effect without a restart. None if no preset."""
    preset = dict(SAMPLER_PRESETS.get(base_model) or {})
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "imageplus_family_presets.json")
    try:
        with open(path, encoding="utf-8") as f:
            overrides = json.load(f)
        if isinstance(overrides, dict) and isinstance(
                overrides.get(base_model), dict):
            preset.update(overrides[base_model])
    except Exception:
        pass
    return preset or None


def _sampler_options():
    try:
        import comfy.samplers
        return (list(comfy.samplers.KSampler.SAMPLERS),
                list(comfy.samplers.KSampler.SCHEDULERS))
    except Exception:
        return (["euler", "er_sde", "res_multistep", "dpmpp_2m",
                 "euler_ancestral"],
                ["simple", "normal", "karras", "sgm_uniform",
                 "beta"])


class ImagePlusFamilySamplerNode:
    """KSampler Adv shape, but steps/cfg/sampler/scheduler/shift
    follow the model family — the settings half of the pairing
    the Family Loader handles for encoder/VAE. Wire the Cycler's
    base_model output to base_model_in and both nodes switch
    together. Shift > 0 applies ModelSamplingAuraFlow internally,
    which families like Anima and Z-Image need and Krea does not.
    """

    @classmethod
    def INPUT_TYPES(cls):
        samplers, schedulers = _sampler_options()
        return {
            "required": {
                "model": ("MODEL",),
                "vae": ("VAE",),
                "positive": ("CONDITIONING",),
                "negative": ("CONDITIONING",),
                "base_model": (list(_families()), {
                    "default": "Krea 2",
                    "tooltip": "Family whose sampler preset "
                               "fills steps/cfg/sampler/"
                               "scheduler/shift. Overridden by "
                               "base_model_in when connected.",
                }),
                "image_in": ("BOOLEAN", {"default": False}),
                "width": ("INT", {"default": 1024, "min": 64,
                                  "max": 16384, "step": 8}),
                "height": ("INT", {"default": 1024, "min": 64,
                                   "max": 16384, "step": 8}),
                "batch_size": ("INT", {"default": 1, "min": 1,
                                       "max": 4096}),
                "seed": ("INT", {"default": 0, "min": 0,
                                 "max": 0xffffffffffffffff,
                                 "control_after_generate": True}),
                "steps": ("INT", {"default": 8, "min": 1,
                                  "max": 10000}),
                "cfg": ("FLOAT", {"default": 1.0, "min": 0.0,
                                  "max": 100.0, "step": 0.1,
                                  "round": 0.01}),
                "sampler_name": (samplers,),
                "scheduler": (schedulers,),
                "shift": ("FLOAT", {
                    "default": 0.0, "min": 0.0, "max": 20.0,
                    "step": 0.1, "round": 0.01,
                    "tooltip": "ModelSamplingAuraFlow shift "
                               "applied internally. 0 = none. "
                               "Anima/Z-Image need 3, Krea 0.",
                }),
                "denoise": ("FLOAT", {"default": 1.0, "min": 0.0,
                                      "max": 1.0, "step": 0.01}),
            },
            "optional": {
                "image": ("IMAGE",),
                "base_model_in": ("STRING", {
                    "forceInput": True,
                    "tooltip": "Connect the Model Cycler's "
                               "base_model output; sampler "
                               "settings follow the loaded "
                               "family.",
                }),
            },
        }

    RETURN_TYPES = ("LATENT", "VAE", "STRING")
    RETURN_NAMES = ("samples", "vae", "info")
    FUNCTION = "sample"
    CATEGORY = "imageplus"

    def sample(self, model, vae, positive, negative, base_model,
               image_in=False, width=1024, height=1024,
               batch_size=1, seed=0, steps=8, cfg=1.0,
               sampler_name="euler", scheduler="simple",
               shift=0.0, denoise=1.0, family_picks_json="",
               image=None, base_model_in=None):
        auto_family = _family_from_string(base_model_in)
        if str(base_model_in or "").strip():
            if auto_family is None:
                raise RuntimeError(
                    f"ImagePlus Family Sampler: connected "
                    f"base_model '{base_model_in}' is not a known "
                    "family. Disconnect base_model_in and set "
                    "sampler fields manually for it.")
            if auto_family != base_model:
                # Widget fields belong to the dropdown family;
                # use the auto family's remembered picks, else
                # its preset, else leave fields and say so.
                picks = {}
                try:
                    picks = json.loads(family_picks_json or "{}")
                except Exception:
                    picks = {}
                saved = picks.get(auto_family) or family_preset(
                    auto_family)
                if saved:
                    steps = saved.get("steps", steps)
                    cfg = saved.get("cfg", cfg)
                    sampler_name = saved.get("sampler",
                                             sampler_name)
                    scheduler = saved.get("scheduler", scheduler)
                    shift = saved.get("shift", shift)
                else:
                    print(f"[ImagePlus Family Sampler] no preset "
                          f"for {auto_family}; keeping widget "
                          "sampler settings")
            base_model = auto_family

        samplers, schedulers = _sampler_options()
        if sampler_name not in samplers:
            print(f"[ImagePlus Family Sampler] unknown sampler "
                  f"'{sampler_name}', using euler")
            sampler_name = "euler"
        if scheduler not in schedulers:
            print(f"[ImagePlus Family Sampler] unknown scheduler "
                  f"'{scheduler}', using simple")
            scheduler = "simple"

        import nodes

        def stock(name):
            # ModelSamplingAuraFlow lives in comfy_extras, not
            # the core nodes module; NODE_CLASS_MAPPINGS is the
            # reliable lookup for every stock node.
            cls = getattr(nodes, name, None) or \
                nodes.NODE_CLASS_MAPPINGS.get(name)
            if cls is None:
                raise RuntimeError(
                    f"ImagePlus Family Sampler: stock node "
                    f"{name} not available in this ComfyUI build.")
            return cls()

        if shift and float(shift) > 0:
            patcher = stock("ModelSamplingAuraFlow")
            # FUNCTION is "patch_aura" in current ComfyUI, not
            # "patch"; call whatever the class declares.
            method = getattr(patcher,
                             getattr(patcher, "FUNCTION", "patch"))
            model = method(model, float(shift))[0]
        if image_in and image is not None:
            latent = stock("VAEEncode").encode(vae, image)[0]
        else:
            latent = stock("EmptyLatentImage").generate(
                int(width), int(height), int(batch_size))[0]
        def _shape(cond):
            try:
                tensor = cond[0][0]
                pooled = cond[0][1].get("pooled_output")
                return (tuple(tensor.shape),
                        tuple(pooled.shape)
                        if pooled is not None else None)
            except Exception:
                return None
        print(f"[ImagePlus Family Sampler] latent "
              f"{tuple(latent['samples'].shape)} "
              f"positive {_shape(positive)} "
              f"negative {_shape(negative)} "
              f"model {type(model).__name__}")
        samples = nodes.common_ksampler(
            model, int(seed), int(steps), float(cfg),
            sampler_name, scheduler, positive, negative, latent,
            denoise=float(denoise))[0]
        info = (f"{base_model}: {int(steps)} steps, CFG "
                f"{float(cfg):g}, {sampler_name}/{scheduler}"
                + (f", shift {float(shift):g}"
                   if shift and float(shift) > 0 else ""))
        print(f"[ImagePlus Family Sampler] {info}")
        return {
            "result": (samples, vae, info),
            "ui": {"imageplus_family": [base_model, info]},
        }


# --- Backend route: resolve a family against installed files ------
# Registered at import time, guarded so the file still imports
# outside ComfyUI (tests, tooling), where there is no server.
try:
    from server import PromptServer
    from aiohttp import web

    if PromptServer.instance is not None:
        @PromptServer.instance.routes.get("/imageplus_family/resolve")
        async def _imageplus_family_resolve(request):
            family = request.query.get("base_model", "")
            if family not in _families():
                return web.json_response(
                    {"error": f"unknown family '{family}'"},
                    status=400)
            return web.json_response({
                "base_model": family,
                **resolve_family(family),
                "preset": family_preset(family),
            })
except Exception as _route_error:  # noqa: BLE001 - import-time guard
    print(f"[ImagePlus Family Loader] route not registered: "
          f"{_route_error}")
