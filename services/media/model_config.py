"""Shared, GPU-independent model selection and generation geometry."""


def model_kind(kind, has_images, config):
    if kind == "video" and has_images:
        return "video_image"
    if kind == "image" and has_images and "image_edit" in config:
        return "image_edit"
    return kind


def dimensions(spec, aspect, reference_size=None):
    if aspect != "source":
        return tuple(spec["sizes"][aspect])
    if not reference_size:
        return tuple(spec["sizes"]["landscape"])
    # Bound total pixels as well as each edge, including extreme panoramas.
    ratio = reference_size[0] / reference_size[1]
    area = spec["sizes"]["landscape"][0] * spec["sizes"]["landscape"][1]
    width = min(1536, max(256, round((area * ratio) ** 0.5 / 32) * 32))
    height = min(1536, max(256, round((area / ratio) ** 0.5 / 32) * 32))
    while width * height > area:
        if width >= height:
            width -= 32
        else:
            height -= 32
    return width, height
