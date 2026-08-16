"""
Comparateur de prix d'épicerie - Frontend Dash
Avec connexion Google (session longue) pour usage multi-utilisateurs.
"""
import os
from datetime import timedelta, date

import requests
import pandas as pd
import plotly.express as px
from flask import Flask, session, redirect, request, url_for, has_request_context
from werkzeug.middleware.proxy_fix import ProxyFix
from authlib.integrations.flask_client import OAuth
from dash import Dash, dcc, html, Input, Output, State, dash_table

API_URL = os.getenv("API_URL", "http://backend:8000")
SECRET_KEY = os.getenv("SECRET_KEY", "change-me-in-env")
GOOGLE_CLIENT_ID = os.getenv("GOOGLE_CLIENT_ID")
GOOGLE_CLIENT_SECRET = os.getenv("GOOGLE_CLIENT_SECRET")
SESSION_DAYS = int(os.getenv("SESSION_DAYS", "30"))

# ---------- Flask server + Google OAuth ----------

server = Flask(__name__)
server.secret_key = SECRET_KEY
server.config["PERMANENT_SESSION_LIFETIME"] = timedelta(days=SESSION_DAYS)
server.config["SESSION_COOKIE_SECURE"] = os.getenv("SESSION_COOKIE_SECURE", "true").lower() == "true"

# Derrière Cloudflare Tunnel, les requêtes arrivent en HTTP au conteneur mais
# étaient en HTTPS côté client. ProxyFix corrige request.scheme/host à partir
# des en-têtes X-Forwarded-* pour que url_for(..., _external=True) génère
# des URLs https:// correctes (requis par Google OAuth).
server.wsgi_app = ProxyFix(server.wsgi_app, x_for=1, x_proto=1, x_host=1)

oauth = OAuth(server)
google = oauth.register(
    name="google",
    client_id=GOOGLE_CLIENT_ID,
    client_secret=GOOGLE_CLIENT_SECRET,
    server_metadata_url="https://accounts.google.com/.well-known/openid-configuration",
    client_kwargs={"scope": "openid email profile"},
)


@server.route("/login")
def login():
    redirect_uri = url_for("auth_callback", _external=True)
    return google.authorize_redirect(redirect_uri)


@server.route("/auth/callback")
def auth_callback():
    token = google.authorize_access_token()
    user_info = token.get("userinfo")
    session.permanent = True
    session["user_email"] = user_info["email"]
    session["user_name"] = user_info.get("name", user_info["email"])
    return redirect("/")


@server.route("/logout")
def logout():
    session.clear()
    return redirect("/login")


@server.before_request
def require_login():
    open_paths = ("/login", "/auth/callback")
    if request.path.startswith(open_paths):
        return
    if "user_email" not in session:
        return redirect("/login")


# ---------- Dash app ----------

app = Dash(__name__, server=server, title="Comparateur de prix d'épicerie")

COLORS = {
    "bg": "#111827",
    "card": "#1f2937",
    "text": "#f9fafb",
    "accent": "#22c55e",
    "muted": "#9ca3af",
}

app.index_string = """<!DOCTYPE html>
<html>
    <head>
        {%metas%}
        <meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=1.0">
        <title>{%title%}</title>
        {%favicon%}
        {%css%}
    </head>
    <body>
        {%app_entry%}
        <footer>
            {%config%}
            {%scripts%}
            {%renderer%}
        </footer>
    </body>
</html>"""


