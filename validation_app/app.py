"""Aplicación de ejemplo con 5 errores sembrados conocidos para validar QA Studio (Sección 15)."""

from fastapi import FastAPI
from pydantic import BaseModel

app = FastAPI(title="QA Studio Validation App (Seeded Bugs)", version="0.1.0")

_invoices: list[dict] = []
_customers: list[dict] = []


def reset_state() -> None:
    _invoices.clear()
    _customers.clear()


class InvoiceRequest(BaseModel):
    customer: str
    amount: float


class CustomerRequest(BaseModel):
    email: str
    name: str


@app.get("/health")
def health() -> dict:
    # Control sano (CTRL-001)
    return {"status": "ok"}


@app.post("/invoices", status_code=201)
def create_invoice(payload: InvoiceRequest) -> dict:
    # SEED-001: No valida que amount > 0
    item = {"id": len(_invoices) + 1, "customer": payload.customer, "amount": payload.amount}
    _invoices.append(item)
    return item


@app.get("/discounts/calculate")
def calculate_discount(price: float, percent: float) -> dict:
    # SEED-002: Suma el descuento en lugar de restarlo
    discount = price * (percent / 100.0)
    return {"price": price, "percent": percent, "final_price": round(price + discount, 2)}


@app.get("/admin/export")
def admin_export() -> dict:
    # SEED-003: Sin autenticación ni autorización
    return {"records": len(_invoices), "export_ready": True}


@app.get("/items/divide")
def divide_items(a: float, b: float) -> dict:
    # SEED-004: División por cero no controlada -> HTTP 500
    return {"result": a / b}


@app.post("/customers", status_code=201)
def create_customer(payload: CustomerRequest) -> dict:
    # SEED-005: No valida unicidad de email
    item = {"id": len(_customers) + 1, "email": payload.email, "name": payload.name}
    _customers.append(item)
    return item
