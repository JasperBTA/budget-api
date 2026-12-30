# 0003 — Atomic CSV transaction import

Status: approved 2026-12-30 · implemented in `feat/csv-transaction-import`

## 1. Goal and context

Today transactions can only be added one at a time through `POST /transactions`. Real personal
budgeting starts from a bank or spreadsheet export containing dozens of rows. Goal: add an atomic
`POST /transactions/import` endpoint that validates a CSV payload in pure Python, resolves
categories belonging to the authenticated user, and inserts all rows in a single PostgreSQL
transaction (all-or-nothing).

## 2. Scope

In:
- `src/budget/domain/csv_import.py`: stdlib-only CSV parser returning typed, immutable rows;
- `services.transactions.import_csv()`: resolves owned categories, inserts all rows atomically;
- `TransactionCsvImport` and `TransactionImportOut` schemas in `src/budget/schemas.py`;
- `POST /transactions/import` (`201 Created`) in `src/budget/api/transactions.py`;
- unit tests (`tests/unit/test_csv_import.py`) and API tests (`tests/api/test_transactions.py`);
- endpoint row in `README.md`.

Out:
- multipart file upload (`UploadFile`) — JSON string payload keeps the API contract uniform;
- auto-creating missing categories (categories must exist and carry `income`/`expense` kind);
- fuzzy deduplication of previously imported rows;
- database schema changes or Alembic migrations;
- new dependencies (uses Python stdlib `csv` and `decimal`).

## 3. Proposed change

- **`src/budget/domain/csv_import.py`** (pure Python, stdlib only):
  - `MAX_IMPORT_ROWS = 500`, `MAX_CATEGORY_LEN = 50`, `MAX_NOTE_LEN = 200`,
    `MAX_AMOUNT = Decimal("10000000000.00")`.
  - `ParsedCsvRow` frozen dataclass: `line_number: int`, `occurred_on: date`, `category_name: str`,
    `amount: Decimal`, `note: str | None`.
  - `parse_transactions_csv(raw_csv: str) -> list[ParsedCsvRow]`:
    - requires header columns `occurred_on`, `category`, `amount` (optional `note`); trims header
      names; rejects unexpected or missing required columns;
    - skips blank lines while keeping accurate 1-based line numbers for error messages;
    - requires `1 <= len(rows) <= 500`;
    - parses `occurred_on` with `date.fromisoformat`;
    - trims `category` (`1..50` chars) and optional `note` (empty -> `None`, max `200` chars);
    - parses `amount` with `Decimal` only (never `float`): finite, `> 0`, exponent `>= -2`,
      `< MAX_AMOUNT`, quantized to `Decimal("0.01")`;
    - raises `ValueError(f"line {line_no}: ...")` on any violation.
- **`src/budget/services/transactions.py`**:
  - `import_csv(session: Session, user_id: int, csv_text: str) -> Sequence[Transaction]`:
    - parses via `parse_transactions_csv`; wraps `ValueError` as `BusinessRuleError(str(exc))`;
    - loads matching categories for `user_id` in one query (`Category.name.in_(needed_names)`);
    - raises `NotFoundError(f"category not found: {missing}")` if any name is missing for this
      user (including categories owned by another user, preserving ADR 0002);
    - adds all `Transaction` rows and executes one `session.commit()` (rolling back and raising
      `NotFoundError("category not found")` on `IntegrityError`).
- **`src/budget/schemas.py`**:
  - `TransactionCsvImport`: `csv: str = Field(min_length=1, max_length=200_000)`.
  - `TransactionImportOut`: `imported_count: int`, `transactions: list[TransactionOut]`.
- **`src/budget/api/transactions.py`**:
  - `@router.post("/import", status_code=status.HTTP_201_CREATED)` delegating to
    `transactions.import_csv(session, user.id, body.csv)`.

No database migration and no new dependency.

## 4. Alternatives and decisions

| Decision | Choice | Rejected | Why |
| --- | --- | --- | --- |
| Input format | JSON body `{ "csv": "..." }` | `multipart/form-data` | Keeps error handling and request schemas uniform; avoids extra file-stream parsing |
| Partial vs atomic | All-or-nothing single commit | Skip bad rows and save valid ones | Financial imports must not silently leave half-loaded batches |
| Missing category | `404` naming the category | Auto-create category | Category carries `kind` (`income`/`expense`), which CSV does not guess |
| CSV parser location | `domain/csv_import.py` (stdlib) | Inline in service or router | Respects `api -> services -> domain` and enables fast DB-free unit tests |

## 5. Risks and costs

| Risk | Effect | Mitigation |
| --- | --- | --- |
| Huge CSV exhausts memory/DB | Slow request or 500 | `max_length=200_000` at schema boundary and `MAX_IMPORT_ROWS = 500` in parser |
| Float/NaN/Infinity money input | Corrupt sums or 500 | `Decimal` with `is_finite()`, `> 0`, exponent `>= -2`, `< 10^10` |
| Cross-user category probing | Info leak | Query scopes by `Category.user_id`; missing and foreign categories both return `404` |
| Category deleted mid-import | FK violation / 500 | Catch `IntegrityError`, rollback, raise `NotFoundError` |

## 6. Rollout plan and acceptance criteria

One branch (`feat/csv-transaction-import`), 3 small commits: design doc, pure domain parser + unit
tests, service/schema/router/API tests/README.

- [ ] Unit tests cover valid CSV, optional `note`, whitespace/blank lines, bad headers, empty
      payload, >500 rows, invalid dates, bad `Decimal` values (`0`, `-1`, `NaN`, `Infinity`,
      `1.005`, `10000000000.00`), and overlong category/note.
- [ ] API tests verify `201` happy path with exact `"24.50"` amounts reflected in
      `/reports/monthly`, atomic rollback on bad row (`422`) or missing category (`404`), and
      `alice`/`bob` user isolation (`404`).
- [ ] `uv run ruff check . && uv run ruff format --check . && uv run mypy src tests scripts && uv run pytest` passes.

## 7. Open questions

1. **Deduplication?** Out of scope for this change; revisit with an explicit `external_ref` column
   and migration if bank sync is added later.
