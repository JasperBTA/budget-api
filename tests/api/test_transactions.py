import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def food(client: TestClient, alice: dict[str, str]) -> int:
    response = client.post("/categories", json={"name": "Food", "kind": "expense"}, headers=alice)
    category_id: int = response.json()["id"]
    return category_id


def add(
    client: TestClient, headers: dict[str, str], category_id: int, amount: str, day: str
) -> int:
    response = client.post(
        "/transactions",
        json={"category_id": category_id, "amount": amount, "occurred_on": day},
        headers=headers,
    )
    assert response.status_code == 201, response.text
    transaction_id: int = response.json()["id"]
    return transaction_id


def test_create_returns_kind_and_exact_amount(
    client: TestClient, alice: dict[str, str], food: int
) -> None:
    add(client, alice, food, "12.50", "2026-11-02")
    [transaction] = client.get("/transactions", headers=alice).json()
    assert transaction["amount"] == "12.50"
    assert transaction["kind"] == "expense"


@pytest.mark.parametrize("amount", ["0", "-5.00", "1.005", "10000000000.00"])
def test_invalid_amount_rejected(
    client: TestClient, alice: dict[str, str], food: int, amount: str
) -> None:
    response = client.post(
        "/transactions",
        json={"category_id": food, "amount": amount, "occurred_on": "2026-11-02"},
        headers=alice,
    )
    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["body", "amount"]


@pytest.mark.parametrize(
    ("sent", "returned"), [("12.5", "12.50"), ("7", "7.00"), ("1E+2", "100.00")]
)
def test_amount_is_returned_with_two_decimals_on_create(
    client: TestClient, alice: dict[str, str], food: int, sent: str, returned: str
) -> None:
    response = client.post(
        "/transactions",
        json={"category_id": food, "amount": sent, "occurred_on": "2026-11-02"},
        headers=alice,
    )
    assert response.json()["amount"] == returned


def test_filter_by_month_and_newest_first(
    client: TestClient, alice: dict[str, str], food: int
) -> None:
    add(client, alice, food, "1.00", "2026-10-31")
    add(client, alice, food, "2.00", "2026-11-01")
    add(client, alice, food, "3.00", "2026-11-30")
    add(client, alice, food, "4.00", "2026-12-01")
    found = client.get("/transactions", params={"month": "2026-11"}, headers=alice).json()
    assert [t["amount"] for t in found] == ["3.00", "2.00"]


@pytest.mark.parametrize(
    "params",
    [{"month": "2026-13"}, {"month": "9999-12"}, {"limit": 0}, {"limit": 101}, {"offset": 10**19}],
)
def test_invalid_query_params_are_422(
    client: TestClient, alice: dict[str, str], params: dict[str, str | int]
) -> None:
    assert client.get("/transactions", params=params, headers=alice).status_code == 422


def test_pagination(client: TestClient, alice: dict[str, str], food: int) -> None:
    for day in range(1, 6):
        add(client, alice, food, f"{day}.00", f"2026-11-0{day}")
    page = client.get("/transactions", params={"limit": 2, "offset": 2}, headers=alice).json()
    assert [t["amount"] for t in page] == ["3.00", "2.00"]


def test_users_are_isolated(
    client: TestClient, alice: dict[str, str], bob: dict[str, str], food: int
) -> None:
    transaction_id = add(client, alice, food, "10.00", "2026-11-02")

    assert client.get("/transactions", headers=bob).json() == []
    by_category = client.get("/transactions", params={"category_id": food}, headers=bob)
    assert by_category.json() == []
    assert client.delete(f"/transactions/{transaction_id}", headers=bob).status_code == 404
    other = client.post(
        "/transactions",
        json={"category_id": food, "amount": "1.00", "occurred_on": "2026-11-02"},
        headers=bob,
    )
    assert other.status_code == 404
    assert other.json() == {"detail": "category not found"}


def test_delete(client: TestClient, alice: dict[str, str], food: int) -> None:
    transaction_id = add(client, alice, food, "10.00", "2026-11-02")
    assert client.delete(f"/transactions/{transaction_id}", headers=alice).status_code == 204
    assert client.get("/transactions", headers=alice).json() == []


def test_import_csv_happy_path_and_monthly_report(
    client: TestClient, alice: dict[str, str], food: int
) -> None:
    salary_resp = client.post(
        "/categories", json={"name": "Salary", "kind": "income"}, headers=alice
    )
    assert salary_resp.status_code == 201

    csv_payload = (
        "occurred_on,category,amount,note\n"
        "2026-11-03,Food,24.5,Groceries\n"
        "2026-11-05,Salary,5000,\n"
    )
    response = client.post("/transactions/import", json={"csv": csv_payload}, headers=alice)
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["imported_count"] == 2
    actual = [(t["category_id"], t["kind"], t["amount"], t["note"]) for t in body["transactions"]]
    assert actual == [
        (food, "expense", "24.50", "Groceries"),
        (salary_resp.json()["id"], "income", "5000.00", None),
    ]

    report = client.get("/reports/monthly", params={"month": "2026-11"}, headers=alice).json()
    assert report["income"] == "5000.00"
    assert report["expenses"] == "24.50"
    assert report["balance"] == "4975.50"


def test_import_csv_is_atomic_on_bad_row_or_missing_category(
    client: TestClient, alice: dict[str, str], food: int
) -> None:
    _ = food
    bad_row_csv = "occurred_on,category,amount\n2026-11-03,Food,10.00\n2026-11-04,Food,-5.00\n"
    resp_invalid = client.post("/transactions/import", json={"csv": bad_row_csv}, headers=alice)
    assert resp_invalid.status_code == 422
    assert "line 3" in resp_invalid.json()["detail"]
    assert client.get("/transactions", headers=alice).json() == []

    missing_cat_csv = "occurred_on,category,amount\n2026-11-03,Food,10.00\n2026-11-04,Ghost,15.00\n"
    resp_missing = client.post("/transactions/import", json={"csv": missing_cat_csv}, headers=alice)
    assert resp_missing.status_code == 404
    assert resp_missing.json() == {"detail": "category not found: Ghost"}
    assert client.get("/transactions", headers=alice).json() == []


def test_import_csv_users_are_isolated(
    client: TestClient, alice: dict[str, str], bob: dict[str, str], food: int
) -> None:
    _ = alice, food
    csv_payload = "occurred_on,category,amount\n2026-11-03,Food,12.00\n"
    response = client.post("/transactions/import", json={"csv": csv_payload}, headers=bob)
    assert response.status_code == 404
    assert response.json() == {"detail": "category not found: Food"}
    assert client.get("/transactions", headers=bob).json() == []


@pytest.mark.parametrize(
    "csv_payload",
    [
        f"occurred_on,category,amount,note\n2026-11-03,Food,10.00,{'a' * 135_000}\n",
        'occurred_on,category,amount,note\n2026-11-03,Food,10.00,"unclosed',
        "occurred_on,category,amount,note\n2026-11-03,Food,10.00,bad\x00note\n",
    ],
)
def test_import_csv_malformed_or_nul_returns_422(
    client: TestClient, alice: dict[str, str], food: int, csv_payload: str
) -> None:
    _ = food
    response = client.post("/transactions/import", json={"csv": csv_payload}, headers=alice)
    assert response.status_code == 422
    assert client.get("/transactions", headers=alice).json() == []
