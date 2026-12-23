"""Readable prices for Wiro AI models and tasks.

A model's price comes from its ``dynamicprice`` list when it has one: rows of ``price`` and
``priceMethod``, each for the settings in its ``inputs``. Without a list, a run is billed for its
run time (``cps``, else ``quegroupcps``) and ``approximatelycost`` is a typical run. A finished
task carries ``totalcost`` (list price) and, once billed, ``chargedcost``.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping
from decimal import Decimal, InvalidOperation
from typing import Any

from . import params as P

# Wiro's price methods and the words shown after a price; a tool output never shows the id.
PRICE_METHOD_LABELS = {
    "per-run": "per run",
    "per-run-second": "per second of run time",
    "per-output-file": "per output file",
    "per-total-token": "per input and output token",
    "per-output-megapixel": "per output megapixel",
    "per-input-character": "per prompt character",
    "per-input-audio-second": "per second of input audio",
    "per-input-video-second": "per second of input video",
    "per-output-video-second": "per second of output video",
    "per-realtime-turn": "per conversation turn",
    "reported-price": "set when the run ends",
}
NO_FIXED_PRICE = "no fixed price: the charge follows the run time and is set when the run ends"
# The fields whose files are input images. A mask or a markup is not one.
IMAGE_IDS = ("inputImage", "inputImageUrl", "inputImageMultiple", "inputImageUrlMultiple")
_QUANTITY = re.compile(r"^QUANTITY:(\d+)$")


def money(value: Any) -> str | None:
    """$0.0336 style text for an amount, None when it is not a number."""
    amount = number(value)
    if amount is None:
        return None
    text = format(Decimal(str(round(amount, 6))).normalize(), "f")
    return f"${text}"


def number(value: Any) -> float | None:
    if value in (None, ""):
        return None
    try:
        amount = float(Decimal(str(value)))
    except (InvalidOperation, ValueError, TypeError):
        return None
    return amount if amount == amount else None  # NaN


def price_rows(model: Mapping[str, Any]) -> list[dict]:
    raw = model.get("dynamicprice")
    if isinstance(raw, str):
        try:
            raw = json.loads(raw) if raw.strip() else []
        except json.JSONDecodeError:
            return []
    return [row for row in raw or [] if isinstance(row, dict)] if isinstance(raw, list) else []


def _note(row: Mapping[str, Any]) -> str:
    return " ".join(str(row.get("note") or "").split())


def _run_time_rate(model: Mapping[str, Any]) -> float:
    own = number(model.get("cps")) or 0.0
    return own if own > 0 else (number(model.get("quegroupcps")) or 0.0)


def _span(amounts: list[float]) -> str | None:
    low, high = min(amounts), max(amounts)
    return money(low) if low == high else f"{money(low)} to {money(high)}"


def price_summary(model: Mapping[str, Any]) -> str:
    """The model's price on one line."""
    rows = price_rows(model)
    if rows:
        if any(row.get("priceMethod") == "per-realtime-turn" for row in rows):
            note = next((_note(row) for row in rows if _note(row)), "")
            return f"billed per conversation turn in a live session{': ' + note if note else ''}"
        billed = [row for row in rows if row.get("priceMethod") in PRICE_METHOD_LABELS]
        if not billed:
            return NO_FIXED_PRICE
        parts: list[str] = []
        unit_rows = [row for row in billed if row.get("priceMethod") not in ("reported-price", "per-output-megapixel")]
        if unit_rows:
            by_label: dict[str, list[float]] = {}
            for row in unit_rows:
                amount = number(row.get("price"))
                if amount is not None:
                    by_label.setdefault(PRICE_METHOD_LABELS[str(row["priceMethod"])], []).append(amount)
            for label, amounts in by_label.items():
                parts.append(f"{_span(amounts)} {label}")
            fees = [number(row.get("priceInput")) or 0 for row in unit_rows if row["priceMethod"] == "per-output-file"]
            if any(fees):
                parts.append(f"each input image adds {_span(fees)} to every output file")
        pixel = [row for row in billed if row.get("priceMethod") == "per-output-megapixel"]
        if pixel:
            amounts = [number(row.get("price")) or 0 for row in pixel]
            parts.append(f"from {money(min(amounts))} per output megapixel")
        for row in billed:
            if row.get("priceMethod") == "reported-price":
                estimate = number(row.get("price")) or 0
                note = _note(row)
                text = "set when the run ends"
                if estimate > 0:
                    text += f" (estimate {money(estimate)})"
                if note:
                    text += f": {note}"
                if text not in parts:
                    parts.append(text)
        line = "; ".join(parts) or NO_FIXED_PRICE
        if len(billed) < len(rows):
            line += "; other settings have no fixed price"
        return line
    approx = number(model.get("approximatelycost")) or 0
    if approx > 0:
        return f"about {money(approx)} per run (billed for run time)"
    rate = _run_time_rate(model)
    if rate > 0:
        return f"{money(rate)} per second of run time"
    return "billed for run time"


