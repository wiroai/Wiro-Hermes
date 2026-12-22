"""The price shown before a run is the one Wiro AI bills, on the live price lists that count files."""

from __future__ import annotations

import itertools
import json
from pathlib import Path

import pytest
from conftest import media_plugin
from fake_wiro import item

pricing = media_plugin.pricing
_FILE = Path(__file__).resolve().parent / "models_priced_by_files.json"
MODELS = {model["slug"]: model for model in json.loads(_FILE.read_text(encoding="utf-8"))["models"]}
LEFT_OUT = object()


def urls(count: int) -> list[str]:
    return [f"https://example.com/{index}.png" for index in range(count)]


def values_of(field: dict) -> list:
    """What a run can hold for a setting: nothing, every value it takes, and those just outside its limits."""
    if field["type"] == "combinefileinput":
        return [LEFT_OUT, "", urls(1)[0], *(urls(count) for count in range(1, field["maxinputlength"] + 2))]
    if field.get("options"):
        return [LEFT_OUT, *(option["value"] for option in field["options"])]
    low, high = int(field["minvalue"]), int(field["maxvalue"])
    numbers = [low, (low + high) // 2, high] if high - low > 10 else range(low - 1, high + 2)
    return [LEFT_OUT, "", *map(str, numbers)]


def billed(rows: list[dict], fields: list[dict], run: dict) -> dict | None:
    """The row Wiro AI bills: of the rows that fit the run, the first of those that ask for the most files."""
    held = {field["id"]: field.get("defaultvalue") for field in fields} | run

    def asked(wanted: str) -> int | None:
        return int(wanted.removeprefix("QUANTITY:")) if wanted.startswith("QUANTITY:") else None

    def fits(key: str, wanted: str) -> bool:
        value = held[key]
        if asked(wanted) is None:
            return value == wanted
        return (len(value) if isinstance(value, list) else bool(value)) >= asked(wanted)

    fitting = [row for row in rows if all(fits(key, wanted) for key, wanted in row["inputs"].items())]
    files = [sum(asked(wanted) or 0 for wanted in row["inputs"].values()) for row in fitting]
    return fitting[files.index(max(files))] if fitting else None


@pytest.mark.parametrize("slug", MODELS)
def test_expected_price_uses_the_billed_row_for_every_setting(slug):
    model = MODELS[slug]
    fields = model["parameters"][0]["items"]
    # Priced 1, 2, 3...: the price tells which row it came from, also where two rows cost the same.
    rows = [{"inputs": row["inputs"], "price": index, "priceMethod": "per-run"}
            for index, row in enumerate(model["dynamicprice"], 1)]
    detail = {"parameters": model["parameters"], "dynamicprice": rows}
    wrong = []
    for values in itertools.product(*map(values_of, fields)):
        run = {field["id"]: value for field, value in zip(fields, values) if value is not LEFT_OUT}
        row = billed(rows, fields, run)
        price = pricing.expected_price(detail, run)
        if price != (row and row["price"]):
            wrong.append((run, price, row))
    assert not wrong[:3], f"{len(wrong)} settings are priced by another row"


@pytest.mark.parametrize(("slug", "run", "price"), [
    ("qwen/qwen-image-2-1", {}, 0.03),
    ("qwen/qwen-image-2-1", {"aspectRatio": "16:9"}, 0.04),
    ("qwen/qwen-image-2-1", {"inputImage": urls(1)}, 0.05),
    ("qwen/qwen-image-2-1", {"inputImage": urls(3)}, 0.05),
    ("qwen/qwen-image-2-1", {"inputImage": urls(1), "aspectRatio": "auto", "width": 0, "height": 0}, 0.05),
    ("qwen/qwen-image-2-1", {"inputImage": urls(1), "aspectRatio": "16:9"}, 0.13),
    ("qwen/qwen-image-2-1", {"inputImage": urls(1), "aspectRatio": "16:9", "samples": 4}, 0.52),
    ("bytedance/seedream-v5-pro", {"inputImage": urls(3), "resolution": "2k"}, 0.096),
    ("sensenova/sensenova-u1-6-8b-vqa", {"inputImage": urls(5), "max_new_tokens": "4096"}, 0.45),
    ("wiro/speech-restoration", {"inputAudio": urls(1)}, None),  # per second of input audio
])
def test_expected_price_in_dollars(slug, run, price):
    assert pricing.expected_price(MODELS[slug], run) == price


@pytest.mark.parametrize(("price", "fee", "run", "charge"), [
    (0.006, 0.01, {"samples": "1"}, 0.006),
    (0.006, 0.01, {"inputImage": ["a.png"], "samples": "1"}, 0.016),
    (0.006, 0.01, {"inputImage": ["a.png", "b.png"], "samples": 3}, 0.078),
    # A mask and a markup are not input images.
    (0.025, 0.01, {"inputImage": ["a.png"], "inputImageMask": ["m.png"], "inputImageMarkup": ["k.png"], "samples": "2"}, 0.07),
    (0.025, 0.01, {"inputImage": ["a.png"], "inputImageUrl": "https://x.test/1.png,https://x.test/2.png", "samples": "1"}, 0.055),
    (0.025, 0.01, {"inputImage": ["", " ", "a.png"], "samples": "1"}, 0.035),
    (0.025, 0.01, {"inputImage": "https://x.test/1.png", "samples": "2"}, 0.07),
    (0.025, 0.01, {"inputImage": ["a.png", "a.png"], "samples": "1"}, 0.045),
    (0.03, None, {"inputImage": ["a.png", "b.png"], "samples": "2"}, 0.06),
    (0.05, 0.01, {"inputImage": ["a.png"], "n": "4"}, 0.24),
    (0.211, 0.01, {"inputImage": urls(16), "samples": "10"}, 3.71),
    # The other two fields, and one address with commas of its own.
    (0.025, 0.01, {"inputImageMultiple": ["a.png", None], "inputImageUrlMultiple": ",".join(urls(2))}, 0.055),
    (0.025, 0.01, {"inputImageUrl": "https://x.test/w_10,h_10/1.png"}, 0.035),
])
def test_each_input_image_adds_to_the_price_of_every_output_file(price, fee, run, charge):
    row = {"inputs": {}, "price": price, "priceMethod": "per-output-file"}
    detail = {"parameters": [{"items": [item(key) for key in run]}], "dynamicprice": [row | ({"priceInput": fee} if fee else {})]}
    assert pricing.expected_price(detail, run) == charge


def test_the_first_row_that_fits_is_billed_when_no_row_counts_files():
    def row(price: float, method: str = "per-run", **inputs: str) -> dict:
        return {"inputs": inputs, "price": price, "priceMethod": method}

    rows = [row(0.01, resolution="1k"), row(0.02, resolution="1k", quality="high"),
            row(0.03, "per-output-video-second", resolution="2k"), row(0.04)]
    assert pricing.expected_price({"dynamicprice": rows}, {"resolution": "1k", "quality": "high"}) == 0.01
    # Billed per second of video, so there is no price before the run: not the $0.04 of the last row.
    assert pricing.expected_price({"dynamicprice": rows}, {"resolution": "2k"}) is None
    assert pricing.expected_price({"dynamicprice": rows}, {"resolution": "4k"}) == 0.04


def test_settings_left_out_have_the_catalog_value_wiro_fills_in():
    rows = [{"inputs": {"resolution": "1k", "draft": "false"}, "price": 0.02, "priceMethod": "per-output-file"},
            {"inputs": {"inputMode": "fast"}, "price": 0.01, "priceMethod": "per-run"}]
    detail = {"dynamicprice": rows, "parameters": [{"items": [
        item("resolution", "select", False, "1k", ["1k", "2k"]), item("draft", "checkbox", False, "true", value="false"),
        item("samples", "number", False, "1"), item("inputMode", "select", False, "fast", ["fast", "slow"])]}]}
    assert pricing.expected_price(detail, {}) == 0.02
    assert pricing.expected_price(detail, {"samples": 3}) == 0.06
    # An id with "input" in it is never filled in, so the second row does not fit a run that leaves it out.
    assert pricing.expected_price(detail, {"resolution": "2k"}) is None
