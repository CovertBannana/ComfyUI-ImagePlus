"""ImagePlus Save Image node.

The standard ComfyUI Save Image node, plus two info lines shown in
the node above the preview: the model the image was
generated with, any LoRA models used, and the sampler /
scheduler under it.

No extra wiring: the node reads the queued workflow graph (the
hidden PROMPT input) and traces back from its own image input —
through the VAE decode to the sampler that produced the latent,
then to whatever fed that sampler's model input. That covers the
ImagePlus KSampler Adv and Model Cycler nodes, the stock KSampler
and checkpoint / UNET loaders, and LoRA or model-patch nodes sitting
in between. Anything that cannot be found is simply left out; when
nothing is found, no info is sent and no lines are shown.

Saving itself is the stock SaveImage implementation, inherited
unchanged, with the embedded PNG metadata trimmed of frontend
bookkeeping that is not generation data: the model-hash registry
(extra.anomalous_hashes), per-node is_changed state blobs, and
this node's own previous-run info lines. The prompt and workflow
themselves are kept, so the image still reproduces. The info
lines are display-only — they are not written into the image
or the filename.
"""

import copy
import re

try:
    from nodes import SaveImage
except Exception:  # importable outside ComfyUI (tests, tooling)
    SaveImage = object


# Input names that carry a model filename on common loader nodes.
_MODEL_NAME_KEYS = (
    "ckpt_name",
    "unet_name",
    "model_name",
    "model_path",
    "checkpoint_name",
)

# When tracing back from the save node, follow these inputs first:
# they are the path the image actually travelled. Other link inputs
# (conditioning, CLIP, VAE, ...) are followed afterwards, so a
# sampler is still found when the image passed through pipe or
# batch nodes, but the connected sampler wins over an unrelated one.
_TRACE_PRIORITY = (
    "images",
    "image",
    "samples",
    "latent",
    "latent_image",
    "model",
)


def _is_link(value):
    """A prompt-graph link is [node_id, output_slot]."""
    return (
        isinstance(value, (list, tuple))
        and len(value) == 2
        and isinstance(value[1], int)
        and isinstance(value[0], (str, int))
    )


def _inputs(prompt, node_id):
    node = prompt.get(str(node_id)) if isinstance(prompt, dict) else None
    if not isinstance(node, dict):
        return {}
    inputs = node.get("inputs")
    return inputs if isinstance(inputs, dict) else {}


def _class_type(prompt, node_id):
    node = prompt.get(str(node_id)) if isinstance(prompt, dict) else None
    if not isinstance(node, dict):
        return ""
    return str(node.get("class_type") or "")


def _ordered_link_inputs(inputs):
    """Link inputs of a node, image-path inputs first."""
    links = [(name, value) for name, value in inputs.items()
             if _is_link(value)]

    def rank(item):
        name = item[0]
        return (_TRACE_PRIORITY.index(name)
                if name in _TRACE_PRIORITY else len(_TRACE_PRIORITY))

    return sorted(links, key=rank)


def _sampler_info(prompt, node_id):
    """(sampler, scheduler) if this node is a sampler, else None.

    Covers nodes carrying sampler_name / scheduler widget values
    (stock KSampler and KSamplerAdvanced, ImagePlus KSampler Adv)
    and SamplerCustomAdvanced, whose sampler and scheduler arrive
    over links from KSamplerSelect / BasicScheduler style nodes.
    """
    inputs = _inputs(prompt, node_id)
    sampler = inputs.get("sampler_name")
    scheduler = inputs.get("scheduler")
    if isinstance(sampler, str) and sampler:
        return sampler, scheduler if isinstance(scheduler, str) else None

    if _is_link(inputs.get("sampler")):
        select_inputs = _inputs(prompt, inputs["sampler"][0])
        sampler = select_inputs.get("sampler_name")
        if isinstance(sampler, str) and sampler:
            scheduler = None
            if _is_link(inputs.get("sigmas")):
                sigmas_inputs = _inputs(prompt, inputs["sigmas"][0])
                value = sigmas_inputs.get("scheduler")
                if isinstance(value, str) and value:
                    scheduler = value
            return sampler, scheduler

    return None


