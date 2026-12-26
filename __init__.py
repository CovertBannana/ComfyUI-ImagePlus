from .imageplus_inspector_backend import (
    ImagePlusInspectorNode,
    ImagePlusPromptNode,
    ImagePlusKSamplerAdvNode,
)

from .imageplus_model_cycler import ImagePlusModelCyclerNode

from .imageplus_save_image import ImagePlusSaveImageNode

from .imageplus_family_loader import (
    ImagePlusFamilyLoaderNode,
    ImagePlusFamilySamplerNode,
)

NODE_CLASS_MAPPINGS = {
    "ImagePlusInspectorNode": ImagePlusInspectorNode,
    "ImagePlusPromptNode": ImagePlusPromptNode,
    "ImagePlusKSamplerAdvNode": ImagePlusKSamplerAdvNode,
    "ImagePlusModelCyclerNode": ImagePlusModelCyclerNode,
    "ImagePlusSaveImageNode": ImagePlusSaveImageNode,
    "ImagePlusFamilyLoaderNode": ImagePlusFamilyLoaderNode,
    "ImagePlusFamilySamplerNode": ImagePlusFamilySamplerNode,
}

NODE_DISPLAY_NAME_MAPPINGS = {
    "ImagePlusInspectorNode": "ImagePlus Inspector",
    "ImagePlusPromptNode": "ImagePlus Prompt",
    "ImagePlusKSamplerAdvNode": "ImagePlus KSampler Adv",
    "ImagePlusModelCyclerNode": "ImagePlus Model Cycler",
    "ImagePlusSaveImageNode": "ImagePlus Save Image",
    "ImagePlusFamilyLoaderNode": "Model Family Loader",
    "ImagePlusFamilySamplerNode": "Model Family Sampler",
}

WEB_DIRECTORY = "./js"

__all__ = [
    "NODE_CLASS_MAPPINGS",
    "NODE_DISPLAY_NAME_MAPPINGS",
    "WEB_DIRECTORY",
]
