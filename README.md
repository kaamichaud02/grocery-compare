# Comparateur de prix d'épicerie

Petite application self-hosted pour comparer les prix relevés en magasin et,
éventuellement, ceux collectés automatiquement (scraping).

## Stack

- **PostgreSQL** — stockage des produits, magasins, prix (avec historique)
- **FastAPI** — API REST (`/products`, `/stores`, `/prices`, `/prices/compare/{id}`)
- **Dash** — interface web : ajout manuel + graphiques de comparaison et d'historique
- **Docker Compose** — déploiement, compatible Portainer

## Démarrage rapide

Cette version se connecte à un serveur PostgreSQL existant (ex: `192.168.250.200`)
plutôt que d'en déployer un dans Docker.

### 1. Préparer la base sur ton serveur PostgreSQL

Depuis une machine qui a accès à `192.168.250.200` :

```bash
createdb -h 192.168.250.200 -U <ton_user_admin> grocery
psql -h 192.168.250.200 -U <ton_user_admin> -d grocery -f db/init.sql
```

Ajuste au besoin le rôle/utilisateur applicatif (`grocery` par défaut dans
`.env.example`) — crée-le sur ton serveur s'il n'existe pas encore :

```sql
CREATE ROLE grocery WITH LOGIN PASSWORD 'change-me';
GRANT ALL PRIVILEGES ON DATABASE grocery TO grocery;
```

### 2. Configurer les identifiants

```bash
cd grocery-compare
cp .env.example .env
# éditer .env avec l'host, le user et le mot de passe réels
```

### 3. Lancer les conteneurs

```bash
docker compose up -d --build
```

- Interface web : http://<ton-serveur>:8050
- API (Swagger) : http://<ton-serveur>:8000/docs

Sur Portainer : "Stacks" → "Add stack" → coller le contenu de `docker-compose.yml`,
puis ajouter les variables `DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_USER`, `DB_PASSWORD`
dans la section "Environment variables" du stack (équivalent du `.env`).

## Données de départ

Le fichier `db/init.sql` crée automatiquement, au premier démarrage :
- 3 magasins : Metro, Boucherie Daigneault, IGA
- 1 produit : Bœuf haché maigre
- Les 3 prix que tu as relevés (11 $/kg Metro, 19 $/kg Boucherie Daigneault, 18.99 $/kg IGA)

Pour ajouter d'autres produits/magasins, utilise l'interface Dash ou l'API directement :

```bash
curl -X POST http://localhost:8000/products \
  -H "Content-Type: application/json" \
  -d '{"name": "Lait 2% 2L", "category": "Produits laitiers", "reference_unit": "L"}'
```

## Normalisation des prix

Les prix sont normalisés en `price_per_kg` automatiquement à l'insertion quand
l'unité est kg, g ou lb, pour permettre une vraie comparaison peu importe
comment le prix est affiché en magasin (ex: 4,99 $/lb vs 11 $/kg).

## Connexion Google (multi-utilisateurs)

L'app demande maintenant une connexion Google avant d'accéder à l'interface,
avec une session longue (30 jours par défaut) — utile pour un usage mobile,
pas besoin de se reconnecter à chaque fois.

### 1. Créer les identifiants OAuth dans Google Cloud Console

