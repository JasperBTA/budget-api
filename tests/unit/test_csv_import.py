from datetime import date
from decimal import Decimal

import pytest

from budget.domain.csv_import import MAX_IMPORT_ROWS, parse_transactions_csv


def test_parse_valid_csv_with_note_and_blank_lines() -> None:
    raw = (
        "\ufeff occurred_on , category , amount , note \n"
        "\n"
        "2026-12-01, Food , 24.5 , Groceries \n"
        "2026-12-02, Salary, 5000, \n"
    )
    rows = parse_transactions_csv(raw)
    assert len(rows) == 2
    assert rows[0].line_number == 3
    assert rows[0].occurred_on == date(2026, 12, 1)
    assert rows[0].category_name == "Food"
    assert rows[0].amount == Decimal("24.50")
    assert rows[0].note == "Groceries"

    assert rows[1].line_number == 4
    assert rows[1].amount == Decimal("5000.00")
    assert rows[1].note is None


def test_parse_valid_csv_without_note_column() -> None:
    rows = parse_transactions_csv("occurred_on,category,amount\n2026-12-10,Food,12.34\n")
    assert len(rows) == 1
    assert rows[0].amount == Decimal("12.34")
    assert rows[0].note is None


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("", "empty"),
        ("   \n\n ", "empty"),
        ("occurred_on,category,amount\n", "no data rows"),
        ("date,category,amount\n2026-12-01,Food,10.00\n", "missing required"),
        ("occurred_on,category,amount,extra\n2026-12-01,Food,10.00,x\n", "unknown columns"),
        ("occurred_on,category,amount,amount\n2026-12-01,Food,10.00,10.00\n", "duplicate"),
        ("occurred_on,category,amount\n2026-12-01,Food\n", "expected 3 columns"),
        ("occurred_on,category,amount\nnot-a-date,Food,10.00\n", "invalid date"),
        ("occurred_on,category,amount\n2026-12-01,   ,10.00\n", "category is required"),
        (f"occurred_on,category,amount\n2026-12-01,{'x' * 51},10.00\n", "at most 50"),
        (f"occurred_on,category,amount,note\n2026-12-01,Food,10.00,{'n' * 201}\n", "at most 200"),
    ],
)
def test_invalid_structure_or_fields_rejected(raw: str, expected: str) -> None:
    with pytest.raises(ValueError, match=expected):
        parse_transactions_csv(raw)


@pytest.mark.parametrize(
    "bad_amount",
    ["", "abc", "0", "-5.00", "NaN", "Infinity", "-Infinity", "1.005", "10000000000.00"],
)
def test_invalid_amounts_rejected(bad_amount: str) -> None:
    raw = f"occurred_on,category,amount\n2026-12-01,Food,{bad_amount}\n"
    with pytest.raises(ValueError, match="line 2"):
        parse_transactions_csv(raw)


def test_exceeding_max_rows_rejected() -> None:
    lines = ["occurred_on,category,amount"] + [
        "2026-12-01,Food,1.00" for _ in range(MAX_IMPORT_ROWS + 1)
    ]
    with pytest.raises(ValueError, match=f"maximum of {MAX_IMPORT_ROWS} rows"):
        parse_transactions_csv("\n".join(lines))


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (
            f"occurred_on,category,amount,note\n2026-12-01,Food,10.00,{'a' * 135_000}\n",
            "malformed CSV",
        ),
        (
            'occurred_on,category,amount,note\n2026-12-01,Food,10.00,"unclosed',
            "malformed CSV",
        ),
        (
            "occurred_on,category,amount,note\n2026-12-01,Food,10.00,bad\x00note\n",
            "NUL bytes",
        ),
    ],
)
def test_malformed_csv_and_nul_bytes_raise_value_error(raw: str, expected: str) -> None:
    with pytest.raises(ValueError, match=expected):
        parse_transactions_csv(raw)
