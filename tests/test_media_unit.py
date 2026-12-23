"""The media plugin's pure parts: parameter mapping, prices, and the file rules."""

from __future__ import annotations

import base64
import json
import re
import subprocess

import pytest
from conftest import MEDIA_DIR, ROOT, media_plugin
from fake_wiro import GLB, JPEG, MP3, MP4, OGG, PNG, item

P = media_plugin.params
pricing = media_plugin.pricing
media = media_plugin.media


# -- parameters ---------------------------------------------------------------------------------


def test_files_go_where_each_field_type_takes_them():
    items = [item("inputImage", "combinefileinput"), item("inputAudio", "fileinput"), item("inputAudioUrl"),
             item("inputVideo", "fileinput"), item("inputDocumentMultiple", "multifileinput")]
    params: dict = {}
    P.put_files(items[0], ["u1", "u2"], params, items)
    P.put_files(items[1], ["a1"], params, items)
    P.put_files(items[3], ["v1"], params, items)
    P.put_files(items[4], ["d1", "d2"], params, items)
    assert params == {"inputImage": ["u1", "u2"], "inputAudioUrl": "a1", "inputVideo": "v1",
                      "inputDocumentUrlMultiple": "d1,d2"}
    with pytest.raises(ValueError):
        P.put_files(items[1], ["a1", "a2"], {}, items)


def test_file_limit_comes_from_maxinputlength():
    urls = ["u1", "u2", "u3"]
    capped = item("inputImage", "combinefileinput", maxinputlength=2)
    with pytest.raises(ValueError, match="at most 2 files"):
        P.put_files(capped, urls, {}, [capped])
    misspelled = item("inputImage", "combinefileinput", **{"maxinput" + "lenght": 2})
    params: dict = {}
    P.put_files(misspelled, urls, params, [misspelled])
    assert params == {"inputImage": urls}  # an item with only the old name gets no cap


def test_no_misspelled_maxinputlength():
    # Wiro's catalog names the file limit maxinputlength; no tracked file may bring back the old misspelling.
    needle = ("maxinput" + "lenght").encode()
    names = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    paths = [ROOT / name for name in names.split("\0") if name]
    found = [str(path.relative_to(ROOT)) for path in paths if path.is_file() and needle in path.read_bytes().lower()]
    assert not found, f"the misspelled file limit name is back in {found}"


def test_fill_required_uses_catalog_values_but_never_samples():
    items = [
        item("prompt", "textarea", True, "a sample prompt"),
        item("resolution", "select", True, "1k", ["1k", "2k"]),
        item("samples", "number", True, "1"),
        item("ratio", "select", True, "1:1", ["1:1", "16:9"]),
        item("inputImage", "combinefileinput", False, "https://cdn.wiro.ai/sample.jpg"),
        item("watermark", "select", True, "FALSE", ["false", "true"]),
    ]
    params, added = P.fill_required(items, {"prompt": "a fox"})
    assert params == {"prompt": "a fox", "resolution": "1k", "samples": "1", "ratio": "1:1", "watermark": "false"}
    assert "inputImage" not in params and set(added) == {"resolution", "samples", "ratio", "watermark"}
    with pytest.raises(ValueError, match="prompt"):
        P.fill_required(items, {})
    required_file = [item("inputImage", "combinefileinput", True, "https://cdn.wiro.ai/sample.jpg")]
    with pytest.raises(ValueError, match="inputImage"):
        P.fill_required(required_file, {})
    assert P.fill_required(required_file, {"inputImage": ["u"]})[0] == {"inputImage": ["u"]}
    companion = [item("inputAudio", "fileinput", True), item("inputAudioUrl")]
    assert P.fill_required(companion, {"inputAudioUrl": "u"})[0] == {"inputAudioUrl": "u"}