def serve_layout():
    """Layout servi à chaque chargement de page, pour afficher l'utilisateur connecté.

    Dash appelle cette fonction une fois au démarrage (hors contexte de requête,
    pour valider la structure) puis à chaque vrai chargement de page. On protège
    donc l'accès à `session` avec has_request_context().
    """
    if has_request_context():
        user_name = session.get("user_name", "?")
        user_email = session.get("user_email", "")
    else:
        user_name = "?"
        user_email = ""

    return html.Div(
        style={"backgroundColor": COLORS["bg"], "minHeight": "100vh", "padding": "16px",
               "fontFamily": "Segoe UI, sans-serif", "color": COLORS["text"]},
        children=[
            dcc.Store(id="user-email-store", data=user_email),

            html.Div(
                style={"display": "flex", "justifyContent": "space-between",
                       "alignItems": "center", "flexWrap": "wrap", "gap": "8px"},
                children=[
                    html.Div([
                        html.H1("🛒 Comparateur de prix d'épicerie",
                                style={"marginBottom": "4px", "fontSize": "clamp(20px, 5vw, 32px)"}),
                        html.P("Compare tes prix relevés en magasin avec ceux collectés automatiquement.",
                               style={"color": COLORS["muted"], "margin": 0}),
                    ]),
                    html.Div(
                        style={"textAlign": "right", "fontSize": "14px"},
                        children=[
                            html.Div("👤 " + user_name, style={"color": COLORS["text"]}),
                            html.A("Se déconnecter", href="/logout",
                                   style={"color": COLORS["muted"], "fontSize": "12px"}),
                        ],
                    ),
                ],
            ),

            html.Div(
                style={"display": "flex", "gap": "16px", "flexWrap": "wrap", "marginTop": "20px"},
                children=[
                    # --- Colonne gauche : ajout manuel ---
                    html.Div(
                        style={"backgroundColor": COLORS["card"], "padding": "20px",
                               "borderRadius": "12px", "flex": "1", "minWidth": "280px"},
                        children=[
                            html.H3("Ajouter un prix"),
                            dcc.Dropdown(id="product-dropdown", placeholder="Produit",
                                         style={"marginBottom": "10px", "color": "#111"}),
                            dcc.Dropdown(id="store-dropdown", placeholder="Magasin",
                                         style={"marginBottom": "10px", "color": "#111"}),
                            dcc.Input(id="price-input", type="number", placeholder="Prix ($)",
                                      style={"width": "100%", "marginBottom": "10px", "padding": "10px",
                                             "boxSizing": "border-box", "fontSize": "16px"}),
                            dcc.Dropdown(
                                id="unit-dropdown",
                                options=[{"label": u, "value": u} for u in ["kg", "lb", "L", "unité"]],
                                placeholder="Unité",
                                style={"marginBottom": "10px", "color": "#111"},
                            ),
                            html.Label("Date du relevé", style={"fontSize": "13px", "color": COLORS["muted"]}),
                            dcc.DatePickerSingle(
                                id="price-date-picker",
                                date=date.today(),
                                display_format="YYYY-MM-DD",
                                style={"marginBottom": "10px", "marginTop": "4px"},
                            ),
                            html.Br(),
                            html.Button("Ajouter le prix", id="add-price-btn", n_clicks=0,
                                        style={"backgroundColor": COLORS["accent"], "border": "none",
                                               "padding": "12px 20px", "borderRadius": "8px",
                                               "color": "#111", "fontWeight": "bold", "cursor": "pointer",
                                               "width": "100%", "marginTop": "10px", "fontSize": "15px"}),
                            html.Div(id="add-price-feedback", style={"marginTop": "10px", "color": COLORS["muted"]}),

                            html.Hr(style={"margin": "24px 0", "borderColor": "#374151"}),

                            html.H3("Ajouter un magasin"),
                            dcc.Input(id="new-store-name", type="text", placeholder="Nom du magasin",
                                      style={"width": "100%", "marginBottom": "10px", "padding": "10px",
                                             "boxSizing": "border-box", "fontSize": "16px"}),
                            dcc.Input(id="new-store-banner", type="text", placeholder="Bannière (optionnel)",
                                      style={"width": "100%", "marginBottom": "10px", "padding": "10px",
                                             "boxSizing": "border-box", "fontSize": "16px"}),
                            html.Button("Ajouter le magasin", id="add-store-btn", n_clicks=0,
                                        style={"backgroundColor": "#374151", "border": "none",
                                               "padding": "12px 20px", "borderRadius": "8px",
                                               "color": COLORS["text"], "fontWeight": "bold", "cursor": "pointer",
                                               "width": "100%", "fontSize": "15px"}),
                            html.Div(id="add-store-feedback", style={"marginTop": "10px", "color": COLORS["muted"]}),

                            html.Hr(style={"margin": "24px 0", "borderColor": "#374151"}),

                            html.H3("Ajouter un produit"),
                            dcc.Input(id="new-product-name", type="text", placeholder="Nom du produit (ex: Lait 2% 2L)",
                                      style={"width": "100%", "marginBottom": "10px", "padding": "10px",
                                             "boxSizing": "border-box", "fontSize": "16px"}),
                            dcc.Input(id="new-product-category", type="text", placeholder="Catégorie (optionnel)",
                                      style={"width": "100%", "marginBottom": "10px", "padding": "10px",
                                             "boxSizing": "border-box", "fontSize": "16px"}),
                            dcc.Dropdown(
                                id="new-product-unit",
                                options=[{"label": u, "value": u} for u in ["kg", "L", "unité"]],
                                placeholder="Unité de référence (pour comparer les prix)",
                                value="kg",
                                style={"marginBottom": "10px", "color": "#111"},
                            ),
                            html.Button("Ajouter le produit", id="add-product-btn", n_clicks=0,
                                        style={"backgroundColor": "#374151", "border": "none",
                                               "padding": "12px 20px", "borderRadius": "8px",
                                               "color": COLORS["text"], "fontWeight": "bold", "cursor": "pointer",
                                               "width": "100%", "fontSize": "15px"}),
                            html.Div(id="add-product-feedback", style={"marginTop": "10px", "color": COLORS["muted"]}),
                        ],
                    ),

                    # --- Colonne droite : comparaison ---
                    html.Div(
                        style={"backgroundColor": COLORS["card"], "padding": "20px",
                               "borderRadius": "12px", "flex": "2", "minWidth": "300px"},
                        children=[
                            html.H3("Comparer un produit"),
                            dcc.Dropdown(id="compare-product-dropdown", placeholder="Choisir un produit",
                                         style={"marginBottom": "16px", "color": "#111"}),
                            dcc.Graph(id="compare-bar-chart", config={"displayModeBar": False}),
                            html.H4("Historique des prix", style={"marginTop": "20px"}),
                            dcc.Graph(id="history-line-chart", config={"displayModeBar": False}),
                            html.Div(id="compare-table-container", style={"overflowX": "auto"}),
                        ],
                    ),
                ],
            ),

            dcc.Interval(id="refresh-interval", interval=60 * 1000, n_intervals=0),
        ],
    )