1. Va sur https://console.cloud.google.com/apis/credentials
2. Crée un projet (ou réutilise un projet existant)
3. "Configure consent screen" → type **External** → remplis les infos de base
   (nom de l'app, email de support) → publie-le en mode "Testing" ou "In production"
   (en "Testing", ça marche pour n'importe quel compte Gmail tant que tu ne dépasses
   pas 100 utilisateurs test — largement suffisant ici)
4. "Create Credentials" → "OAuth client ID" → type **Web application**
5. Sous "Authorized redirect URIs", ajoute :
   - `https://<ton-domaine-kaa.zone>/auth/callback` (si exposé via Cloudflare Tunnel)
   - `http://localhost:8050/auth/callback` (pratique pour tester en local)
6. Copie le **Client ID** et le **Client Secret** générés

### 2. Configurer le `.env`

Ajoute à ton `.env` (voir `.env.example`) :

```bash
GOOGLE_CLIENT_ID=...
GOOGLE_CLIENT_SECRET=...
SECRET_KEY=...   # génère avec: python -c "import secrets; print(secrets.token_hex(32))"
SESSION_DAYS=30
SESSION_COOKIE_SECURE=true   # false seulement si tu testes en HTTP local sans HTTPS
```

### 3. Exposer l'app en HTTPS

Google OAuth exige une URL de redirection en HTTPS (sauf `localhost`). Puisque
ton homelab utilise déjà Cloudflare Tunnel + `kaa.zone`, le plus simple est
d'exposer le service `frontend` (port 8050) de la même façon que tes autres
services — pas besoin de Cloudflare Access/Zero Trust par-dessus, puisque
Google gère déjà l'authentification.

### Migration si ta base `grocery` existe déjà

Si tu as déjà exécuté l'ancien `init.sql`, ajoute juste les nouvelles colonnes
dans pgAdmin (Query Tool sur la base `grocery`) :

```sql
ALTER TABLE stores ADD COLUMN IF NOT EXISTS added_by TEXT;
ALTER TABLE stores ADD COLUMN IF NOT EXISTS created_at TIMESTAMPTZ NOT NULL DEFAULT now();
ALTER TABLE prices ADD COLUMN IF NOT EXISTS added_by TEXT;
```

## Scraper Flipp (manuel)

Le dossier `scraper/` contient un script qui interroge l'API non-officielle de
Flipp (utilisée par leur site/app pour afficher les circulaires) et propose
des correspondances avec tes produits et magasins déjà enregistrés.

⚠️ **Important** : cette API n'est pas documentée officiellement par Wishabi/Flipp.
Elle peut changer de structure sans préavis — si le script ne retourne plus
rien, il faudra probablement ajuster le parsing dans `search_flipp()`
(fonction dans `scraper/flipp_scraper.py`), en particulier les noms des champs
JSON retournés (`--debug` affiche la réponse brute pour t'aider à voir ce qui
a changé).

### Utilisation

```bash
# Renseigne ton code postal dans .env (FLIPP_POSTAL_CODE), sans espace

# Mode dry-run (par défaut) — affiche les correspondances trouvées, n'écrit rien
docker compose --profile tools run --rm scraper

# Mode réel — pousse les prix trouvés vers la base (source: 'scraped')
docker compose --profile tools run --rm scraper --commit

# Mode debug — affiche aussi les réponses JSON brutes de Flipp
docker compose --profile tools run --rm scraper --debug
```

Le scraper ne se lance **jamais automatiquement** (il est sous un "profile"
Docker Compose dédié) — tu dois explicitement lancer la commande à chaque fois,
comme demandé.

### Comment ça matche les magasins

Le script compare le nom du marchand retourné par Flipp (ex: "Metro", "IGA")
au nom de tes magasins déjà enregistrés dans la base, de façon insensible à
la casse. Si un marchand Flipp ne correspond à aucun magasin connu, la ligne
est affichée mais ignorée (rien n'est poussé) — ajoute d'abord le magasin via
l'interface si tu veux capter ses prix.

### Mode découverte — création automatique de produits

Par défaut, le scraper part de tes produits existants et cherche leurs prix.
Avec `--discover`, tu peux au contraire lui donner des termes génériques et le
laisser créer les produits automatiquement :

```bash
# dry-run — affiche ce qui serait créé, sans rien écrire
docker compose --profile tools run --rm scraper --discover poulet boeuf

# création réelle
docker compose --profile tools run --build --rm scraper --discover poulet --commit
```

Le script évite les doublons évidents (comparaison approximative des noms,
insensible aux accents/casse) — mais reste prudent :

⚠️ **Un terme trop générique (ex: "poulet" seul) peut créer beaucoup de
produits d'un coup** (une entrée par variante trouvée en circulaire — poitrine,
pilon, entier, biologique, etc.). Lance toujours d'abord en dry-run pour voir
la liste avant de `--commit`. Tu peux ensuite supprimer les produits non
désirés directement dans pgAdmin.

### Limites connues

- Les prix "au poids" (ex: viande) ne sont pas toujours normalisés
  correctement en $/kg par ce script simple — vérifie dans l'interface
  après un `--commit` et corrige manuellement au besoin.
- Le matching produit se fait sur le nom exact que tu as donné à tes produits
  dans l'app — un nom trop générique ("Lait") donnera beaucoup de résultats à
  trier, un nom trop précis ("Lait Natrel 2% 2L") pourrait ne rien trouver si
  la circulaire utilise une formulation différente. Ajuste au besoin.

## Prochaines étapes possibles

1. **Scraper** : ajouter un service `scraper/` (Python + BeautifulSoup ou Playwright)
   qui pousse des lignes dans `/prices` avec `source: "scraped"` via l'API, sur un
   cron (ou via n8n, comme tes autres automatisations).
2. **Alertes** : notifier (Telegram, comme ton bot Factorio) quand un prix descend
   sous un seuil.
3. **Comparateur de panier complet** : additionner plusieurs produits par magasin
   pour trouver le panier le moins cher au total.
4. **Authentification** : si exposé hors du LAN, passer par Cloudflare Tunnel +
   Zero Trust comme le reste de ton homelab (`kaa.zone`).