def test_ratio_matching():
    ratio = item("aspectRatio", "select", False, "auto", ["auto", "1:1", "3:2", "16:9", "9:16"])
    assert P.match_ratio(ratio, "16:9") == "16:9"
    assert P.match_ratio(ratio, "landscape") == "16:9"
    assert P.match_ratio(ratio, "portrait") == "9:16"
    assert P.match_ratio(ratio, "1.78:1") == "16:9"  # nearest within 15%
    assert P.match_ratio(ratio, "21:9") is None  # too far from anything offered
    assert P.match_ratio(item("size", "select", options=["1K", "2K"]), "16:9") is None


def test_number_matching_snaps_to_options_and_clamps_to_ranges():
    duration = item("duration", "select", True, "5", ["5", "10"])
    assert P.match_number(duration, 7) == "5"
    assert P.match_number(duration, 9) == "10"
    seconds = item("duration", "number", True, "5", minvalue="4", maxvalue="15")
    assert P.match_number(seconds, 30) == 15
    assert P.match_number(seconds, 6) == 6
    assert P.match_number(item("scale", "float", minvalue="1", maxvalue="10"), 4) == 4.0
    assert P.match_number(seconds, "x") is None


def test_flags_and_options():
    assert P.flag_value(item("instrumental", "select", options=["false", "true"]), True) == "true"
    assert P.flag_value(item("faceEnhance", "checkbox"), False) is False
    assert P.flag_value(item("audioSwitch", "select", options=["False", "True"]), False) == "False"
    voice = item("voice", "select", True, "alice", [{"value": "alice", "text": "Alice"}, {"value": "bill", "text": "Bill"}])
    assert P.match_option(voice, "BILL") == "bill"
    assert P.match_option(voice, "Alice") == "alice"
    assert P.match_option(voice, "nobody") is None
    assert P.match_option(item("seed"), 7) == "7"


def test_finders_pick_the_main_inputs():
    items = [item("inputImageMask", "combinefileinput"), item("inputImageLast", "combinefileinput"),
             item("startImage", "fileinput"), item("text", "textarea", True), item("inputAudio", "fileinput")]
    assert P.image_param(items)["id"] == "startImage"
    assert P.last_image_param(items)["id"] == "inputImageLast"
    assert P.text_param(items)["id"] == "text"
    assert P.media_param(items, "audio")["id"] == "inputAudio"
    assert P.media_param(items, "video") is None
    assert P.find(items, "TEXT")["id"] == "text"


def test_describe_item_hides_samples_and_shows_how_files_are_passed():
    prompt = P.describe_item(item("prompt", "textarea", True, "a sample"))
    assert "default" not in prompt and prompt["example"] == "a sample"
    image = P.describe_item(item("inputImage", "combinefileinput", True, "https://cdn.wiro.ai/s.jpg"))
    assert "default" not in image and "example" not in image and "list" in image["takes"]
    res = P.describe_item(item("resolution", "select", True, "1K", ["1K", "2K"]))
    assert res["default"] == "1K" and res["options"] == ["1K", "2K"]


# -- prices -------------------------------------------------------------------------------------


def rows(*entries):
    return {"dynamicprice": json.dumps(list(entries))}


