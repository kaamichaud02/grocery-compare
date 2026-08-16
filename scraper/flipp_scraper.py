"""
Scraper Flipp - comparateur de prix d'épicerie

Utilise l'API non-officielle de Flipp (backflipp.wishabi.com), utilisée par le
site/l'app Flipp pour afficher les circulaires. Cette API n'est pas documentée
publiquement par Wishabi/Flipp — elle peut changer sans préavis. Si le script
ne retourne plus rien, inspecte la réponse brute (voir --debug) et ajuste le
parsing dans `search_flipp()`.

Fonctionnement:
1. Récupère la liste des produits déjà connus dans ta base (GET /products)
2. Pour chaque produit, cherche des correspondances sur Flipp near ton code postal
3. Filtre les résultats aux magasins déjà enregistrés dans ta base (par nom)
4. Affiche les correspondances trouvées (mode --dry-run par défaut, ne pousse rien)
5. Avec --commit, pousse les prix trouvés vers l'API avec source='scraped'

Usage:
    python flipp_scraper.py                  # dry-run, affiche seulement
    python flipp_scraper.py --commit          # pousse réellement les prix
    python flipp_scraper.py --debug           # affiche les réponses brutes de Flipp
"""
import argparse
import os
import re
import sys
import time
import unicodedata

import requests

API_URL = os.getenv("API_URL", "http://localhost:8000")
POSTAL_CODE = os.getenv("FLIPP_POSTAL_CODE", "")  # ex: J7P2K9 (sans espace)
FLIPP_SEARCH_URL = "https://backflipp.wishabi.com/flipp/items/search"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/120.0 Safari/537.36",
    "Accept": "application/json",
}


def fetch_products():
    r = requests.get(f"{API_URL}/products", timeout=10)
    r.raise_for_status()
    return r.json()


def fetch_stores():
    r = requests.get(f"{API_URL}/stores", timeout=10)
    r.raise_for_status()
    return r.json()


def normalize_text(text):
    """Minuscules, sans accents, pour des comparaisons de mots insensibles à
    la casse et aux accents (ex: 'désossés' -> 'desosses')."""
    text = unicodedata.normalize("NFKD", text)
    text = "".join(c for c in text if not unicodedata.combining(c))
    return text.lower()


def is_relevant(query, item_name, min_word_len=4):
    """Vérifie qu'au moins un mot significatif de la requête apparaît dans le
    nom de l'article. Sert de garde-fou quand on retombe sur 'related_items',
    qui contient beaucoup d'articles hors-sujet."""
    query_words = [w for w in re.findall(r"\w+", normalize_text(query)) if len(w) >= min_word_len]
    item_norm = normalize_text(item_name)
    return any(w in item_norm for w in query_words)


def search_flipp(query, postal_code, debug=False):
    """Interroge l'API Flipp pour un terme de recherche donné.

    Retourne une liste de dicts normalisés: name, price, merchant, raw
    """
    params = {
        "locale": "en-ca",
        "postal_code": postal_code,
        "q": query,
    }
    try:
        resp = requests.get(FLIPP_SEARCH_URL, params=params, headers=HEADERS, timeout=15)
        resp.raise_for_status()
        data = resp.json()
    except Exception as e:
        print(f"  ⚠️  Erreur requête Flipp pour '{query}': {e}")
        return []

    if debug:
        print(f"  [debug] Réponse brute pour '{query}':")
        print(data)

    items = data.get("items", [])
    if not items:
        # Flipp classe parfois les résultats pertinents sous "related_items"
        # plutôt que "items" (ex: correspondance moins exacte sur le nom).
        # On filtre ceux-ci par pertinence pour éviter le bruit.
        candidates = data.get("related_items", [])
        items = [it for it in candidates if it.get("name") and is_relevant(query, it["name"])]
    results = []
    for item in items:
        # La structure exacte des champs peut varier selon les mises à jour de
        # l'API Flipp. Ajuste ici si les clés ont changé.
        name = item.get("name") or item.get("item_name") or ""
        price = item.get("current_price") or item.get("price")
        merchant = (
            item.get("merchant")
            or item.get("merchant_name")
            or (item.get("flyer", {}) or {}).get("merchant")
            or ""
        )
        if not name or price is None:
            continue
        try:
            price = float(price)
        except (TypeError, ValueError):
            continue
        results.append({"name": name, "price": price, "merchant": merchant, "raw": item})
    return results


def match_store(merchant_name, known_stores):
    """Tente de faire correspondre le nom de marchand Flipp à un magasin connu
    dans la base (comparaison insensible à la casse, sous-chaîne)."""
    merchant_lower = merchant_name.lower()
    for store in known_stores:
        if store["name"].lower() in merchant_lower or merchant_lower in store["name"].lower():
            return store
    return None