app.layout = serve_layout


# ---------- Helpers API ----------

def fetch_products():
    try:
        r = requests.get(API_URL + "/products", timeout=5)
        r.raise_for_status()
        return r.json()
    except Exception:
        return []


def fetch_stores():
    try:
        r = requests.get(API_URL + "/stores", timeout=5)
        r.raise_for_status()
        return r.json()
    except Exception:
        return []


# ---------- Callbacks ----------

@app.callback(
    Output("product-dropdown", "options"),
    Output("compare-product-dropdown", "options"),
    Input("refresh-interval", "n_intervals"),
    Input("add-product-btn", "n_clicks"),
)
def update_product_options(_interval, _clicks):
    products = fetch_products()
    options = [{"label": p["name"], "value": p["id"]} for p in products]
    return options, options


@app.callback(
    Output("store-dropdown", "options"),
    Input("refresh-interval", "n_intervals"),
    Input("add-store-btn", "n_clicks"),
)
def update_store_options(_interval, _clicks):
    stores = fetch_stores()
    return [{"label": s["name"], "value": s["id"]} for s in stores]


@app.callback(
    Output("add-store-feedback", "children"),
    Output("new-store-name", "value"),
    Output("new-store-banner", "value"),
    Input("add-store-btn", "n_clicks"),
    State("new-store-name", "value"),
    State("new-store-banner", "value"),
    State("user-email-store", "data"),
    prevent_initial_call=True,
)
def add_store(n_clicks, name, banner, user_email):
    if not name:
        return "⚠️ Donne un nom au magasin.", name, banner
    try:
        r = requests.post(API_URL + "/stores", json={
            "name": name,
            "banner": banner,
            "added_by": user_email,
        }, timeout=5)
        r.raise_for_status()
        return "✅ Magasin « " + name + " » ajouté.", "", ""
    except requests.HTTPError as e:
        return "❌ Erreur: " + e.response.text, name, banner
    except Exception as e:
        return "❌ Erreur: " + str(e), name, banner


@app.callback(
    Output("add-product-feedback", "children"),
    Output("new-product-name", "value"),
    Output("new-product-category", "value"),
    Input("add-product-btn", "n_clicks"),
    State("new-product-name", "value"),
    State("new-product-category", "value"),
    State("new-product-unit", "value"),
    prevent_initial_call=True,
)
def add_product(n_clicks, name, category, unit):
    if not name:
        return "⚠️ Donne un nom au produit.", name, category
    try:
        r = requests.post(API_URL + "/products", json={
            "name": name,
            "category": category,
            "reference_unit": unit or "kg",
        }, timeout=5)
        r.raise_for_status()
        return "✅ Produit « " + name + " » ajouté.", "", ""
    except requests.HTTPError as e:
        return "❌ Erreur: " + e.response.text, name, category
    except Exception as e:
        return "❌ Erreur: " + str(e), name, category