def test_price_summary_forms():
    assert pricing.price_summary(rows({"price": 0.0336, "priceMethod": "per-run", "inputs": {"resolution": "1K"}},
                                      {"price": 0.113, "priceMethod": "per-run", "inputs": {"resolution": "4K"}})) \
        == "$0.0336 to $0.113 per run"
    assert pricing.price_summary(rows({"price": 0.04, "priceMethod": "per-output-file"})) == "$0.04 per output file"
    assert pricing.price_summary(rows({"price": 0.006, "priceMethod": "per-output-file", "priceInput": 0.01},
                                      {"price": 0.211, "priceMethod": "per-output-file", "priceInput": 0.01})) \
        == "$0.006 to $0.211 per output file; each input image adds $0.01 to every output file"
    assert pricing.price_summary(rows({"price": 4e-05, "priceMethod": "per-input-character"})) \
        == "$0.00004 per prompt character"
    assert pricing.price_summary(rows({"price": 0.0006, "priceMethod": "per-input-audio-second"})) \
        == "$0.0006 per second of input audio"
    assert pricing.price_summary(rows({"price": 0.015, "priceMethod": "per-input-video-second", "maxSeconds": 60},
                                      {"price": 0.025, "priceMethod": "per-input-video-second", "maxSeconds": 60})) \
        == "$0.015 to $0.025 per second of input video"
    assert pricing.price_summary(rows({"price": 0.05, "priceMethod": "per-output-video-second"})) \
        == "$0.05 per second of output video"
    assert pricing.price_summary(rows({"price": 1e-05, "priceMethod": "per-total-token"})) \
        == "$0.00001 per input and output token"
    pixel = rows({"price": 0.03, "priceMethod": "per-output-megapixel", "priceExtra": 0.015, "priceInput": 0})
    assert pricing.price_summary(pixel) == "from $0.03 per output megapixel"
    metered = pricing.price_summary(rows({"price": 0, "priceMethod": "reported-price", "note": "Input $1 per 1M tokens."}))
    assert metered == "set when the run ends: Input $1 per 1M tokens."
    assert pricing.price_summary(rows({"price": 0, "priceMethod": "per-realtime-turn", "note": "rates"})) \
        == "billed per conversation turn in a live session: rates"
    assert pricing.price_summary({"approximatelycost": "0.0121", "dynamicprice": ""}) \
        == "about $0.0121 per run (billed for run time)"
    assert pricing.price_summary({"cps": "0", "quegroupcps": "0.0006"}) == "$0.0006 per second of run time"
    assert pricing.price_summary(rows({"price": 1, "priceMethod": "weird"})).startswith("no fixed price")


def test_price_summary_takes_the_discount_off():
    def summary(discount, *entries, **fields):
        return pricing.price_summary({**(rows(*entries) if entries else {}), "discount": discount, **fields})

    runs = [{"price": 0.15, "priceMethod": "per-run"}, {"price": 0.5, "priceMethod": "per-run"}]
    fee = {"price": 0.006, "priceMethod": "per-output-file", "priceInput": 0.01}
    seconds = [{"price": 0.0004, "priceMethod": f"per-input-{kind}-second"} for kind in ("video", "audio")]
    reported = {"price": 0, "priceMethod": "reported-price", "note": "Input $1 per 1M tokens."}
    assert summary(60, *runs) == "$0.06 to $0.2 per run (after a 60% discount)"
    assert summary("50", fee) == \
        "$0.003 per output file; each input image adds $0.005 to every output file (after a 50% discount)"
    assert summary(50, *seconds) == \
        "$0.0002 per second of input video; $0.0002 per second of input audio (after a 50% discount)"
    # The rates in a note are list rates.
    assert summary(50, reported) == "set when the run ends: Input $1 per 1M tokens. (before a 50% discount)"
    assert summary(50, runs[0], reported) == \
        "$0.075 per run (after a 50% discount); set when the run ends: Input $1 per 1M tokens. (before a 50% discount)"
    assert summary(12.5, approximatelycost="0.016") == \
        "about $0.014 per run (billed for run time) (after a 12.5% discount)"
    assert summary(50, quegroupcps="0.0006") == "$0.0003 per second of run time (after a 50% discount)"
    assert summary(25, {"price": 0.000006, "priceMethod": "per-input-character"}) == \
        "$0.0000045 per prompt character (after a 25% discount)"
    for entries, fields in (([reported], {}), (runs, {}), ([], {"approximatelycost": "0.0023"})):
        assert summary(100, *entries, **fields) == "free, with a 100% discount"
    for none in (None, 0, "", 150):
        assert summary(none, *runs) == "$0.15 to $0.5 per run"