def _cycler_model(inputs):
    """The Model Cycler's current model, as the cycler computes it."""
    selected = inputs.get("selected_models")
    if not isinstance(selected, str):
        return None
    names = [line.strip() for line in selected.splitlines() if line.strip()]
    if not names:
        return None
    try:
        index = int(inputs.get("model_index") or 0)
    except (TypeError, ValueError):
        index = 0
    return names[index % len(names)]


def _model_name(prompt, node_id):
    """Model filename if this node loads one, else None."""
    inputs = _inputs(prompt, node_id)
    if "selected_models" in inputs:
        return _cycler_model(inputs)
    for key in _MODEL_NAME_KEYS:
        value = inputs.get(key)
        if isinstance(value, str) and value:
            return value
    return None


def _find_sampler(prompt, save_node_id):
    """Trace back from the save node to the sampler that fed it.

    Returns (sampler_node_id, sampler, scheduler) or None.
    """
    start = _inputs(prompt, save_node_id).get("images")
    if not _is_link(start):
        return None

    visited = set()
    stack = [str(start[0])]
    while stack:
        node_id = stack.pop()
        if node_id in visited:
            continue
        visited.add(node_id)

        info = _sampler_info(prompt, node_id)
        if info is not None:
            return node_id, info[0], info[1]

        # Push in reverse so the highest-priority link is
        # explored first.
        for _name, link in reversed(_ordered_link_inputs(
                _inputs(prompt, node_id))):
            stack.append(str(link[0]))

    return None


def _lora_entries(inputs):
    """LoRAs applied by one node, as {name, strength} dicts.

    Covers the stock LoRA loaders (lora_name + strength_model),
    stack-style loaders whose entries arrive as lora_1, lora_2, ...
    dicts with on / lora / strength fields, and LoRA Manager style
    loaders that store the stack as <lora:name:strength> tags in a
    text field.
    """
    entries = []

    for value in inputs.values():
        if not isinstance(value, str) or "<lora:" not in value:
            continue
        for match in re.finditer(
                r"<lora:([^:>]+?)(?::([0-9]*\.?[0-9]+))?>", value):
            entry = {"name": match.group(1).strip()}
            if match.group(2):
                entry["strength"] = float(match.group(2))
            entries.append(entry)

    name = inputs.get("lora_name")
    if isinstance(name, str) and name:
        strength = inputs.get("strength_model", inputs.get("strength"))
        entry = {"name": name}
        if isinstance(strength, (int, float)):
            entry["strength"] = strength
        entries.append(entry)

    for key in sorted(inputs):
        if not key.startswith("lora_") or key == "lora_name":
            continue
        value = inputs[key]
        if not isinstance(value, dict) or value.get("on") is False:
            continue
        name = value.get("lora")
        if not isinstance(name, str) or not name or name == "None":
            continue
        entry = {"name": name}
        strength = value.get("strength")
        if isinstance(strength, (int, float)):
            entry["strength"] = strength
        entries.append(entry)

    return entries


def _find_model(prompt, sampler_node_id):
    """Follow the sampler's model input back to the loader.

    Returns (model_name, loras) with LoRAs in application order —
    the one closest to the base model first.
    """
    link = _inputs(prompt, sampler_node_id).get("model")
    visited = set()
    groups = []
    model = None
    while _is_link(link):
        node_id = str(link[0])
        if node_id in visited:
            break
        visited.add(node_id)

        inputs = _inputs(prompt, node_id)
        entries = _lora_entries(inputs)

        # A separate stack node feeding lora_stack holds the tags.
        stack_link = inputs.get("lora_stack")
        stack_visited = set()
        while _is_link(stack_link):
            stack_id = str(stack_link[0])
            if stack_id in stack_visited:
                break
            stack_visited.add(stack_id)
            stack_inputs = _inputs(prompt, stack_id)
            entries.extend(_lora_entries(stack_inputs))
            stack_link = stack_inputs.get("lora_stack")

        if entries:
            groups.append(entries)

        model = _model_name(prompt, node_id)
        if model:
            break

        # LoRA loaders, model-sampling patches and similar pass the
        # model through their own "model" input; keep following it.
        link = inputs.get("model")

    # Groups were collected sampler-backwards; reverse the groups
    # for application order, keeping each group's internal order.
    loras = [entry for group in reversed(groups) for entry in group]
    return model, loras