@app.callback(
    Output("add-price-feedback", "children"),
    Input("add-price-btn", "n_clicks"),
    State("product-dropdown", "value"),
    State("store-dropdown", "value"),
    State("price-input", "value"),
    State("unit-dropdown", "value"),
    State("price-date-picker", "date"),
    State("user-email-store", "data"),
    prevent_initial_call=True,
)
def add_price(n_clicks, product_id, store_id, price, unit, price_date, user_email):
    if not all([product_id, store_id, price, unit]):
        return "⚠️ Remplis tous les champs."
    try:
        r = requests.post(API_URL + "/prices", json={
            "product_id": product_id,
            "store_id": store_id,
            "price": price,
            "unit": unit,
            "source": "manual",
            "added_by": user_email,
            "recorded_at": price_date,
        }, timeout=5)
        r.raise_for_status()
        return "✅ Prix ajouté."
    except requests.HTTPError as e:
        return "❌ Erreur: " + e.response.text
    except Exception as e:
        return "❌ Erreur: " + str(e)


@app.callback(
    Output("compare-bar-chart", "figure"),
    Output("history-line-chart", "figure"),
    Output("compare-table-container", "children"),
    Input("compare-product-dropdown", "value"),
    Input("refresh-interval", "n_intervals"),
)
def update_comparison(product_id, _):
    empty_fig = px.bar(title="Sélectionne un produit")
    empty_fig.update_layout(paper_bgcolor=COLORS["card"], plot_bgcolor=COLORS["card"],
                             font_color=COLORS["text"])
    if not product_id:
        return empty_fig, empty_fig, ""

    try:
        r = requests.get(API_URL + "/prices/compare/" + str(product_id), timeout=5)
        r.raise_for_status()
        compare_data = r.json()
    except Exception:
        compare_data = []

    try:
        r2 = requests.get(API_URL + "/prices", params={"product_id": product_id}, timeout=5)
        r2.raise_for_status()
        history_data = r2.json()
    except Exception:
        history_data = []

    # Graphique comparatif (dernier prix par magasin)
    df_compare = pd.DataFrame(compare_data)
    if not df_compare.empty:
        y_col = "price_per_kg" if df_compare["price_per_kg"].notna().any() else "price"
        bar_fig = px.bar(df_compare, x="store_name", y=y_col, color="store_name",
                          text=y_col, title="Prix actuel par magasin")
        bar_fig.update_traces(texttemplate="%{text:.2f} $", textposition="outside")
    else:
        bar_fig = px.bar(title="Aucune donnée")
    bar_fig.update_layout(paper_bgcolor=COLORS["card"], plot_bgcolor=COLORS["card"],
                           font_color=COLORS["text"], showlegend=False, margin=dict(l=10, r=10, t=40, b=10))

    # Graphique d'historique
    df_hist = pd.DataFrame(history_data)
    if not df_hist.empty:
        df_hist["recorded_at"] = pd.to_datetime(df_hist["recorded_at"], format="mixed", utc=True)
        y_col_hist = "price_per_kg" if df_hist["price_per_kg"].notna().any() else "price"
        line_fig = px.line(df_hist.sort_values("recorded_at"), x="recorded_at", y=y_col_hist,
                            color="store_name", markers=True, title="Évolution des prix")
    else:
        line_fig = px.line(title="Aucun historique")
    line_fig.update_layout(paper_bgcolor=COLORS["card"], plot_bgcolor=COLORS["card"],
                            font_color=COLORS["text"], margin=dict(l=10, r=10, t=40, b=10))

    # Table
    table = ""
    if not df_compare.empty:
        cols = ["store_name", "price", "unit", "price_per_kg", "source", "added_by", "recorded_at"]
        table = dash_table.DataTable(
            data=df_compare.to_dict("records"),
            columns=[{"name": c, "id": c} for c in cols],
            style_header={"backgroundColor": "#374151", "color": "white", "fontWeight": "bold"},
            style_cell={"backgroundColor": COLORS["card"], "color": COLORS["text"], "padding": "8px",
                        "fontSize": "13px"},
            style_as_list_view=True,
            style_table={"overflowX": "auto"},
        )

    return bar_fig, line_fig, table


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=8050, debug=False)