def test_price_table_and_expected_cost_are_after_the_discount():
    detail = {**rows({"price": 0.15, "priceMethod": "per-run", "inputs": {"duration": "5"}},
                     {"price": 0.006, "priceMethod": "per-output-file", "priceInput": 0.01}), "discount": 60}
    assert pricing.price_table(detail) == [
        {"settings": {"duration": "5"}, "price_usd": 0.06, "unit": "per run"},
        {"settings": {}, "price_usd": 0.0024, "unit": "per output file", "per_input_image_usd": 0.004},
    ]
    assert pricing.expected_cost(detail, {"duration": "5"}) == "$0.06 for these settings, after a 60% discount"
    assert pricing.expected_price(detail, {"inputImage": ["a", "b"]}) == 0.0104
    reported = rows({"price": 0, "priceMethod": "reported-price"})
    assert pricing.expected_cost({**reported, "discount": 100}, {}) == "$0 for these settings, after a 100% discount"
    assert pricing.expected_cost({**reported, "discount": 50}, {}) is None


def test_expected_price_counts_the_files_a_run_makes():
    def price(items, run):
        detail = rows({"price": 0.059, "priceMethod": "per-output-file"})
        return pricing.expected_price({**detail, "parameters": [{"items": items}]}, run)

    image, prompt = item("inputImage", "combinefileinput", True), item("prompt", "textarea")
    sizes = item("targetSizes", "multi-input", True, "1024x1024;1920x1080;1080x1920")
    three = {"inputImage": ["a", "b", "c"]}
    # One file for each size: the model's own three, or the ones the run sends.
    assert price([image, sizes, prompt], {"inputImage": ["a"]}) == 0.177
    assert price([image, sizes, prompt], {"targetSizes": "1200x628, 1080x1080,"}) == 0.118
    assert price([image, sizes, prompt], {"targetSizes": ["1200x628"]}) == 0.059
    # One file for each input file on a model without a prompt, and one from all of them with a prompt.
    assert price([image], three) == 0.177
    assert price([image], {"inputImage": "https://x.test/1.png,https://x.test/2.png"}) == 0.118
    assert price([image], {}) == 0.059
    assert price([image, prompt], three) == 0.059
    # Kandinsky ImageSR 2.0 takes 8 images at 8K, and Wan 2.7 Image makes at most 4 separate images.
    ten = {"inputImage": [f"{index}.png" for index in range(10)]}
    assert price([image], {**ten, "maxSize": "8K"}) == 0.472
    assert price([image], {**ten, "maxSize": "4K"}) == 0.59
    samples = item("samples", "number")
    assert price([image, prompt, samples], {"samples": 6, "enableSequential": "false"}) == 0.236
    assert price([image, prompt, samples], {"samples": 6, "enableSequential": "true"}) == 0.354


def test_expected_price_matches_the_row_for_the_settings():
    detail = rows({"price": 0.05, "priceMethod": "per-run", "inputs": {"duration": "5", "resolution": "480p"}},
                  {"price": 0.11, "priceMethod": "per-run", "inputs": {"duration": "5", "resolution": "720p"}},
                  {"price": 0.03, "priceMethod": "per-output-file", "inputs": {}})
    assert pricing.expected_price(detail, {"duration": "5", "resolution": "720p"}) == 0.11
    several = {**detail, "parameters": [{"items": [item("samples", "number", False, "1")]}]}
    assert pricing.expected_price(several, {"duration": "10", "samples": 2}) == 0.06  # per-output row
    assert pricing.expected_price(rows({"price": 0, "priceMethod": "reported-price"}), {}) is None
    assert pricing.expected_price(rows({"price": 0.02, "priceMethod": "per-input-video-second"}), {}) is None
    quantity = rows({"price": 0.02, "priceMethod": "per-run", "inputs": {"inputImage": "QUANTITY:0"}},
                    {"price": 0.05, "priceMethod": "per-run", "inputs": {"inputImage": "QUANTITY:1"}})
    assert pricing.expected_price(quantity, {"inputImage": ["u"]}) == 0.05