def extract_save_info(prompt, save_node_id):
    """Info dict for the display lines, or None when nothing found.

    Keys are only present for values that were actually found, so
    the frontend shows exactly the lines it has data for.
    """
    if not isinstance(prompt, dict) or save_node_id is None:
        return None

    found = _find_sampler(prompt, save_node_id)
    if found is None:
        return None
    sampler_node_id, sampler, scheduler = found

    info = {}
    model, loras = _find_model(prompt, sampler_node_id)
    if model:
        info["model"] = model
    if loras:
        info["loras"] = loras
    if sampler:
        info["sampler"] = sampler
    if scheduler:
        info["scheduler"] = scheduler
    return info or None



def _trim_workflow_garbage(value):
    """Drop frontend bookkeeping from an embedded workflow copy."""
    if isinstance(value, dict):
        extra = value.get("extra")
        if isinstance(extra, dict):
            extra.pop("anomalous_hashes", None)
        properties = value.get("properties")
        if isinstance(properties, dict):
            # Previous run's display lines; stale in a saved image.
            properties.pop("imageplus_save_info", None)
        for child in value.values():
            _trim_workflow_garbage(child)
    elif isinstance(value, list):
        for child in value:
            _trim_workflow_garbage(child)


def sanitize_png_metadata(prompt, extra_pnginfo):
    """Copies of prompt/extra_pnginfo with non-generation data cut.

    The frontend embeds a model-hash registry and per-node state
    blobs in every saved PNG. None of it describes this image, it
    bloats the file, and state blobs can carry page URLs and prompt
    text from earlier work. The prompt graph and workflow stay, so
    dragging the image back into ComfyUI still reproduces it.
    """
    clean_prompt = copy.deepcopy(prompt)
    if isinstance(clean_prompt, dict):
        for node in clean_prompt.values():
            if isinstance(node, dict):
                node.pop("is_changed", None)

    clean_extra = copy.deepcopy(extra_pnginfo)
    if isinstance(clean_extra, dict):
        _trim_workflow_garbage(clean_extra)

    return clean_prompt, clean_extra


class ImagePlusSaveImageNode(SaveImage):
    """Stock Save Image plus model / sampler info lines."""

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "images": ("IMAGE", {"tooltip": "The images to save."}),
                "filename_prefix": ("STRING", {
                    "default": "ComfyUI",
                    "tooltip": "The prefix for the file to save. This may "
                               "include formatting information such as "
                               "%date:yyyy-MM-dd% or "
                               "%Empty Latent Image.width% to include "
                               "values from nodes.",
                }),
            },
            "hidden": {
                "prompt": "PROMPT",
                "extra_pnginfo": "EXTRA_PNGINFO",
                "unique_id": "UNIQUE_ID",
            },
        }

    CATEGORY = "imageplus"
    DESCRIPTION = (
        "Saves images like the standard Save Image node, with the "
        "model, LoRA and sampler / scheduler shown above the preview."
    )
    SEARCH_ALIASES = ["save", "save image", "export image",
                      "output image", "write image", "download"]

    def save_images(self, images, filename_prefix="ComfyUI",
                    prompt=None, extra_pnginfo=None, unique_id=None):
        try:
            clean_prompt, clean_extra = sanitize_png_metadata(
                prompt, extra_pnginfo)
        except Exception:
            clean_prompt, clean_extra = prompt, extra_pnginfo

        result = super().save_images(
            images, filename_prefix, clean_prompt, clean_extra)

        # Info lines are a display extra; never let them break a save.
        try:
            info = extract_save_info(prompt, unique_id)
        except Exception:
            info = None
        if info:
            result.setdefault("ui", {})["imageplus_save_info"] = [info]

        return result
