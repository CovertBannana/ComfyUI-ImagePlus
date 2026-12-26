# ComfyUI ImagePlus v1.4.4

A small ComfyUI node pack for image-to-image work, with an easy switch back to text-to-image. It combines CivitAI image inspection, local image upload, metadata and prompt extraction, prompt conditioning, and workflow helper nodes, so a typical workflow needs fewer separate loader, encode, and latent nodes.

ImagePlus is the unified successor to [ComfyUI CivitAI ImagePlus](https://github.com/CovertBannana/ComfyUI_CivitAI_ImagePlus).

## Nodes

- **ImagePlus Inspector** — browse, fetch, upload, preview, and inspect images
- **ImagePlus Prompt** — turn extracted prompts into conditioning, with model/VAE pass-through
- **ImagePlus KSampler Adv** — sample from an input image or an empty latent, toggled in one node
- **ImagePlus Model Cycler** — tick a list of models and cycle through them on each Queue
- **ImagePlus Save Image** — standard Save Image, with the model and sampler / scheduler shown in the node *(new in v1.4)*
- **Model Family Loader** — picks the right text encoder(s), CLIP type and VAE for a model family, auto-switching from the Model Cycler *(new in v1.4.4)*
- **Model Family Sampler** — per-family steps/CFG/sampler/scheduler/shift presets, auto-switching from the Model Cycler *(new in v1.4.4)*

The nodes also work with standard ComfyUI nodes; they do not have to be used only with each other.

## What's new in v1.4.4

- **Model Family Loader + Model Family Sampler:** wire the Model Cycler's `base_model` output to both nodes and encoder, VAE and sampler settings switch automatically per queued model — Krea 2, Z-Image, Qwen Image, MOSS, Anima, SDXL, SD1.5 and more. Defaults resolve against your installed files; per-family overrides are remembered in the workflow. Checkpoint baked CLIP/VAE pass through (toggleable). Sampler shift defaults to 0 and is set from preset for families that need it.
- **Customisation:** copy `imageplus_family_config.json.example` / `imageplus_family_presets.json.example` to `.json` to override choices or add families; updates never overwrite your copies.
- **Prompt node** encodes through the scheduled conditioning path like stock CLIPTextEncode (fixes noise with some encoders, e.g. Anima).
- **Save Image** records prompt text plus a standard `parameters` chunk in PNG metadata, with the family/settings actually run, and keeps model info correct across tab switches.
- **Model Cycler** gained baked `clip`/`vae` outputs; the `model_name` output was removed (rewire to `base_model`).
- Example: `Example_workflows/Model_Family_switch_basic.json` with notes in the workflow.

## What's new in v1.4

- **v1.4.3:** Bug fixes. Inspector now shows the actual model filename (not just the base-model type) and lists LoRAs with strengths for local images. Save Image keeps its info lines when switching tabs, and trims frontend bookkeeping (model-hash registry, node state blobs) out of saved PNG metadata.
- **v1.4.2:** Save Image lists the LoRA models used, with strengths, stacked between the model and sampler lines.
- **v1.4.1:** Save Image info lines sit above the preview, under the filename prefix.

- **Save Image node:** saves like the standard Save Image node and shows two info lines in the node — the model the image was generated with, and the sampler / scheduler under it. No extra wiring: it traces the workflow back from its image input, so it works with the Model Cycler and KSampler Adv as well as stock loaders and samplers. When nothing can be traced, no lines are shown.
Why, to allow for easier viewing of image generation information when using large workflows, keeps workflows tidy without the need to scroll back across to inspect model used information.
Especially useful when using model cycler nodes.

## What's new in v1.3

- **Model Cycler node:** pick models with checkboxes from your `checkpoints` or `diffusion_models` folders and cycle through them — increment (loop), decrement, fixed, or randomize. Filter by base model or search. A “Next run: N of M” line shows which model loads next.
- **Tooltips** across the pack, including the cycler, Prompt, and KSampler Adv nodes.
- **Layout fixes:** fresh cycler and Inspector nodes open at a usable size, with no clipped model list, overlapping labels, or cut-short URL field.
- Quieter console logging when filtering the model list.

An example workflow is in Example_workflows/Model_Cycler_T2I.json.

## Installation

Clone into your ComfyUI `custom_nodes` folder, then restart ComfyUI:

```bat
cd ComfyUI\custom_nodes
git clone https://github.com/CovertBannana/ComfyUI-ImagePlus.git
```

Requirements: `aiohttp>=3.9.0`. ComfyUI normally provides `torch`, `numpy`, and `Pillow`.

GGUF models in the Model Cycler also need [ComfyUI-GGUF](https://github.com/city96/ComfyUI-GGUF) installed.

## Optional CivitAI API key

To use a CivitAI API key, put it in a file named `api_key.txt` inside the node folder. Do not commit or share that file.

Favourites and recent imports are stored locally in `favourites.json` and `recent.json` in the node folder.

## ImagePlus Inspector

Browse CivitAI, fetch an image/post URL, or upload and drag/drop a local image. Preview it with its dimensions, inspect its metadata, and extract its prompts.

Outputs:

- `image` — IMAGE, for downstream image or img2img workflows
- `positive` — final positive prompt, including any Trigger Words input
- `negative` — extracted negative prompt
- `info` — filtered metadata/info string

Favourite images for later reuse, and use the automatic Recent Imports list. Both lists can be managed in the node, and are saved to the JSON files above.

## ImagePlus Prompt

Takes `model`, `clip`, and `vae` inputs, plus an optional `trigger_words` STRING input — for example from a STRING node or a LoRA Manager trigger-word output.

Outputs:

- `model` and `vae` — pass-through
- `positive_conditioning` and `negative_conditioning` — for a KSampler
- `positive_prompt` and `negative_prompt` — the actual prompt strings used, including trigger words

Typical wiring: Checkpoint Loader → ImagePlus Prompt → ImagePlus KSampler Adv, with the Prompt node's conditioning outputs feeding the sampler's positive and negative inputs.

## ImagePlus KSampler Adv

Combines the usual img2img/txt2img latent setup with sampling, replacing separate VAE Encode, Empty Latent Image, and latent switch nodes.

- `image_in` on: encodes the connected `image` through the connected VAE, then samples. Typical img2img denoise is below 1.0, for example 0.35 to 0.75.
- `image_in` off: creates an empty latent from `width`, `height`, and `batch_size`, then samples. Typical txt2img denoise is 1.0.

Denoise is not changed automatically; you control it.

Inputs: `model`, `vae`, `positive`, `negative`, `image_in`, `width`, `height`, `batch_size`, `seed`, `steps`, `cfg`, `sampler_name`, `scheduler`, `denoise`, and optional `image`.

Outputs: `samples` (latent, for VAE Decode) and `vae` (pass-through).

## ImagePlus Model Cycler

Tick the models you want, then Queue. Each Queue loads one model and steps to the next, so queue once per model to run them all. A larger KSampler batch size does not cycle models — one generation uses one model.

- Choose `checkpoints` or `diffusion_models`. Models ComfyUI already detects are listed, including extra model paths.
- Filter by `base_model` or search. Filtering matches the model's architecture or its filename/subfolder, and falls back to the filename when the architecture cannot be read.
- `model_index` is the position in the checked list, starting at 0 for the first model. The control-after-generate dropdown beside it sets the mode: increment (loop), decrement, fixed, or randomize.
- Fixed mode allows only one selected model.
- Settings survive switching workflows and back.
- Output is MODEL only, for feeding a sampler or ImagePlus Prompt.
- GGUF models in `diffusion_models` load through ComfyUI-GGUF.

## ImagePlus Save Image

The standard Save Image node — same filename prefix, same PNG metadata — plus two info lines in the node after a save: the model filename, and the sampler / scheduler under it. Handy in large workflows, and with the Model Cycler, where the model changes every Queue. The lines are display-only; they are not written into the image or the filename. If the model or sampler cannot be traced from the workflow, that line is simply left out.

## Licence

MIT. See `LICENSE` for details.