def test_price_table_names_the_unit_and_the_input_cap():
    table = pricing.price_table(rows({"price": 0.025, "priceMethod": "per-input-video-second", "maxSeconds": 60,
                                      "inputs": {"resolution": "1080p"}},
                                     {"price": 0.03, "priceMethod": "per-output-megapixel", "priceExtra": 0.015,
                                      "priceInput": 0.015, "inputs": {"inputImage": "QUANTITY:1"}},
                                     {"price": 0.006, "priceMethod": "per-output-file", "priceInput": 0.01},
                                     {"price": 0.05, "priceMethod": "unknown-method"}))
    assert table == [
        {"settings": {"resolution": "1080p"}, "price_usd": 0.025, "unit": "per second of input video",
         "max_seconds_per_input": 60.0},
        {"settings": {"inputImage": "QUANTITY:1"}, "price_usd": 0.03, "unit": "per output megapixel",
         "extra_block_usd": 0.015, "per_input_block_usd": 0.015},
        {"settings": {}, "price_usd": 0.006, "unit": "per output file", "per_input_image_usd": 0.01},
        {"settings": {}, "price_usd": 0.05, "unit": "no fixed price"},
    ]


def test_task_cost_reads_the_charge_first():
    assert pricing.task_cost({"status": "task_postprocess_end", "totalcost": "0.0336", "chargedcost": "0.0336"}) \
        == (0.0336, "$0.0336 charged")
    assert pricing.task_cost({"status": "task_postprocess_end", "totalcost": "0.05", "chargedcost": "0.04"})[1] \
        == "$0.04 charged (list price $0.05)"
    assert pricing.task_cost({"status": "task_postprocess_end", "totalcost": "0.05"})[1].startswith("$0.05 list price")
    assert pricing.task_cost({"status": "task_postprocess_end", "pexit": "1", "totalcost": "0.05"}) == (0.0, "$0 (not charged)")
    assert pricing.task_cost({"status": "task_cancel", "accepttime": "0"}) == (0.0, "$0 (cancelled while queued, not charged)")
    assert pricing.task_cost({"status": "task_cancel", "accepttime": "1731300000"})[0] is None
    assert pricing.money(0.00004) == "$0.00004"


# -- files --------------------------------------------------------------------------------------


@pytest.mark.parametrize(("data", "name", "kinds"), [
    (PNG, "a.png", {"image"}), (JPEG, "a.jpg", {"image"}), (b"RIFF\x00\x00\x00\x00WEBPVP8 ", "a.webp", {"image"}),
    (MP3, "a.mp3", {"audio"}), (b"RIFF\x00\x00\x00\x00WAVEfmt ", "a.wav", {"audio"}), (OGG, "voice.ogg", {"audio"}),
    (MP4, "a.mp4", {"video"}), (b"\x00\x00\x00\x18ftypM4A " + b"\x00" * 8, "a.m4a", {"audio"}),
    (b"\x00\x00\x00\x18ftypheic" + b"\x00" * 8, "a.heic", {"image"}), (GLB, "a.glb", {"3d"}),
    (b"%PDF-1.7", "a.pdf", {"document"}), (b"WIRO_API_KEY=abc\n", ".env", set()), (b"PK\x03\x04", "a.zip", set()),
])
def test_sniff(data, name, kinds):
    assert media.sniff(data, name) == kinds


@pytest.fixture
def home(tmp_path, monkeypatch):
    hermes_home = tmp_path / "hermes"
    (hermes_home / "cache" / "images").mkdir(parents=True)
    monkeypatch.setenv("HERMES_HOME", str(hermes_home))
    return hermes_home


def test_local_files_from_the_media_cache_are_read(home, monkeypatch):
    monkeypatch.setattr(media, "local_terminal_backend", lambda: False)  # even with a sandbox
    photo = home / "cache" / "images" / "photo.png"
    photo.write_bytes(PNG)
    blob = media.read_local(str(photo), ["image"])
    assert blob.kind == "image" and blob.mime == "image/png" and blob.name == "photo.png"


