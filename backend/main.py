"""
Comparateur de prix d'épicerie - Backend FastAPI
Expose une API REST pour ajouter/consulter produits, magasins et prix.
"""
import os
from datetime import datetime
from typing import Optional

import psycopg2
import psycopg2.extras
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

DB_HOST = os.getenv("DB_HOST", "db")
DB_PORT = os.getenv("DB_PORT", "5432")
DB_NAME = os.getenv("DB_NAME", "grocery")
DB_USER = os.getenv("DB_USER", "grocery")
DB_PASSWORD = os.getenv("DB_PASSWORD", "grocery")


def get_conn():
    return psycopg2.connect(
        host=DB_HOST, port=DB_PORT, dbname=DB_NAME,
        user=DB_USER, password=DB_PASSWORD,
        cursor_factory=psycopg2.extras.RealDictCursor,
    )


app = FastAPI(title="Comparateur de prix d'épicerie")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


# ---------- Modèles ----------

class StoreIn(BaseModel):
    name: str
    banner: Optional[str] = None
    is_scraped: bool = False
    added_by: Optional[str] = None


class ProductIn(BaseModel):
    name: str
    category: Optional[str] = None
    reference_unit: str = "kg"


class PriceIn(BaseModel):
    product_id: int
    store_id: int
    price: float
    unit: str = Field(description="kg, lb, L, unité...")
    price_per_kg: Optional[float] = None
    source: str = "manual"
    added_by: Optional[str] = None
    recorded_at: Optional[datetime] = Field(
        default=None, description="Date du relevé. Si omis, la date/heure actuelle est utilisée."
    )


UNIT_TO_KG = {
    "kg": 1.0,
    "g": 0.001,
    "lb": 1 / 2.20462,
    "l": 1.0,       # normalisation approximative pour produits liquides denses ~ eau
    "ml": 0.001,
    "unité": None,  # pas de normalisation possible
}


def normalize_price_per_kg(price: float, unit: str) -> Optional[float]:
    factor = UNIT_TO_KG.get(unit.lower())
    if not factor:
        return None
    # prix par unité brute -> prix par kg équivalent
    return round(price / factor, 2)


# ---------- Routes: Stores ----------

@app.get("/stores")
def list_stores():
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT * FROM stores ORDER BY name")
        return cur.fetchall()


@app.post("/stores")
def create_store(store: StoreIn):
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "INSERT INTO stores (name, banner, is_scraped, added_by) VALUES (%s, %s, %s, %s) RETURNING *",
            (store.name, store.banner, store.is_scraped, store.added_by),
        )
        conn.commit()
        return cur.fetchone()


# ---------- Routes: Products ----------

@app.get("/products")
def list_products():
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT * FROM products ORDER BY name")
        return cur.fetchall()


@app.post("/products")
def create_product(product: ProductIn):
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "INSERT INTO products (name, category, reference_unit) VALUES (%s, %s, %s) RETURNING *",
            (product.name, product.category, product.reference_unit),
        )
        conn.commit()
        return cur.fetchone()


# ---------- Routes: Prices ----------

@app.get("/prices")
def list_prices(product_id: Optional[int] = None):
    query = """
        SELECT p.id, p.product_id, pr.name AS product_name,
               p.store_id, s.name AS store_name,
               p.price, p.unit, p.price_per_kg, p.source, p.added_by, p.recorded_at
        FROM prices p
        JOIN products pr ON pr.id = p.product_id
        JOIN stores s ON s.id = p.store_id
    """
    params = ()
    if product_id:
        query += " WHERE p.product_id = %s"
        params = (product_id,)
    query += " ORDER BY p.recorded_at DESC"

    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(query, params)
        return cur.fetchall()


@app.get("/prices/compare/{product_id}")
def compare_price(product_id: int):
    """Retourne, pour un produit donné, le dernier prix connu par magasin (normalisé)."""
    query = """
        SELECT DISTINCT ON (p.store_id)
               s.name AS store_name, p.price, p.unit, p.price_per_kg, p.source, p.added_by, p.recorded_at
        FROM prices p
        JOIN stores s ON s.id = p.store_id
        WHERE p.product_id = %s
        ORDER BY p.store_id, p.recorded_at DESC
    """
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(query, (product_id,))
        rows = cur.fetchall()
        if not rows:
            raise HTTPException(status_code=404, detail="Aucun prix trouvé pour ce produit")
        rows.sort(key=lambda r: r["price_per_kg"] or r["price"])
        return rows


@app.post("/prices")
def add_price(price: PriceIn):
    price_per_kg = price.price_per_kg or normalize_price_per_kg(price.price, price.unit)
    recorded_at = price.recorded_at or datetime.utcnow()
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """INSERT INTO prices (product_id, store_id, price, unit, price_per_kg, source, added_by, recorded_at)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING *""",
            (price.product_id, price.store_id, price.price, price.unit, price_per_kg,
             price.source, price.added_by, recorded_at),
        )
        conn.commit()
        return cur.fetchone()


@app.get("/health")
def health():
    return {"status": "ok", "time": datetime.utcnow().isoformat()}
