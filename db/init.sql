-- Schéma pour le comparateur de prix d'épicerie

CREATE TABLE stores (
    id SERIAL PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,       -- ex: 'Metro', 'IGA', 'Boucherie Daigneault'
    banner TEXT,                     -- ex: 'Metro', 'Sobeys', 'Indépendant'
    is_scraped BOOLEAN DEFAULT FALSE,-- true si un scraper existe pour ce magasin
    added_by TEXT,                   -- email de la personne qui a ajouté le magasin
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE products (
    id SERIAL PRIMARY KEY,
    name TEXT NOT NULL,              -- ex: 'Bœuf haché maigre'
    category TEXT,                   -- ex: 'Viandes'
    reference_unit TEXT DEFAULT 'kg' -- unité de normalisation pour comparer (kg, litre, unité...)
);

CREATE TABLE prices (
    id SERIAL PRIMARY KEY,
    product_id INTEGER NOT NULL REFERENCES products(id) ON DELETE CASCADE,
    store_id INTEGER NOT NULL REFERENCES stores(id) ON DELETE CASCADE,
    price NUMERIC(10,2) NOT NULL,     -- prix tel qu'affiché
    unit TEXT NOT NULL,               -- 'kg', 'lb', 'unité', 'L', etc.
    price_per_kg NUMERIC(10,2),       -- prix normalisé, calculé à l'insertion (pour viande/produits au poids)
    source TEXT NOT NULL DEFAULT 'manual', -- 'manual' ou 'scraped'
    added_by TEXT,                    -- email de la personne qui a saisi le prix (NULL si scrapé)
    recorded_at TIMESTAMPTZ NOT NULL DEFAULT now() -- date du relevé (peut être une date passée)
);

CREATE INDEX idx_prices_product ON prices(product_id);
CREATE INDEX idx_prices_store ON prices(store_id);
CREATE INDEX idx_prices_recorded_at ON prices(recorded_at);

-- Magasins de départ
INSERT INTO stores (name, banner, is_scraped) VALUES
    ('Metro', 'Metro', FALSE),
    ('Boucherie Daigneault', 'Indépendant', FALSE),
    ('IGA', 'Sobeys', FALSE);

-- Produit de départ
INSERT INTO products (name, category, reference_unit) VALUES
    ('Bœuf haché maigre', 'Viandes', 'kg');

-- Prix de départ (basés sur tes données)
-- Metro: 11 $/kg (équivaut à 4.99 $/lb)
INSERT INTO prices (product_id, store_id, price, unit, price_per_kg, source)
VALUES (1, (SELECT id FROM stores WHERE name = 'Metro'), 11.00, 'kg', 11.00, 'manual');

-- Boucherie Daigneault: 19 $/kg
INSERT INTO prices (product_id, store_id, price, unit, price_per_kg, source)
VALUES (1, (SELECT id FROM stores WHERE name = 'Boucherie Daigneault'), 19.00, 'kg', 19.00, 'manual');

-- IGA: 18.99 $/kg
INSERT INTO prices (product_id, store_id, price, unit, price_per_kg, source)
VALUES (1, (SELECT id FROM stores WHERE name = 'IGA'), 18.99, 'kg', 18.99, 'manual');