def test_hermes_home_outside_the_caches_is_refused(home):
    secret = home / ".env"
    secret.write_bytes(PNG)  # even a real image there is refused by location
    with pytest.raises(media.InputRefused, match="Hermes home"):
        media.read_local(str(secret), ["image"])


def test_sandboxed_backend_refuses_other_paths(home, tmp_path, monkeypatch):
    monkeypatch.setattr(media, "local_terminal_backend", lambda: False)
    photo = tmp_path / "photo.png"
    photo.write_bytes(PNG)
    with pytest.raises(media.InputRefused, match="sandboxed"):
        media.read_local(str(photo), ["image"])


def test_local_backend_reads_workspace_files_but_checks_their_bytes(home, tmp_path, monkeypatch):
    monkeypatch.setattr(media, "local_terminal_backend", lambda: True)
    photo = tmp_path / "work" / "photo.png"
    photo.parent.mkdir()
    photo.write_bytes(PNG)
    assert media.read_local(str(photo), ["image"]).kind == "image"
    notes = tmp_path / "work" / "notes.png"
    notes.write_bytes(b"WIRO_API_KEY=abc")
    with pytest.raises(media.InputRefused, match="not an image"):
        media.read_local(str(notes), ["image"])
    with pytest.raises(media.InputRefused, match="not an audio"):
        media.read_local(str(photo), ["audio"])
    with pytest.raises(media.InputRefused, match="No file"):
        media.read_local(str(tmp_path / "work" / "missing.png"), ["image"])


def test_credential_folders_are_refused(home, tmp_path, monkeypatch):
    monkeypatch.setattr(media, "local_terminal_backend", lambda: True)
    monkeypatch.setenv("HOME", str(tmp_path))
    key_dir = tmp_path / ".ssh"
    key_dir.mkdir()
    (key_dir / "id.png").write_bytes(PNG)
    with pytest.raises(media.InputRefused, match=".ssh"):
        media.read_local(str(key_dir / "id.png"), ["image"])
    with pytest.raises(media.InputRefused, match="system folder"):
        media.read_local("/etc/hosts", ["image"])


def test_trusted_paths_skip_the_location_rules_but_not_the_bytes(home, tmp_path, monkeypatch):
    monkeypatch.setattr(media, "local_terminal_backend", lambda: False)
    voice = tmp_path / "voice.mp3"
    voice.write_bytes(MP3)
    assert media.read_local(str(voice), ["audio", "video"], trusted=True).kind == "audio"
    with pytest.raises(media.InputRefused):
        media.read_local(str(voice), ["image"], trusted=True)


def test_mislabelled_files_get_their_real_extension(home):
    blob = media.read_local(str(_write(home / "cache" / "images" / "photo.jpg", PNG)), ["image"])
    assert blob.name == "photo.png" and blob.mime == "image/png"
    clip = media.read_local(str(_write(home / "cache" / "clip.mov", MP4)), ["video"])
    assert clip.name == "clip.mp4" and clip.mime == "video/mp4"


def _write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def _ffmpeg(*args):
    import shutil
    import subprocess

    tool = shutil.which("ffmpeg")
    if tool is None:
        pytest.skip("ffmpeg is not installed")
    done = subprocess.run([tool, "-nostdin", "-loglevel", "error", "-y", *args], capture_output=True, check=False)
    if done.returncode != 0:
        pytest.skip(f"this ffmpeg cannot make the test file: {done.stderr[-200:]!r}")


def test_voice_notes_in_ogg_are_converted_to_m4a(home):
    note = home / "cache" / "audio" / "voice.ogg"
    note.parent.mkdir(parents=True)
    _ffmpeg("-f", "lavfi", "-i", "sine=frequency=440:duration=1", "-c:a", "libopus", str(note))
    blob = media.read_local(str(note), ["audio", "video"])
    assert blob.name == "voice.m4a" and blob.mime == "audio/mp4" and blob.data[4:8] == b"ftyp"


