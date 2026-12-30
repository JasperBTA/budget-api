"""Pure CSV parser for bulk transaction imports. Uses stdlib only (no framework/DB imports)."""

import csv
import io
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, InvalidOperation

REQUIRED_COLUMNS = frozenset({"occurred_on", "category", "amount"})
ALLOWED_COLUMNS = REQUIRED_COLUMNS | {"note"}
MAX_IMPORT_ROWS = 500
MAX_CATEGORY_LEN = 50
MAX_NOTE_LEN = 200
MAX_AMOUNT = Decimal("10000000000.00")
CENT = Decimal("0.01")


@dataclass(frozen=True, slots=True)
class ParsedCsvRow:
    line_number: int
    occurred_on: date
    category_name: str
    amount: Decimal
    note: str | None


def _parse_amount(raw: str, line_number: int) -> Decimal:
    text = raw.strip()
    if not text:
        raise ValueError(f"line {line_number}: amount is required")
    try:
        value = Decimal(text)
    except InvalidOperation as exc:
        raise ValueError(f"line {line_number}: invalid amount '{text}'") from exc
    if not value.is_finite():
        raise ValueError(f"line {line_number}: amount must be finite")
    if value <= 0:
        raise ValueError(f"line {line_number}: amount must be positive")
    exponent = value.as_tuple().exponent
    if not isinstance(exponent, int) or exponent < -2:
        raise ValueError(f"line {line_number}: amount must have at most 2 decimal places")
    if value >= MAX_AMOUNT:
        raise ValueError(f"line {line_number}: amount exceeds maximum allowed value")
    return value.quantize(CENT)


def _parse_date(raw: str, line_number: int) -> date:
    text = raw.strip()
    try:
        return date.fromisoformat(text)
    except ValueError as exc:
        raise ValueError(
            f"line {line_number}: invalid date '{text}' (expected YYYY-MM-DD)"
        ) from exc


def parse_transactions_csv(raw_csv: str) -> list[ParsedCsvRow]:
    """Parse and validate CSV rows into typed domain records without touching the database."""
    if "\x00" in raw_csv:
        raise ValueError("CSV input must not contain NUL bytes")

    reader = csv.reader(io.StringIO(raw_csv.lstrip("\ufeff")), strict=True)
    header_raw: list[str] | None = None
    header_line = 0

    try:
        for idx, row in enumerate(reader, start=1):
            if not row or all(not cell.strip() for cell in row):
                continue
            header_raw = [cell.strip() for cell in row]
            header_line = idx
            break
    except csv.Error as exc:
        raise ValueError(f"malformed CSV: {exc}") from exc

    if header_raw is None:
        raise ValueError("CSV input is empty")

    if len(set(header_raw)) != len(header_raw):
        raise ValueError(f"line {header_line}: duplicate columns in header")

    header_set = set(header_raw)
    missing = sorted(REQUIRED_COLUMNS - header_set)
    if missing:
        raise ValueError(f"line {header_line}: missing required columns: {', '.join(missing)}")

    unknown = sorted(header_set - ALLOWED_COLUMNS)
    if unknown:
        raise ValueError(f"line {header_line}: unknown columns: {', '.join(unknown)}")

    col_index = {name: i for i, name in enumerate(header_raw)}
    parsed: list[ParsedCsvRow] = []

    try:
        for line_no, row in enumerate(reader, start=header_line + 1):
            if not row or all(not cell.strip() for cell in row):
                continue
            if len(row) != len(header_raw):
                raise ValueError(
                    f"line {line_no}: expected {len(header_raw)} columns, got {len(row)}"
                )
            if len(parsed) >= MAX_IMPORT_ROWS:
                raise ValueError(f"CSV exceeds maximum of {MAX_IMPORT_ROWS} rows")

            occurred_on = _parse_date(row[col_index["occurred_on"]], line_no)
            category_name = row[col_index["category"]].strip()
            if not category_name:
                raise ValueError(f"line {line_no}: category is required")
            if len(category_name) > MAX_CATEGORY_LEN:
                raise ValueError(
                    f"line {line_no}: category must be at most {MAX_CATEGORY_LEN} characters"
                )

            amount = _parse_amount(row[col_index["amount"]], line_no)

            note: str | None = None
            if "note" in col_index:
                raw_note = row[col_index["note"]].strip()
                if len(raw_note) > MAX_NOTE_LEN:
                    raise ValueError(
                        f"line {line_no}: note must be at most {MAX_NOTE_LEN} characters"
                    )
                note = raw_note or None

            parsed.append(
                ParsedCsvRow(
                    line_number=line_no,
                    occurred_on=occurred_on,
                    category_name=category_name,
                    amount=amount,
                    note=note,
                )
            )
    except csv.Error as exc:
        raise ValueError(f"malformed CSV: {exc}") from exc

    if not parsed:
        raise ValueError("CSV contains no data rows")

    return parsed