def detect_unit(item):
    """Essaie de deviner l'unité de vente (lb, kg, unité) à partir du texte
    brut retourné par Flipp. La structure exacte varie selon les circulaires;
    on regarde plusieurs champs texte possibles.

    Retourne 'lb', 'kg', 'unité', ou None si rien de clair n'est détecté
    (dans ce cas, le prix ne sera PAS normalisé en $/kg côté backend).
    """
    raw = item.get("raw", {})
    text_fields = [
        item.get("name", ""),
        raw.get("pre_price_text", ""),
        raw.get("price_text", ""),
        raw.get("post_price_text", ""),
        raw.get("description", ""),
        raw.get("sale_story", ""),
    ]
    combined = " ".join(str(t) for t in text_fields if t).lower()

    # Ordre important: on vérifie kg avant lb (kg peut contenir "kg" isolé),
    # et on cherche des motifs courants de circulaires ("/lb", "4.99 lb", "11$/kg").
    if re.search(r"/\s*kg\b|\bkg\b", combined):
        return "kg"
    if re.search(r"/\s*lb\b|\blb\b|\blbs\b|\bpound", combined):
        return "lb"
    if re.search(r"/\s*100\s?g\b", combined):
        return None  # prix au 100g: pas géré automatiquement, à corriger manuellement
    if re.search(r"\beach\b|\bea\.?\b|/\s*un\b|unité", combined):
        return "unité"
    return None


def fallback_unit_for_category(category):
    """Estimation de dernier recours quand aucun texte d'unité n'est trouvé.

    Au Québec, la viande/boucherie en circulaire est presque toujours vendue
    au lb (même si le prix par kg est aussi affiché). On ne l'applique que
    pour ces catégories — pour tout le reste, mieux vaut ne rien deviner.
    """
    if not category:
        return None
    category_lower = category.lower()
    if any(kw in category_lower for kw in ["viande", "boucherie", "meat"]):
        return "lb"
    return None


def push_price(product_id, store_id, price, unit="unité"):
    payload = {
        "product_id": product_id,
        "store_id": store_id,
        "price": price,
        "unit": unit,
        "source": "scraped",
    }
    r = requests.post(f"{API_URL}/prices", json=payload, timeout=10)
    r.raise_for_status()
    return r.json()


def main():
    parser = argparse.ArgumentParser(description="Scraper Flipp pour le comparateur de prix d'épicerie")
    parser.add_argument("--commit", action="store_true",
                         help="Pousse réellement les prix trouvés (par défaut: dry-run, affiche seulement)")
    parser.add_argument("--postal-code", default=POSTAL_CODE,
                         help="Code postal pour cibler les circulaires locales (ex: J7P2K9)")
    parser.add_argument("--debug", action="store_true", help="Affiche les réponses brutes de Flipp")
    args = parser.parse_args()

    if not args.postal_code:
        print("❌ Aucun code postal fourni. Utilise --postal-code ou la variable FLIPP_POSTAL_CODE.")
        sys.exit(1)

    print(f"🔎 Scraper Flipp — code postal: {args.postal_code} — mode: "
          f"{'COMMIT (écriture réelle)' if args.commit else 'DRY-RUN (aucune écriture)'}")

    products = fetch_products()
    stores = fetch_stores()

    if not products:
        print("Aucun produit trouvé dans la base. Ajoute des produits avant de scraper.")
        return

    total_matches = 0
    for product in products:
        print(f"\n📦 {product['name']}")
        results = search_flipp(product["name"], args.postal_code, debug=args.debug)

        if not results:
            print("  Aucun résultat Flipp pour ce produit.")
            continue

        for item in results:
            store = match_store(item["merchant"], stores)
            store_label = store["name"] if store else f"(non reconnu: {item['merchant']})"

            detected_unit = detect_unit(item)
            if detected_unit:
                unit = detected_unit
                unit_label = unit
            else:
                fallback = fallback_unit_for_category(product.get("category"))
                if fallback:
                    unit = fallback
                    unit_label = f"{fallback} (estimé, à vérifier)"
                else:
                    unit = None
                    unit_label = "⚠️ non détectée"

            print(f"  {item['name']} — {item['price']:.2f} $ [{unit_label}] — {store_label}")

            if store:
                total_matches += 1
                if not unit:
                    print("    ⚠️  Unité non détectée, ce prix ne sera PAS normalisé en $/kg "
                          "(à corriger manuellement au besoin).")
                elif not detected_unit:
                    print("    ℹ️  Unité estimée par défaut pour cette catégorie — vérifie ce prix "
                          "dans l'interface après coup.")
                if args.commit:
                    try:
                        push_price(product["id"], store["id"], item["price"], unit=unit or "unité")
                        print("    ✅ Poussé vers la base")
                    except Exception as e:
                        print(f"    ❌ Erreur d'envoi: {e}")

        time.sleep(1)  # petite pause pour ne pas marteler l'API Flipp

    print(f"\n--- Terminé. {total_matches} correspondance(s) avec un magasin connu"
          f"{' poussée(s) vers la base.' if args.commit else ' (dry-run, rien d’écrit).'}")
    if not args.commit:
        print("Relance avec --commit pour écrire réellement ces prix.")


if __name__ == "__main__":
    main()