def test_a_bmp_image_is_converted_to_png(home):
    picture = home / "cache" / "images" / "scan.bmp"
    _ffmpeg("-f", "lavfi", "-i", "color=c=red:s=64x64", "-frames:v", "1", str(picture))
    blob = media.read_local(str(picture), ["image"])
    assert blob.name == "scan.png" and blob.data.startswith(b"\x89PNG")


def test_without_ffmpeg_unsupported_audio_is_refused_with_a_hint(home, monkeypatch):
    monkeypatch.setattr(media.shutil, "which", lambda name: None)
    note = _write(home / "cache" / "audio" / "voice.ogg", OGG)
    with pytest.raises(media.InputRefused, match="Install ffmpeg"):
        media.read_local(str(note), ["audio"])
    with pytest.raises(media.InputRefused, match="does not take .glb"):
        media.read_local(str(_write(home / "cache" / "m.glb", GLB)), ["3d"])


def test_data_urls(home):
    blob = media.read_data_url("data:image/png;base64," + base64.b64encode(PNG).decode(), ["image"])
    assert blob.kind == "image" and blob.name == "input.png"
    with pytest.raises(media.InputRefused):
        media.read_data_url("data:text/plain,hello", ["image"])


def test_outputs_land_in_hermes_generated_cache(home):
    path = media.save_output(PNG, "image", "png")
    assert path.parent == home / "cache" / "generated" / "images"
    assert re.fullmatch(r"wiro_\d{8}_\d{6}_[0-9a-f]{8}\.png", path.name)
    assert path.read_bytes() == PNG
    assert media.save_output(GLB, "3d", "glb").parent.name == "3d"
    assert media.save_output(b"x", "audio", "mp3").parent.name == "audio"
    assert media.media_tag(path) == f"MEDIA:{path}"


@pytest.mark.parametrize(("name", "url", "ctype", "ext", "kind"), [
    ("0.png", "https://cdn1.wiro.ai/x/0.png", "image/png", "png", "image"),
    ("", "https://cdn1.wiro.ai/x/out.jpeg", "", "jpg", "image"),
    ("model.glb", "https://cdn1.wiro.ai/x/model.glb", "application/octet-stream", "glb", "3d"),
    ("speech.mp3", "https://cdn1.wiro.ai/x/speech.mp3", "audio/mpeg", "mp3", "audio"),
    ("out", "https://cdn1.wiro.ai/x/out", "video/mp4", "mp4", "video"),
    ("transcript.json", "https://cdn1.wiro.ai/x/t.json", "application/json", "json", "text"),
])
def test_output_extension_and_kind(name, url, ctype, ext, kind):
    found = media.output_extension(name, url, ctype)
    assert found == ext
    assert media.output_kind(found, ctype) == kind


def test_manifest_lists_every_tool_and_the_version_matches():
    manifest = (MEDIA_DIR / "plugin.yaml").read_text(encoding="utf-8")
    declared = re.findall(r"^  - (wiro_\w+)$", manifest, re.MULTILINE)
    assert declared == [schema["name"] for schema in media_plugin.schemas.ALL]
    assert f"version: {media_plugin.client.VERSION}" in manifest
    assert f"version: {media_plugin.client.VERSION}" in (MEDIA_DIR / "skills" / "wiro" / "SKILL.md").read_text()
    for key, model in media_plugin.catalog.DEFAULT_MODELS.items():
        assert f"  {key}:\n    type: str\n    default: {model}\n" in manifest


def test_schemas_are_plain_json_schema():
    for schema in media_plugin.schemas.ALL:
        assert schema["name"].startswith("wiro_")
        assert schema["parameters"]["type"] == "object"
        text = json.dumps(schema)
        assert "anyOf" not in text and "\u2014" not in text  # portable schemas, no em dash
        for name in schema["parameters"].get("required", []):
            assert name in schema["parameters"]["properties"]
