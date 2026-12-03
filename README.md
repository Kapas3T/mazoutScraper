# Suivi des prix du mazout

Un robot relève **toutes les heures** les offres de mazout publiées sur
[mazout.com](https://mazout.com/belgique) : **vendeur, produit, quantité, prix au litre, prix
total, délai de livraison et heure de la mesure**. Il les enregistre dans PostgreSQL, et un
tableau de bord web les affiche.

![Tableau de bord (capture réalisée avec des données de test)](docs/images/dashboard.png)

**Sommaire** :
[Démarrage](#1-démarrage-rapide) ·
[Architecture](#2-architecture) ·
[Fichiers](#3-fichiers) ·
[Scraper](#4-le-scraper) ·
[Base de données](#5-la-base-de-données) ·
[Tableau de bord](#6-le-tableau-de-bord) ·
[Configuration](#7-configuration) ·
[Commandes](#8-commandes-utiles) ·
[À savoir](#9-à-savoir-absolument) ·
[Dépannage](#10-dépannage) ·
[Faire évoluer](#11-faire-évoluer-le-projet)

---

## 1. Démarrage rapide

Prérequis : Docker avec Compose v2 (`docker compose version`).

```bash
cp .env.example .env          # facultatif : localités, quantités, mot de passe
docker compose up -d --build  # construit les images et démarre les 3 services
```

| Après…                    | Il se passe…                                                                  |
|---------------------------|-------------------------------------------------------------------------------|
| ~10 s                     | Postgres est prêt et le tableau de bord répond sur <http://localhost:8080>    |
| ~30 s à 2 min             | le premier relevé est terminé (selon le nombre de localités et de quantités)  |
| chaque heure pile (hh:00) | un nouveau relevé est ajouté                                                  |

---

## 2. Architecture

Trois conteneurs orchestrés par `docker-compose.yml` :

```mermaid
flowchart LR
    M["mazout.com<br/>pages publiques"]
    subgraph compose["docker compose · projet mazout"]
        S["scraper<br/>Python + Playwright<br/>Chromium headless"]
        D[("db<br/>PostgreSQL 16<br/>volume pgdata")]
        W["dashboard<br/>Flask + Gunicorn"]
    end
    U["Navigateur<br/>localhost:8080"]
    CDN["cdn.jsdelivr.net<br/>Chart.js"]

    S -- "1. charge les pages, chaque heure" --> M
    S -- "2. INSERT" --> D
    W -- "3. SELECT" --> D
    U -- "4. GET /" --> W
    U -. "librairie du graphique" .-> CDN
```

| Service     | Image / base                                  | Rôle                                         | Port            |
|-------------|-----------------------------------------------|----------------------------------------------|-----------------|
| `db`        | `postgres:16-alpine`                          | stocke les mesures (volume `pgdata`)         | non exposé      |
| `scraper`   | `mcr.microsoft.com/playwright/python:v1.65.3` | relève les prix et les insère                | aucun           |
| `dashboard` | `python:3.12-slim`                            | affiche les données (lecture seule)          | `8080` → `8000` |

Le scraper et le tableau de bord ne communiquent pas entre eux : **la base est le seul point
de contact**.

---

## 3. Fichiers

```
.
├── docker-compose.yml        # les 3 services, variables d'environnement, volume
├── .env.example              # modèle de configuration (copier en .env)
├── db/
│   └── init.sql              # schéma : table prices + index (exécuté une seule fois)
├── scraper/
│   ├── Dockerfile
│   ├── requirements.txt      # playwright, psycopg
│   └── scraper.py            # tout le robot : navigation, extraction, planification, insertion
└── dashboard/
    ├── Dockerfile
    ├── requirements.txt      # flask, gunicorn, psycopg, tzdata
    ├── app.py                # routes, requêtes SQL, logique « Near me »
    ├── templates/index.html  # page unique (Jinja)
    ├── static/dashboard.js   # graphique, tri des colonnes, géolocalisation
    ├── static/style.css      # styles, mode clair et sombre
    └── data/be_postal_codes.csv   # codes postaux belges et coordonnées (GeoNames)
```

---

## 4. Le scraper

### 4.1 Planification

```mermaid
flowchart LR
    A["Démarrage du conteneur"] --> B["Relevé immédiat<br/>si RUN_ON_START=true"]
    B --> C["Attente jusqu'au<br/>prochain hh:00"]
    C --> D["Relevé"]
    D --> C
    D -. "en cas d'erreur" .-> E["erreur journalisée,<br/>la boucle continue"]
    E --> C
```

- Les relevés sont **alignés sur l'horloge** : avec `SCRAPE_INTERVAL_MINUTES=60`, ils ont lieu à
  hh:00, quel que soit le moment du démarrage.
- Si le processus plante, Docker le relance (`restart: unless-stopped`).

### 4.2 Un relevé, étape par étape

```mermaid
sequenceDiagram
    autonumber
    participant R as run_once
    participant B as Chromium headless
    participant M as mazout.com
    participant DB as PostgreSQL

    R->>R: fixe l'heure T de la mesure (UTC)
    loop chaque localité de LOCATIONS
        R->>B: nouveau contexte navigateur
        B->>M: ouvre /belgique
        R->>B: tape le code postal, choisit la localité
        B-->>R: liste des produits proposés
        loop chaque produit
            R->>B: nouveau contexte, formulaire, clic Comparer
            M-->>B: URL /belgique/offers?areaCode=X&productId=Y
            loop chaque quantité de QUANTITIES
                R->>B: ouvre la même URL avec for=quantité
                B->>M: la page charge ses offres
                R->>B: attend le titre « N offres », lit les cartes
                B-->>R: vendeur, prix/L, total, délai
                R->>R: pause de 2 s
            end
        end
    end
    R->>DB: INSERT de toutes les offres, scraped_at = T
```

Fonctions correspondantes dans `scraper/scraper.py` : `run_once` → `scrape_all` →
`open_search` / `offers_url_for` → `read_offers` → `save`.

### 4.3 Extraction d'une offre

Chaque offre est une carte HTML `article.OfferCard`. Le scraper y lit quatre éléments :

```
┌─ article.OfferCard ────────────────────────────────────────────────────────────────────┐
│  1 275,00 €                                ← .HeaderPrice              → total_price   │
│  1,2750 €/L · 1000L · Mazout Extra         ← .ProductPricePerLiter li  → price_per_l   │
│  [logo]  FC Mazout                         ← .InfoContentTitle         → vendor        │
│  Délais de livraison de 7 jours ouvrables  ← p.summary-1               → delivery_days │
└────────────────────────────────────────────────────────────────────────────────────────┘
```

| Texte sur la page                           | Conversion                       | Valeur stockée          |
|---------------------------------------------|----------------------------------|-------------------------|
| `1 275,00 €`                                | `parse_euro` (espaces, virgule)  | `1275.00`               |
| `1,2750 €/L`                                | `parse_euro`                     | `1.2750`                |
| `Délais de livraison de 7 jours ouvrables`  | `parse_days` (regex `\d+ jours`) | `7`                     |
| `4000 Liège` (localité choisie)             | `split_location`                 | `4000` + `Liège`        |

### 4.4 Choix techniques à connaître

| Choix                                                      | Pourquoi                                                                                                   |
|------------------------------------------------------------|------------------------------------------------------------------------------------------------------------|
| Navigateur headless (Playwright) plutôt que `requests`     | le site affiche les offres **dans le navigateur**, après le chargement : le HTML brut n'en contient aucune |
| Passer par le formulaire du site                           | les identifiants de produit et de zone **changent selon la région** (H0/H7 = `productId=10` à Liège)       |
| Taper **seulement le code postal**                         | la recherche du site ne comprend pas « 4000 Liège » ; on choisit ensuite la bonne localité dans la liste   |
| Nouveau contexte navigateur pour chaque recherche          | le site garde la dernière recherche en `sessionStorage`, ce qui bloque la suivante                         |
| Une seule heure `T` par relevé                             | toutes les offres d'un relevé partagent le même `scraped_at`, ce qui facilite les comparaisons             |
| Pause de 2 s, une page à la fois, 2 tentatives par page    | ménager le site ; une page en échec n'interrompt pas le reste du relevé                                    |
| Lecture du **texte français** (`/belgique`)                | l'analyse repose sur « offres », « jours », etc.                                                           |

---

## 5. La base de données

Une seule table, `prices` ; **une ligne = une offre d'un vendeur à un instant donné**.

```mermaid
erDiagram
    prices {
        bigserial id PK
        timestamptz scraped_at "heure de la mesure, en UTC"
        text vendor "nom du vendeur"
        text product "Mazout Extra ou Mazout H0/H7"
        integer quantity_l "litres commandés"
        text postal_code "ex. 4000"
        text locality "ex. Liège"
        numeric price_per_l "EUR par litre, TVA et livraison comprises"
        numeric total_price "EUR pour quantity_l"
        integer delivery_days "jours ouvrables"
        text source "mazout.com"
    }
```

Index : `scraped_at DESC`, et `(postal_code, locality, product, quantity_l, scraped_at DESC)`
pour les filtres du tableau de bord.

Exemples de requêtes (`docker compose exec db psql -U mazout mazout`) :

```sql
-- Dernier relevé, toutes localités confondues
SELECT * FROM prices
WHERE scraped_at = (SELECT max(scraped_at) FROM prices)
ORDER BY postal_code, product, quantity_l, price_per_l;

-- Prix minimum par jour (Bruxelles, Mazout Extra, 1000 L)
SELECT date_trunc('day', scraped_at AT TIME ZONE 'Europe/Brussels') AS jour,
       min(price_per_l) AS prix_min
FROM prices
WHERE postal_code = '1000' AND product = 'Mazout Extra' AND quantity_l = 1000
GROUP BY jour ORDER BY jour;
```

---

## 6. Le tableau de bord

### 6.1 Traitement d'une requête

```mermaid
flowchart TD
    R["GET / avec location, product, quantity, range"] --> N{"paramètre near ?"}
    N -- oui --> P["position ou code postal<br/>→ localité relevée la plus proche"]
    P --> X["redirection vers /?location=…&near_km=…"]
    N -- non --> E{"base vide ?"}
    E -- oui --> V["page « No data yet »"]
    E -- non --> F["résolution des filtres<br/>valeur par défaut si absente"]
    F --> Q["requêtes SQL :<br/>dernier relevé, historique,<br/>ordre des vendeurs, fraîcheur"]
    Q --> T["rendu Jinja + données du graphique en JSON"]
    T --> J["dashboard.js : graphique,<br/>tri des colonnes, bouton Near me"]
```

Valeurs par défaut : la localité relevée le plus récemment, le premier produit, 1000 L et 7 jours.

| Zone de la page            | Contenu                                                                                 |
|----------------------------|-----------------------------------------------------------------------------------------|
| Titre                      | sélecteur de localité + bouton **Near me**                                              |
| Filtres                    | produit, quantité, période (24 h, 7 j, 30 j, 90 j, tout), appliqués dès qu'on les change |
| Tuiles                     | offre la moins chère, nombre d'offres, heure du dernier relevé                          |
| *Latest prices*            | dernier relevé ; **cliquer sur un en-tête trie la colonne** (▲/▼)                       |
| *Price per litre over time*| une courbe par vendeur ; le survol affiche tous les prix de l'heure survolée            |
| *All measurements*         | toutes les lignes de la période (300 maximum dans le tableau), triables                 |
| Pied de page               | heure des dernières données ; ⚠ si rien n'est arrivé depuis plus de 2 h                 |

### 6.2 Bouton « Near me »

```mermaid
flowchart TD
    B["Clic sur Near me"] --> S{"HTTPS ou localhost,<br/>et géolocalisation disponible ?"}
    S -- non --> F["champ « Your postal code »"]
    S -- oui --> G{"autorisation accordée ?"}
    G -- non --> F
    G -- oui --> C["coordonnées arrondies à 0,01°<br/>environ 1 km"]
    C --> SV["GET /?near=50.64,5.57"]
    F --> SV2["GET /?near=4000"]
    SV --> D["serveur : distance vers chaque localité relevée<br/>coordonnées GeoNames embarquées"]
    SV2 --> D
    D --> OUT["redirection vers la plus proche<br/>« about N km »"]
```

- Aucune donnée de position ne quitte votre serveur : la base de codes postaux est embarquée
  (`dashboard/data/be_postal_codes.csv`).
- Le bouton ne propose **que des localités déjà relevées**. Pour couvrir votre commune, ajoutez-la
  à `LOCATIONS`.

### 6.3 Règles du graphique

- **Une couleur par vendeur**, attribuée selon l'ordre de première apparition dans la localité :
  un filtre ne repeint jamais un vendeur. Au-delà de 8 vendeurs, les suivants sont en gris.
- Une **interruption de la courbe** indique que le vendeur n'avait pas d'offre pendant cette période.
- Graduations sur des heures et des jours ronds, heure de Bruxelles.
- Chart.js est chargé depuis jsDelivr (version figée, avec contrôle d'intégrité SRI). Sans accès
  au CDN, les tableaux restent utilisables.

---

## 7. Configuration

Tout se règle dans `.env` (chaque variable a une valeur par défaut). Appliquer les changements
avec `docker compose up -d` (aucune reconstruction nécessaire).

| Variable                      | Défaut          | Effet                                                                     |
|-------------------------------|-----------------|---------------------------------------------------------------------------|
| `LOCATIONS`                   | `1000`          | codes postaux, séparés par des virgules ; préciser `4000 Liège` si besoin |
| `QUANTITIES`                  | `500,1000,2000` | volumes relevés, en litres (le prix au litre dépend du volume)            |
| `PRODUCTS`                    | *(tous)*        | limiter à certains produits, ex. `Mazout Extra`                           |
| `SCRAPE_INTERVAL_MINUTES`     | `60`            | fréquence des relevés                                                     |
| `RUN_ON_START`                | `true`          | relevé immédiat au démarrage du conteneur                                 |
| `PAGE_TIMEOUT_SECONDS`        | `45`            | délai maximal d'attente d'une page                                        |
| `PAUSE_BETWEEN_PAGES_SECONDS` | `2`             | pause entre deux pages                                                    |
| `DASHBOARD_PORT`              | `8080`          | port du tableau de bord sur la machine hôte                               |
| `POSTGRES_DB/USER/PASSWORD`   | `mazout`        | identifiants de la base                                                   |

**Charge par relevé** = localités × produits × quantités pages. Exemple : 3 × 2 × 3 = 18 pages,
soit 1 à 2 minutes.

---

## 8. Commandes utiles

```bash
docker compose ps                                  # état des services
docker compose logs -f scraper                     # suivre les relevés
docker compose run --rm scraper python scraper.py --once --dry-run   # test : affiche les offres sans rien enregistrer
docker compose exec db psql -U mazout mazout       # console SQL
docker compose exec -T db pg_dump -U mazout mazout > sauvegarde.sql  # sauvegarde
docker compose exec -T db psql -U mazout mazout < sauvegarde.sql     # restauration
docker compose up -d --build                       # après une modification du code
docker compose down                                # arrêt (données conservées)
docker compose down -v                             # arrêt ET suppression des données
```

Journal normal d'un relevé :

```
INFO 4000 Liège: products ['Mazout Extra', 'Mazout H0/H7']
INFO 4000 Liège | Mazout Extra | 1000 L: 3 offers
INFO 4000 Liège | Mazout H0/H7 | 1000 L: 0 offers
INFO 9000 Gent: products ['Mazout Extra', 'Mazout H0/H7']
INFO 9000 Gent | Mazout Extra | 1000 L: 3 offers
INFO 9000 Gent | Mazout H0/H7 | 1000 L: 0 offers
INFO Run finished: 6 offers in 15s
INFO Next run in 50 min
```

---

## 9. À savoir absolument

- **Dépendance au site** : le scraper lit la page rendue. Si mazout.com change sa mise en page,
  les sélecteurs `OfferCard`, `InfoContentTitle`, `ProductPricePerLiter`, `HeaderPrice` et
  `p.summary-1` sont à adapter dans `scraper.py`. Le signal d'alerte : des `0 offers` ou des
  *timeouts* partout.
- **`0 offers` pour un seul produit ou une seule quantité est normal** : aucun vendeur ne le livre
  à cet endroit. Rien n'est alors enregistré.
- **Heures** : stockées en UTC (`timestamptz`), affichées à l'heure de Bruxelles.
- **Prix** : TVA et livraison comprises, tels qu'affichés par le site.
- **`init.sql` ne s'exécute qu'à la création du volume** : modifier le schéma ou le mot de passe
  ensuite n'a aucun effet sur une base existante (utiliser `ALTER TABLE`, ou `down -v`).
- **Pas d'authentification** sur le tableau de bord (lecture seule). Ne l'exposez pas sur Internet
  sans reverse proxy et mot de passe. La base n'est pas exposée.
- **Near me en HTTP** depuis une autre machine : le navigateur refuse la géolocalisation, et le
  champ code postal prend le relais. Pour la vraie géolocalisation, servez le tableau de bord en
  HTTPS (Caddy ou Traefik, par exemple).
- **Usage du site** : relevé horaire, une page à la fois. Consultez les
  [conditions générales](https://mazout.com/belgique/conditions-generales) de mazout.com avant
  d'augmenter la fréquence ou le volume.

---

## 10. Dépannage

| Symptôme                                        | Cause probable                                   | Solution                                                         |
|-------------------------------------------------|--------------------------------------------------|------------------------------------------------------------------|
| Page « No data yet »                            | premier relevé en cours ou en échec              | `docker compose logs scraper`                                    |
| `Could not resolve location '…'`                | code postal inconnu du site ou faute de frappe   | vérifier sur mazout.com, préciser la localité (`4000 Liège`)     |
| `0 offers` / *timeouts* partout                 | site modifié ou inaccessible                     | `--dry-run`, puis adapter les sélecteurs (§ 9)                   |
| ⚠ « over 2 hours ago » en pied de page          | scraper arrêté ou en échec répété                | `docker compose ps`, puis les journaux                           |
| Graphique absent, tableaux présents             | CDN jsDelivr bloqué                              | autoriser `cdn.jsdelivr.net` ou héberger Chart.js dans `static/` |
| `password authentication failed`                | mot de passe changé après la création du volume  | remettre l'ancien, ou `docker compose down -v`                   |
| Chromium plante (`Target closed`)               | mémoire partagée insuffisante                    | augmenter `shm_size` du service `scraper`                        |
| Near me demande le code postal                  | page servie en HTTP hors `localhost`             | normal (§ 9), ou passer en HTTPS                                 |

---

## 11. Faire évoluer le projet

**Suivre une nouvelle commune** : l'ajouter à `LOCATIONS` dans `.env`, puis `docker compose up -d`.

**Enregistrer un champ de plus** (ex. l'économie affichée par le site) :

```mermaid
flowchart LR
    A["1. db : ALTER TABLE prices<br/>ADD COLUMN …"] --> B["2. scraper.py : lire le champ<br/>dans EXTRACT_CARDS_JS"]
    B --> C["3. scraper.py : l'ajouter<br/>à Offer et à save()"]
    C --> D["4. app.py + index.html :<br/>l'afficher"]
    D --> E["5. docker compose<br/>up -d --build"]
```

Mettez aussi à jour `db/init.sql` pour les nouvelles installations.

**Changer de source** : seul `scraper.py` connaît mazout.com. Une autre source doit produire les
mêmes objets `Offer` ; la base et le tableau de bord restent inchangés.

**Mettre Playwright à jour** : changer la version **à la fois** dans `scraper/requirements.txt`
et dans le tag de l'image de `scraper/Dockerfile`.

---

*Coordonnées des codes postaux : [GeoNames](https://www.geonames.org/), licence
[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).*
