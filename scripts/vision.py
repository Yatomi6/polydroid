import sys, json, base64, cv2, numpy as np
from PIL import Image
from io import BytesIO

s = json.load(sys.stdin)


def load(value):
    im = Image.open(BytesIO(base64.b64decode(value, validate=True)))
    if im.width * im.height > 20000000:
        raise ValueError()
    return np.array(im.convert("RGB"))


image = load(s["image"])
if s["kind"] == "pixel":
    rgb = np.array(list(bytes.fromhex(s["value"][1:])))
    print(json.dumps(bool(np.max(np.abs(image[s["y"], s["x"]] - rgb)) <= 12)))
else:
    template = load(s["value"])
    h, w = template.shape[:2]
    if h > image.shape[0] or w > image.shape[1]:
        raise ValueError()
    result = cv2.matchTemplate(image, template, cv2.TM_SQDIFF_NORMED)
    score, _, (x, y), _ = cv2.minMaxLoc(result)
    print(json.dumps([x + w // 2, y + h // 2] if score < 0.035 else False))