def price_table(model: Mapping[str, Any], limit: int = 40) -> list[dict]:
    """The price rows as wiro_model_info shows them: settings, price and unit."""
    table = []
    for row in price_rows(model)[:limit]:
        method = str(row.get("priceMethod") or "")
        entry: dict[str, Any] = {
            "settings": dict(row.get("inputs") or {}),
            "price_usd": number(row.get("price")),
            "unit": PRICE_METHOD_LABELS.get(method, "no fixed price"),
        }
        input_key = "per_input_image_usd" if method == "per-output-file" else "per_input_block_usd"
        for extra, key in (("priceExtra", "extra_block_usd"), ("priceInput", input_key)):
            if number(row.get(extra)):
                entry[key] = number(row.get(extra))
        if (number(row.get("maxSeconds")) or 0) > 0:
            entry["max_seconds_per_input"] = number(row.get("maxSeconds"))
        if _note(row):
            entry["note"] = _note(row)[:240]
        table.append(entry)
    return table


def _same(row_value: Any, value: Any) -> bool:
    if isinstance(row_value, (int, float)) and not isinstance(row_value, bool):
        try:
            return float(value) == float(row_value)
        except (TypeError, ValueError):
            return False
    return str(row_value).strip().lower() == str(value).strip().lower()


def _count_of(value: Any) -> int:
    if isinstance(value, list):
        return len([v for v in value if v not in (None, "")])
    if isinstance(value, str) and value.strip():
        return len([v for v in value.split(",") if v.strip()])
    return 0


def _files_asked(row: Mapping[str, Any], values: Mapping[str, Any]) -> int | None:
    """How many files a price row asks for, all its fields together; None when it does not fit the run."""
    files = 0
    for key, wanted in (row.get("inputs") or {}).items():
        quantity = _QUANTITY.match(str(wanted))
        if quantity:
            asked = int(quantity.group(1))
            if _count_of(values.get(key)) < asked:
                return None
            files += asked
        elif values.get(key) is None or not _same(wanted, values[key]):
            return None
    return files


def billed_row(rows: Iterable[dict], values: Mapping[str, Any]) -> dict | None:
    """The price row Wiro AI bills a run by; None when no row fits, and the run time is billed.

    A row fits when each of its inputs does: a setting equals the run's value, and a field with
    ``QUANTITY:n`` holds at least n files. Of the rows that fit, the one asking for the most files
    wins, and the first in the list wins a tie. So a list that counts no files is billed by its
    first row that fits."""
    billed, most = None, -1
    for row in rows:
        files = _files_asked(row, values)
        if files is not None and files > most:
            billed, most = row, files
    return billed


def _input_images(values: Mapping[str, Any]) -> int:
    """How many input images a run sends: every entry of a list, and every address in a text."""
    images = 0
    for value in (values.get(field) for field in IMAGE_IDS):
        if isinstance(value, (list, tuple)):
            images += len([entry for entry in value if str(entry or "").strip()])
            continue
        parts = [part.strip().lower() for part in str(value or "").split(",") if part.strip()]
        # One address can have commas of its own.
        images += len(parts) if all(part.startswith(("http://", "https://")) for part in parts) else 1
    return images


def expected_price(model: Mapping[str, Any], params: Mapping[str, Any]) -> float | None:
    """The list price of one run with these settings, when the price list fixes it (per run or
    per output file rows); None when it depends on the run (time, tokens, length, size)."""
    items = P.param_items(model)
    values = P.run_values(items, params)
    row = billed_row(price_rows(model), values) or {}
    price = number(row.get("price"))
    if price is None or row.get("priceMethod") not in ("per-run", "per-output-file"):
        return None
    if row["priceMethod"] == "per-run":
        return price
    count = P.find(items, *P.COUNT_IDS)
    outputs = number(values.get(str(count["id"]))) if count else None
    # Each input image adds priceInput to the price of every output file.
    price += (number(row.get("priceInput")) or 0) * _input_images(values)
    return round(price * max(1, int(outputs or 1)), 6)


def task_cost(task: Mapping[str, Any]) -> tuple[float | None, str]:
    """(USD amount, text) for a task: the charge once Wiro AI has billed it, else the list price."""
    listed = number(task.get("totalcost"))
    charged = number(task.get("chargedcost"))
    status = task.get("status")
    if status == "task_cancel":
        accepted = task.get("accepttime")
        if charged:
            return charged, f"{money(charged)} charged"
        if accepted not in (None, "") and number(accepted) == 0:
            return 0.0, "$0 (cancelled while queued, not charged)"
        return None, "not known yet: a task stopped while running can still be charged when its work ends"
    if charged is not None:
        if charged == 0:
            return 0.0, "$0 (not charged)"
        if listed and abs(listed - charged) > 1e-9:
            return charged, f"{money(charged)} charged (list price {money(listed)})"
        return charged, f"{money(charged)} charged"
    if listed is not None and listed > 0:
        return listed, f"{money(listed)} list price; the charged amount is recorded in a moment"
    return listed, money(listed) or "not reported"
