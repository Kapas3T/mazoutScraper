# Suivi des prix du mazout – Suisse romande

---
# DISCLAIMER : Ce projet est en majeure partie codé par IA.
---

Un robot relève **à heure fixe** (par défaut chaque heure, de 7 h à 18 h) les prix du mazout publiés par les vendeurs suisses, pour
les codes postaux (NPA) et les quantités choisis : **vendeur, produit, quantité, prix en CHF par
100 L, prix total, date de livraison et heure de la mesure**. Il les enregistre dans PostgreSQL,
et un tableau de bord web les affiche.

![Tableau de bord (capture réalisée avec des données de test)](docs/images/dashboard.png)

**Sommaire** :
[Démarrage](#1-démarrage-rapide) ·
[Architecture](#2-architecture) ·
[Cohabitation](#3-cohabitation-avec-dautres-conteneurs) ·
[Fichiers](#4-fichiers) ·
[Sources](#5-les-sources-de-prix) ·
[Scraper](#6-le-scraper) ·
[Base de données](#7-la-base-de-données) ·
[Tableau de bord](#8-le-tableau-de-bord) ·
[Configuration](#9-configuration) ·
[Commandes](#10-commandes-utiles) ·
[À savoir](#11-à-savoir-absolument) ·
[Dépannage](#12-dépannage) ·
[Faire évoluer](#13-faire-évoluer-le-projet)

---

## 1. Démarrage rapide

Prérequis : Docker avec Compose v2 (`docker compose version`).

```bash
cp .env.example .env          # choisir ses NPA (LOCATIONS) et quantités
docker compose up -d --build  # construit les images et démarre les 3 services
```

| Après…                    | Il se passe…                                                                 |
|---------------------------|------------------------------------------------------------------------------|
| ~10 s                     | Postgres est prêt et le tableau de bord répond sur <http://localhost:8080>   |
| ~1 à 2 min                | le premier relevé est terminé (environ 7 s par NPA et par quantité)          |
| chaque heure pile (hh:00) | un nouveau relevé est ajouté                                                 |

> Par défaut, le tableau de bord n'est accessible **que depuis la machine elle-même**
> (`127.0.0.1`). Pour y accéder depuis le réseau : `DASHBOARD_BIND=0.0.0.0` dans `.env` (voir § 3).

---

## 2. Architecture

```mermaid
flowchart LR
    subgraph web["Internet"]
        MG["migrol.ch"]
        RY["roy-mazout-diesel.ch"]
        CDN["cdn.jsdelivr.net<br/>Chart.js"]
    end
    subgraph host["Serveur Docker"]
        subgraph net["réseau privé mazout_net"]
            S["scraper<br/>Python + Playwright<br/>Chromium headless"]
            D[("db<br/>PostgreSQL 16<br/>volume mazout_pgdata")]
            W["dashboard<br/>Flask + Gunicorn :8000"]
        end
        P["port hôte<br/>127.0.0.1:8080"]
    end
    U["Navigateur"]

    S -- "1. lit les prix, chaque heure" --> MG
    S -- "1. lit les prix, chaque heure" --> RY
    S -- "2. INSERT" --> D
    W -- "3. SELECT<br/>+ inscriptions aux alertes" --> D
    P --> W
    U -- "4. GET /" --> P
    U -. "librairie du graphique" .-> CDN
```

| Service     | Image / base                                  | Rôle                                   | Ports publiés                      |
|-------------|-----------------------------------------------|----------------------------------------|------------------------------------|
| `db`        | `postgres:16-alpine`                          | stocke les mesures                     | aucun                              |
| `scraper`   | `mcr.microsoft.com/playwright/python:v1.65.3` | relève les prix, crée la table         | aucun (sortie Internet seulement)  |
| `dashboard` | `python:3.12-slim`                            | affiche les données, gère les alertes  | `DASHBOARD_BIND:DASHBOARD_PORT`    |

Le scraper et le tableau de bord ne se parlent pas : **la base est leur seul point de contact**.

---

## 3. Cohabitation avec d'autres conteneurs

Le projet est conçu pour tourner sur un serveur déjà occupé, sans rien perturber :

```mermaid
flowchart TB
    subgraph server["Serveur"]
        subgraph m["projet mazout · réseau mazout_net"]
            db1[("mazout-db-1")]
            sc1["mazout-scraper-1"]
            da1["mazout-dashboard-1"]
        end
        subgraph o["autre projet · son propre réseau"]
            x1["autre-app-1"]
            x2[("autre-db-1")]
        end
        RP["reverse proxy éventuel<br/>nginx, Caddy, Traefik"]
    end
    RP -- "127.0.0.1:8080" --> da1
    m ~~~ o
```

| Mesure                                     | Effet                                                                                    |
|--------------------------------------------|------------------------------------------------------------------------------------------|
| Un **réseau dédié** `net` (→ `mazout_net`) | les 3 services communiquent entre eux ; les autres conteneurs ne les voient pas          |
| Sous-réseau **choisi par Docker**          | aucun conflit d'adresses avec les réseaux existants                                      |
| **Aucun `container_name`**                 | noms préfixés par le projet (`mazout-db-1`…) : pas de collision                          |
| **Base non exposée**                       | Postgres n'est joignable que depuis `mazout_net`                                         |
| **Un seul port publié**, configurable      | `DASHBOARD_PORT` (défaut 8080) sur `DASHBOARD_BIND` (défaut `127.0.0.1`)                 |
| **Priorité CPU** (`cpu_shares`)            | le scraper (Chromium) passe après les autres conteneurs quand le serveur est chargé ; pas de plafond CPU strict, car il n'est pas supporté par tous les noyaux (NAS, Raspberry Pi) |
| **Limites mémoire**                        | db 512 Mo · scraper 1 Go · dashboard 256 Mo                                              |
| **Rotation des journaux**                  | 3 fichiers de 10 Mo maximum par service : le disque ne se remplit pas                    |
| **Volume nommé** `mazout_pgdata`           | données isolées, supprimées seulement par `docker compose down -v`                       |
| `COMPOSE_PROJECT_NAME`                     | change le préfixe de tout (conteneurs, réseau, volume) pour lancer une 2ᵉ copie          |

---

## 4. Fichiers

```
.
├── docker-compose.yml          # 3 services, réseau privé, limites, journaux, volume
├── VERSION                     # numéro de version affiché en pied de page (à incrémenter à chaque sortie)
├── .env.example                # modèle de configuration (copier en .env)
├── data/
│   └── ch_postal_codes.csv     # NPA suisses + coordonnées (GeoNames), utilisé par les 2 images
├── scraper/
│   ├── Dockerfile              # contexte de build = racine du dépôt
│   ├── scraper.py              # boucle horaire, schéma SQL et migrations, enregistrement
│   ├── common.py               # Offer, Location, réglages, NPA, analyse des textes
│   └── sources/
│       ├── __init__.py         # registre des sources
│       ├── migrol.py           # Migrol : navigateur headless
│       ├── agrola.py           # Agrola : navigateur headless (calculateur fenaco)
│       └── roy.py              # Roy Mazout : simple requête HTTP
├── shared/
│   ├── runwindow.py            # quand relever (intervalle, START_TIME/END_TIME, jours ouvrables), utilisé par les 2 images
│   └── alertdb.py              # tables des alertes e-mail, limites et choix permis (§ 8.6)
└── dashboard/
    ├── Dockerfile
    ├── app.py                  # routes, requêtes SQL, choix de la langue, « Près de chez moi »
    ├── alerts.py               # alertes e-mail : inscription, confirmation, gestion, désabonnement
    ├── i18n.py                 # tous les textes de l'interface, FR et EN côte à côte
    ├── templates/              # base.html (cadre commun), index.html (prix), guide*.html (guide), alerts/ (alertes)
    └── static/                 # dashboard.js, alerts.js, style.css, guide/ (illustrations du guide)
```

---

## 5. Les sources de prix

Il n'existe **pas de comparateur suisse public** listant tous les vendeurs (contrairement à la
Belgique). Le projet lit donc les prix **directement sur les sites des vendeurs** qui les publient :

| Source (`SOURCES`) | Vendeur              | Zone couverte                                       | Méthode                              | Produits            |
|--------------------|----------------------|-----------------------------------------------------|--------------------------------------|---------------------|
| `migrol`           | Migrol               | toute la Suisse, prix **par NPA**                   | page de commande publique, Chromium  | Eco, Premium        |
| `agrola`           | Agrola (fenaco/LANDI)| toute la Suisse, prix du magasin Agrola le plus proche du NPA | calculateur public, Chromium | Eco (souvent seul) |
| `roy`              | Roy Mazout et Diesel | **50 km** autour de Villeret (Jura bernois, NE, JU) | page de prix statique, requête HTTP  | Eco, Premium        |

Les noms commerciaux sont **regroupés en deux qualités** pour comparer les vendeurs entre eux :

| Qualité   | Migrol            | Roy          | Agrola       |
|-----------|-------------------|--------------|--------------|
| `Eco`     | MIGROL ECO Plus®  | Mazout Eco-Plus | AGROLA 130 |
| `Premium` | MIGROL GREENLIFE® | Mazout Greenlife | AGROLA 160 |

Les anciennes lignes `Eco Plus` / `Greenlife` (avant l'ajout d'Agrola) sont renommées en `Eco` /
`Premium` au démarrage du scraper : rien n'est supprimé.

Sources étudiées et écartées : HeizOel24.ch (aucun vendeur en Suisse romande), VAROPreem (commande
en ligne refusée pour tous les NPA testés), Directmazout.ch (enchères privées), Comparis (bloque
les robots), AVIA (pas de prix public par NPA).

---

## 6. Le scraper

### 6.1 Planification

```mermaid
flowchart LR
    A["Démarrage du conteneur"] --> T["Création de la table<br/>si elle n'existe pas"]
    T --> B["Relevé immédiat si RUN_ON_START=true<br/>et si l'heure est dans la plage"]
    B --> C["Attente jusqu'au prochain hh:00<br/>compris entre START_TIME et END_TIME"]
    C --> D["Relevé"]
    D --> C
    D -. "en cas d'erreur" .-> E["erreur journalisée,<br/>la boucle continue"]
    E --> C
```

Exemple avec `START_TIME=07:00` et `END_TIME=18:00` : relevés à 07:00, 08:00 … 18:00, puis
attente jusqu'à 07:00 le lendemain (les vendeurs ne changent pas leurs prix la nuit). Avec
`ONLY_INCLUDE_WORKDAYS=true` (défaut), pas de relevé le samedi ni le dimanche : après vendredi 18:00,
le suivant est lundi 07:00. Une plage qui passe minuit (22:00–06:00) fonctionne aussi ;
`00:00`–`23:59` = toute la journée. Le test manuel `--once --dry-run` ignore la plage.

### 6.2 Un relevé, étape par étape

```mermaid
sequenceDiagram
    autonumber
    participant R as run_once
    participant M as sources/migrol.py
    participant Y as sources/roy.py
    participant A as sources/agrola.py
    participant DB as PostgreSQL

    R->>R: fixe l'heure T de la mesure (UTC)
    loop chaque NPA × chaque quantité
        R->>M: nouveau contexte Chromium
        M->>M: ouvre commander-mazout/?m=quantité&zip=NPA
        M->>M: attend un vrai prix, puis la fin du calcul
        M-->>R: Eco et Premium : CHF/100 L, total, livraison
    end
    R->>Y: une seule requête HTTP pour tout le relevé
    Y->>Y: lit prix de base, suppléments, rayon
    loop chaque NPA à 50 km ou moins de Villeret
        Y-->>R: prix = base + supplément selon la quantité
    end
    loop chaque NPA × chaque quantité
        R->>A: nouveau contexte Chromium
        A->>A: remplit NPA, localité si demandée, quantité
        A->>A: clic « Calculer le prix », lit chaque offre
        A-->>R: AGROLA 130 : CHF/100 L
    end
    R->>DB: INSERT de toutes les offres, scraped_at = T
```

Une source en panne n'empêche pas les autres d'enregistrer leurs prix. Chaque relevé enregistre
aussi l'état de chaque source dans la table `source_runs` (ok / error / disabled), affiché en pied
de page du tableau de bord.

**Rattrapage au démarrage** : hors plage horaire (nuit, week-end), `RUN_ON_START` lance quand même un relevé si une
source activée n'a jamais réussi ou si un NPA n'a encore aucun prix (ajout récent dans `.env`).

### 6.3 Extraction

**Migrol** : chaque produit est un bloc `.shop__material`.

```
┌─ .shop__material ───────────────────────────────────────────────────────────────┐
│  MIGROL ECO Plus®        ← .shop__material-name            → product (Eco)      │
│  CHF 133.99 par 100 L    ← .shop__material-price-per-unit  → price_chf_100l     │
│  Total CHF 4'019.70      ← .shop__material-price-total     → total_chf          │
│  « …jusqu'au 23.12.2026 » (texte de la page)               → delivery_by        │
└─────────────────────────────────────────────────────────────────────────────────┘
```

**Roy Mazout** : le prix publié vaut pour 2'500 à 5'000 L. Le scraper applique la grille de
suppléments affichée sur la même page :

| Quantité commandée    | < 500 L | < 700 L | < 1'500 L | < 2'000 L | < 2'500 L | 2'500–5'000 L | > 5'000 L                  |
|-----------------------|---------|---------|-----------|-----------|-----------|---------------|----------------------------|
| Supplément CHF/100 L  | +30     | +17     | +9        | +5        | +2        | 0             | prix sur demande (ignoré)  |

**Agrola** : le calculateur (intégré à agrola.ch/fr/particuliers/commander-mazout) n'a pas de
classes CSS stables. Chaque offre est le bloc autour d'une `<img alt="Product image">`, lu comme
du texte : `AGROLA 130 … CHF 132.90 par 100 litres avec 3000 litres`. Minimum 500 L ; un NPA non
desservi affiche « contactez-nous par téléphone » au lieu d'offres (zéro offre, pas une erreur).

### 6.4 Choix techniques à connaître

| Choix                                               | Pourquoi                                                                                                    |
|-----------------------------------------------------|-------------------------------------------------------------------------------------------------------------|
| Chromium headless pour Migrol                       | le prix est calculé **dans le navigateur** ; le HTML brut n'en contient aucun                               |
| Attendre **un chiffre** avant de lire               | pendant le calcul, Migrol affiche brièvement « produit pas disponible » pour chaque produit                 |
| Agrola : taper le NPA, attendre, puis la quantité   | le formulaire se redessine après la recherche du NPA et effacerait une quantité saisie trop tôt             |
| Requête HTTP simple pour Roy                        | page statique ; les commentaires HTML (anciens prix) sont ignorés                                           |
| Distance calculée avec les coordonnées GeoNames     | Roy ne livre que dans un rayon de 50 km (valeur lue sur sa page)                                            |
| Aucun clic sur les bandeaux cookies                 | les prix se lisent sans consentement ; on n'accepte rien au nom de l'utilisateur                            |
| Une seule heure `T` par relevé                      | toutes les offres d'un relevé partagent le même `scraped_at`                                                |
| Pause de 2 s entre les pages, 2 tentatives par page | ménager les sites ; une page en échec n'interrompt pas le relevé                                            |

---

## 7. La base de données

Une table `offers`, **créée par le scraper au démarrage** (`CREATE TABLE IF NOT EXISTS` dans
`scraper.py`). **Une ligne = une offre d'un vendeur, pour un NPA, une quantité et un instant.**
La table `source_runs` garde l'état de chaque source à chaque relevé (pied de page). Les deux
tables des alertes e-mail sont décrites au § 8.6.

```mermaid
erDiagram
    offers {
        bigserial id PK
        timestamptz scraped_at "heure de la mesure, en UTC"
        text source "migrol, roy ou agrola"
        text vendor "nom du vendeur"
        text product "Eco ou Premium"
        integer quantity_l "litres commandés"
        text postal_code "NPA, ex. 2000"
        text locality "ex. Neuchâtel"
        numeric price_chf_100l "CHF par 100 L, TVA et livraison comprises"
        text product_name "nom du vendeur, ex. AGROLA 130"
        numeric total_chf "CHF pour quantity_l"
        date delivery_by "livraison au plus tard, si connue"
    }
```

Exemples (`docker compose exec db psql -U mazout mazout`) :

```sql
-- Dernier relevé, du moins cher au plus cher
SELECT postal_code, locality, product, quantity_l, vendor, price_chf_100l
FROM offers
WHERE scraped_at = (SELECT max(scraped_at) FROM offers)
ORDER BY postal_code, product, quantity_l, price_chf_100l;

-- Prix minimum par jour (Neuchâtel, Eco, 3000 L)
SELECT date_trunc('day', scraped_at AT TIME ZONE 'Europe/Zurich') AS jour,
       min(price_chf_100l) AS prix_min
FROM offers
WHERE postal_code = '2000' AND product = 'Eco' AND quantity_l = 3000
GROUP BY jour ORDER BY jour;
```

---

## 8. Le tableau de bord

### 8.1 Traitement d'une requête

```mermaid
flowchart TD
    R["GET / avec location, product, quantity, range"] --> N{"paramètre near ?"}
    N -- oui --> P["position ou NPA<br/>→ localité relevée la plus proche"]
    P --> X["redirection vers /?location=…&near_km=…"]
    N -- non --> E{"table absente ou vide ?"}
    E -- oui --> V["page « Pas encore de données »"]
    E -- non --> F["résolution des filtres<br/>valeur par défaut si absente"]
    F --> Q["requêtes SQL :<br/>dernier relevé, historique,<br/>ordre des vendeurs, fraîcheur"]
    Q --> T["rendu Jinja + données du graphique en JSON"]
    T --> J["dashboard.js : graphique,<br/>tri des colonnes, bouton Près de chez moi"]
```

Valeurs par défaut : la localité relevée le plus récemment, **tous les produits** (tous les vendeurs et
les deux qualités ; Premium en pointillés dans le graphique),
3000 L et 7 jours.

| Zone de la page          | Contenu                                                                                      |
|--------------------------|----------------------------------------------------------------------------------------------|
| Titre                    | sélecteur de localité + bouton **Près de chez moi**                                                   |
| Filtres                  | produit, quantité, période (24 h, 7 j, 30 j, 90 j, tout), appliqués dès qu'on les change     |
| Tuiles                   | offre la moins chère, nombre d'offres, heure du dernier relevé                               |
| *Latest prices*          | dernier relevé ; **cliquer sur un en-tête trie la colonne** (▲/▼)                            |
| *Price per 100 litres…*  | une courbe par vendeur ; le survol affiche tous les prix de l'heure survolée ; la courbe s'interrompt si des relevés prévus manquent ; les nuits et week-ends sans relevé sont retirés de l'axe du temps, les relevés y sont régulièrement espacés (`COLLAPSE_DATA_GAPS`) |
| *All measurements*       | toutes les lignes de la période (300 maximum dans le tableau), triables                      |
| Pied de page             | ligne **Sources** (état de chaque vendeur au dernier relevé : ✓ offres, ✗ échec + message, – désactivé), horaire des relevés, heure des dernières données ; ⚠ si les **deux derniers relevés prévus** manquent (la nuit et le week-end hors plage ne comptent pas) |

### 8.2 Bouton « Près de chez moi »

```mermaid
flowchart TD
    B["Clic sur Près de chez moi"] --> S{"HTTPS ou localhost,<br/>et géolocalisation disponible ?"}
    S -- non --> F["champ « Votre NPA »"]
    S -- oui --> G{"autorisation accordée ?"}
    G -- non --> F
    G -- oui --> C["coordonnées arrondies à 0,01°<br/>environ 1 km"]
    C --> SV["GET /?near=46.99,6.93"]
    F --> SV2["GET /?near=2000"]
    SV --> D["serveur : distance vers chaque localité relevée<br/>coordonnées GeoNames embarquées"]
    SV2 --> D
    D --> OUT["redirection vers la plus proche<br/>« environ N km »"]
```

Aucune position ne quitte votre serveur. Le bouton ne propose que des **NPA déjà relevés** : pour
couvrir votre commune, ajoutez son NPA à `LOCATIONS`.

### 8.3 Langues et guide d'utilisation

- **FR / EN** en haut de chaque page. Ordre de priorité : le paramètre `?lang=` (mémorisé dans un
  cookie `lang`), puis ce cookie, puis la langue du navigateur ; français par défaut.
- Tous les textes, y compris ceux du graphique et des messages de géolocalisation, sont dans
  `dashboard/i18n.py` : chaque clé contient les deux langues. Une traduction manquante empêche
  l'application de démarrer (contrôle au chargement).
- **Guide d'utilisation** pour le grand public : page `/guide` (lien en haut à gauche), bilingue,
  imprimable. Textes dans `templates/guide_fr.html` et `guide_en.html` ; illustrations (captures
  d'exemple annotées) dans `static/guide/`.

### 8.4 Pied de page : version, commit, GitHub

Le pied de page affiche la version (`VERSION`), le dernier commit (lien vers GitHub, message, date)
et un lien vers le profil GitHub. Ces informations sont relevées **à la construction de l'image** :
une première étape du `dashboard/Dockerfile` lit `VERSION` et le dépôt git, puis écrit
`build-info.txt`. Sans dossier `.git` (fichiers copiés à la main), seule la version s'affiche.
`REPO_URL` et `GITHUB_URL` (variables d'environnement) peuvent remplacer les liens déduits de
`git remote`. Un éventuel jeton présent dans l'URL du dépôt n'est jamais affiché.

Les feuilles de style, scripts et images sont liés avec une empreinte de leur contenu
(`style.css?v=2f9266ec`) : après une mise à jour, navigateurs et Cloudflare chargent
immédiatement la nouvelle version, sans vider de cache.

### 8.5 Règles du graphique

- **Une couleur par vendeur**, selon l'ordre de première apparition dans la localité : un filtre
  ne repeint jamais un vendeur.
- Une **interruption de la courbe** indique que le vendeur n'avait pas d'offre pendant cette période.
- Graduations sur des heures et des jours ronds, heure de Zurich.
- Chart.js vient de jsDelivr (version figée, contrôle d'intégrité SRI). Sans CDN, les tableaux
  restent utilisables.

### 8.6 Alertes par e-mail

> **État** : la partie site et base de données est en place ; **l'envoi des e-mails ne l'est pas
> encore** (serveur SMTP et contenu des messages à venir). En attendant, le lien de confirmation
> est seulement écrit dans le journal : `docker compose logs dashboard | grep confirmation`.
> N'ouvrez pas la page au public avant que l'envoi fonctionne.

Page **Alertes** (`/alerts`, lien dans la barre du haut et bouton **Créer une alerte** sous les
filtres, qui reprend la localité, le produit et la quantité affichés). Le visiteur saisit son
adresse, choisit **quoi surveiller** (localité, produit ou « tous les produits » = l'offre la moins
chère, quantité) et coche **une ou plusieurs conditions** :

| Condition                        | Réglage                                   | Colonnes                  |
|----------------------------------|-------------------------------------------|---------------------------|
| le prix passe sous un seuil      | CHF / 100 L, de 1 à 1000                  | `threshold_chf`           |
| baisse d'au moins X %            | 0,1 à 50 %, par rapport à il y a 24 h, 7 ou 30 jours | `drop_pct`, `drop_days` |
| nouveau plus bas                 | sur 15, 30, 60 ou 90 jours                | `low_days`                |

**Pas de compte ni de mot de passe** : chaque adresse a un jeton secret, et les liens des e-mails
(`/alerts/manage/<jeton>`, `/alerts/unsubscribe/<jeton>`) sont le seul accès.

```mermaid
flowchart TD
    F["formulaire /alerts"] --> P["alerte en attente<br/>confirmed_at vide"]
    P -- "e-mail de confirmation<br/>(à venir)" --> C["/alerts/confirm/&lt;jeton&gt;<br/>bouton Confirmer"]
    P -- "pas confirmée en 7 jours" --> X["effacée, ainsi que l'adresse<br/>si elle n'a plus rien"]
    C --> M["/alerts/manage/&lt;jeton&gt;<br/>liste, ajout, modification, suppression"]
    M --> U["/alerts/unsubscribe/&lt;jeton&gt;<br/>efface l'adresse et toutes ses alertes"]
```

| Règle                                     | Pourquoi                                                                           |
|-------------------------------------------|------------------------------------------------------------------------------------|
| **Double opt-in** : rien n'est envoyé (sauf l'e-mail de confirmation) avant le clic | personne ne peut inscrire l'adresse de quelqu'un d'autre |
| Confirmer et se désabonner demandent **un clic sur un bouton**, pas seulement l'ouverture du lien | les antivirus des messageries ouvrent tous les liens d'un e-mail |
| Même réponse « Vérifiez votre boîte » que l'adresse soit nouvelle, connue ou au-delà des limites | le formulaire ne révèle pas qui est inscrit |
| 20 alertes par adresse, dont 3 en attente au plus | limite les e-mails de confirmation qu'un tiers peut provoquer |
| Champ piège invisible (`website`)         | les robots qui remplissent tout sont ignorés                                       |
| `Referrer-Policy: no-referrer`, `Cache-Control: no-store`, `X-Robots-Tag: noindex` | le jeton ne fuit ni vers d'autres sites, ni dans un cache, ni dans un moteur de recherche |
| `POST /alerts/unsubscribe/<jeton>` sans page intermédiaire | désabonnement en un clic depuis la messagerie (en-tête `List-Unsubscribe`, RFC 8058) |
| Désabonnement = **suppression** de l'adresse | rien n'est gardé sans raison (nLPD)                                              |

Les tables sont créées par le tableau de bord à la première visite d'une page d'alertes
(`shared/alertdb.py`, `CREATE TABLE IF NOT EXISTS`) :

```mermaid
erDiagram
    alert_subscribers ||--o{ price_alerts : "a"
    alert_subscribers {
        bigserial id PK
        text email "unique, en minuscules"
        text lang "langue des e-mails : fr, en"
        text token "secret des liens gérer / se désabonner"
        timestamptz created_at
        timestamptz confirmed_at "première confirmation"
    }
    price_alerts {
        bigserial id PK
        bigint subscriber_id FK "supprimée avec l'adresse"
        text postal_code
        text locality
        text product "Eco, Premium ; vide = tous"
        integer quantity_l
        numeric threshold_chf "seuil, CHF / 100 L"
        numeric drop_pct "baisse en %"
        smallint drop_days "1, 7 ou 30"
        smallint low_days "15, 30, 60 ou 90"
        text confirm_token "secret du lien de confirmation"
        timestamptz confirmed_at "vide = en attente"
    }
```

```sql
-- Alertes actives, par localité et quantité
SELECT postal_code, locality, quantity_l, count(*) FROM price_alerts
WHERE confirmed_at IS NOT NULL GROUP BY 1, 2, 3 ORDER BY 1, 3;
```

---

## 9. Configuration

Tout se règle dans `.env` (chaque variable a une valeur par défaut). Appliquer avec
`docker compose up -d`.

| Variable                      | Défaut                | Effet                                                           |
|-------------------------------|-----------------------|-----------------------------------------------------------------|
| `LOCATIONS`                   | `1003,1201,1700,2000` | NPA suivis ; `2300 La Chaux-de-Fonds` pour choisir une localité |
| `QUANTITIES`                  | `1500,3000,5000`      | volumes relevés, en litres                                      |
| `SOURCES`                     | `migrol,roy,agrola`   | sources actives                                                 |
| `ROY_MAX_DISTANCE_KM`         | *(vide = 50)*         | distance max. pour Roy (sa page annonce 50 km, « sur demande si supérieur ») ; `0` = sans limite |
| `SCRAPE_INTERVAL_MINUTES`     | `60`                  | fréquence des relevés                                           |
| `START_TIME` / `END_TIME`     | `07:00` / `18:00`     | plage horaire des relevés (heure suisse, bornes comprises)      |
| `ONLY_INCLUDE_WORKDAYS`       | `true`                | `true` = pas de relevé le samedi ni le dimanche                 |
| `COLLAPSE_DATA_GAPS`          | `true`                | `true` = les nuits et week-ends sans relevé sont retirés de l'axe du temps du graphique (chacun réduit à un intervalle, relevés régulièrement espacés) ; `false` = axe du temps réel, les courbes s'y interrompent |
| `DASHBOARD_BIND`              | `127.0.0.1`           | adresse d'écoute sur l'hôte (`0.0.0.0` = tout le réseau)        |
| `DASHBOARD_PORT`              | `8080`                | port du tableau de bord sur l'hôte                              |
| `POSTGRES_DB/USER/PASSWORD`   | `mazout`              | identifiants de la base                                         |
| `COMPOSE_PROJECT_NAME`        | `mazout`              | préfixe des conteneurs, du réseau et du volume                  |
| `RUN_ON_START`                | `true`                | relevé immédiat au démarrage, seulement dans la plage horaire   |
| `PAGE_TIMEOUT_SECONDS`        | `45`                  | attente maximale d'une page                                     |
| `PAUSE_BETWEEN_PAGES_SECONDS` | `2`                   | pause entre deux pages                                          |

**Durée d'un relevé** ≈ NPA × quantités × 12 s (Migrol + Agrola) + 1 requête (Roy). Exemple :
4 NPA × 3 quantités ≈ 2 min 30.

> **Mise à jour depuis une version précédente** : si votre `.env` contient encore `SOURCES=migrol,roy`,
> ajoutez-y `agrola` ; sinon Agrola reste désactivé (le `.env` l'emporte sur les valeurs par défaut).

### Vos données sont-elles conservées ?

Les prix sont dans le volume Docker `mazout_pgdata`, **pas dans les conteneurs**. Modifier `.env`
ne recrée que les conteneurs ; le scraper ne fait que `CREATE TABLE IF NOT EXISTS` et des
renommages, jamais de suppression.

| Action                                                         | Données                                     |
|----------------------------------------------------------------|---------------------------------------------|
| Modifier `.env` puis `docker compose up -d`                     | **conservées**                              |
| `docker compose up -d --build` (mise à jour du code)            | **conservées**                              |
| `docker compose down` puis `up -d`, `restart`, redémarrage du serveur | **conservées**                        |
| Retirer un NPA de `LOCATIONS`                                   | **conservées** (il reste visible avec ses anciens prix) |
| `docker compose down -v` ou `docker volume rm mazout_pgdata`    | **supprimées** (les deux seules commandes qui effacent) |

Trois changements de `.env` donnent l'impression d'une base vide, sans rien effacer :
`POSTGRES_PASSWORD` (la base garde le mot de passe de sa création : connexion refusée),
`POSTGRES_DB` / `POSTGRES_USER` (lus seulement à la création du volume), et
`COMPOSE_PROJECT_NAME` (autre nom de volume, donc un nouveau volume vide ; l'ancien reste intact).
Sauvegarde : voir `pg_dump` au § 10.

---

## 10. Commandes utiles

```bash
docker compose ps                                  # état et santé des services
curl -I http://127.0.0.1:8080/healthz              # le tableau de bord répond-il ? (adapter le port)
docker compose logs -f scraper                     # suivre les relevés
docker compose run --rm scraper python scraper.py --once --dry-run   # test : affiche les offres sans rien enregistrer
docker compose exec db psql -U mazout mazout       # console SQL
docker compose exec -T db pg_dump -U mazout mazout > sauvegarde.sql  # sauvegarde
docker compose exec -T db psql -U mazout mazout < sauvegarde.sql     # restauration
docker compose up -d --build                       # après une modification du code
docker compose down                                # arrêt (données conservées)
docker compose down -v                             # arrêt ET suppression des données
docker network inspect mazout_net                  # voir le réseau privé du projet
docker compose exec scraper grep -c source_runs scraper.py   # > 0 : le scraper tourne bien avec le code récent
```

Remettre le serveur **exactement** sur la version de GitHub (après un rebase ou des modifications
faites sur le serveur ; `.env` n'est pas touché car ignoré par git) :

```bash
git branch sauvegarde-serveur      # garde une trace de l'état actuel, au cas où
git fetch origin
git reset --hard origin/main
docker compose up -d --build
```

Journal normal d'un relevé :

```
INFO Schedule: every 60 min, between 07:00 and 18:00 (Europe/Zurich)
INFO migrol | 2000 Neuchâtel | 3000 L: 2 offers
INFO roy | 1003 Lausanne: 77 km from Villeret, outside the 50 km delivery radius
INFO agrola | 2000 Neuchâtel: delivered by AGROLA Puidoux
INFO agrola | 2000 Neuchâtel | 3000 L: 1 offers
INFO Run finished: 22 offers in 65s
INFO Next run at Sat 05 Dec 07:00 (in 9h30)
```

---

## 11. À savoir absolument

- **Couverture limitée** : seuls Migrol et Agrola (partout) et Roy (autour de Villeret) publient
  leurs prix. À Lausanne ou Genève, le tableau de bord montre donc Migrol et Agrola.
- **Dépendance aux sites** : si un vendeur change sa page, l'extraction casse. Signal d'alerte :
  `0 offers` ou des *timeouts* dans les journaux, ⚠ en pied de page. À revoir dans
  `sources/migrol.py` (`.shop__material…`), `sources/agrola.py` (`#postalCodeNpaId`, bloc de
  l'image produit) ou `sources/roy.py` (expressions).
- **Pas de relevé la nuit** (hors `START_TIME`–`END_TIME`) **ni le week-end** (`ONLY_INCLUDE_WORKDAYS`) :
  c'est voulu, les prix ne changent pas. Les jours fériés ne sont pas sautés.
- **Prix** : en **CHF par 100 L**, TVA, livraison et taxes CO₂ comprises, tels qu'affichés par
  les vendeurs. Les prix de Roy hors 2'500–5'000 L sont **calculés** (prix publié + grille).
- **Heures** : stockées en UTC, affichées à l'heure de Zurich.
- **Pas d'authentification** sur le tableau de bord. Gardez `DASHBOARD_BIND=127.0.0.1` et passez
  par un reverse proxy avec mot de passe (et HTTPS) pour l'ouvrir au-delà du serveur.
- **Près de chez moi** n'utilise la géolocalisation qu'en HTTPS ou sur `localhost` ; sinon il demande le NPA.
- **Ancienne version belge** : si un volume existe déjà, son ancienne table `prices` est ignorée.
  `docker compose down -v` repart d'une base propre.
- **Usage des sites** : relevé horaire, une page à la fois. Consultez les conditions d'utilisation
  des vendeurs avant d'augmenter la fréquence ou le nombre de NPA.

---

## 12. Dépannage

| Symptôme                                            | Cause probable                                         | Solution                                                         |
|-----------------------------------------------------|--------------------------------------------------------|------------------------------------------------------------------|
| Page « Pas encore de données »                                | premier relevé en cours ou en échec                    | `docker compose logs scraper`                                    |
| Page sans mise en forme, images trop grandes après une mise à jour | ancienne feuille de style en cache (versions < 1.0.0) | Ctrl+F5, ou purger le cache Cloudflare ; depuis 1.0.0 les fichiers sont versionnés |
| Pied de page sans commit ni lien GitHub             | image construite sans dossier `.git`                   | construire depuis un clone git, ou définir `REPO_URL` / `GITHUB_URL` |
| dashboard `(unhealthy)` + scraper qui redémarre (« Up » plus court que « Created ») | la base refuse la connexion : le plus souvent, `POSTGRES_PASSWORD` a changé **après** la création du volume | `curl http://127.0.0.1:$DASHBOARD_PORT/healthz` donne la raison ; remettre l'ancien mot de passe, ou `docker compose down -v` puis `up -d` (efface les données) |
| mot de passe contenant `$` mal lu                   | Compose interprète `$` dans `.env`                     | l'écrire entre apostrophes : `POSTGRES_PASSWORD='mon$mot'`       |
| `curl http://mazout-dashboard-1:…` → *Could not resolve host* | les noms de conteneurs ne sont résolus **qu'à l'intérieur** de `mazout_net` ; et le port interne est 8000 | depuis l'hôte : `curl -I http://127.0.0.1:$DASHBOARD_PORT/healthz` |
| Tableau de bord injoignable depuis un autre PC      | écoute sur `127.0.0.1` (défaut)                        | `DASHBOARD_BIND=0.0.0.0`, ou reverse proxy / tunnel SSH          |
| *Your kernel does not support memory limit capabilities…* | noyau sans cgroup mémoire (fréquent sur Raspberry Pi) | sans gravité : les limites mémoire sont ignorées. Pour les activer : ajouter `cgroup_enable=memory cgroup_memory=1` à `/boot/firmware/cmdline.txt`, puis redémarrer |
| *NanoCPUs can not be set… CPU CFS scheduler* au démarrage | un plafond `cpus:` a été ajouté, et le noyau (NAS Synology, certains Raspberry Pi) ne le supporte pas | le retirer ; utiliser `cpu_shares` (priorité) comme dans le fichier fourni |
| `docker ps` affiche `5432/tcp` pour la base         | port **interne** du conteneur, pas publié sur l'hôte   | normal : un port publié s'afficherait `0.0.0.0:5432->5432/tcp`   |
| `port is already allocated`                         | le port 8080 est pris par un autre service             | changer `DASHBOARD_PORT`                                         |
| `migrol … attempt 2 failed` partout                 | site modifié ou inaccessible                           | `--dry-run`, puis adapter `sources/migrol.py`                    |
| `roy failed: no price found on the page`            | page de Roy modifiée                                   | adapter les expressions de `sources/roy.py`                      |
| Roy absent pour un NPA                              | NPA à plus de 50 km de Villeret, ou quantité > 5000 L  | si Roy vous livre quand même : `ROY_MAX_DISTANCE_KM=100` (ou `0`) dans `.env` |
| ⚠ « Le robot n'a encore signalé l'état d'aucun vendeur » | le conteneur `scraper` tourne avec une ancienne version (pas de ligne « Sources ») | remettre le serveur sur la version GitHub (§ 10), puis `docker compose up -d --build` |
| Agrola absent pour une quantité ou un NPA           | moins de 500 L, ou NPA non desservi en ligne           | normal (`agrola … no price offered` dans les journaux)           |
| Agrola absent partout                               | `agrola` manque dans `SOURCES` de votre `.env`          | la ligne « Sources » du pied de page affiche « désactivé » : l'ajouter, puis `docker compose up -d` |
| Un vendeur affiché « ✗ échec » (et ⚠ en haut de page) | toutes ses pages ont échoué au dernier relevé        | le message d'erreur est affiché ; détails : `docker compose logs scraper` |
| Aucun nouveau prix le soir, la nuit ou le week-end   | hors de la plage `START_TIME`–`END_TIME`, ou samedi/dimanche avec `ONLY_INCLUDE_WORKDAYS=true` | normal ; le journal indique `Next run at … 07:00`                |
| `Postcode XXXX is not in data/ch_postal_codes.csv`  | NPA inconnu de GeoNames                                | vérifier le NPA ; Migrol fonctionne quand même                   |
| Graphique absent, tableaux présents                 | CDN jsDelivr bloqué                                    | autoriser `cdn.jsdelivr.net` ou héberger Chart.js dans `static/` |
| Chromium plante, le conteneur redémarre             | limite mémoire atteinte                                | augmenter `memory` du scraper dans `docker-compose.yml`          |

---

## 13. Faire évoluer le projet

**Suivre une nouvelle commune** : ajouter son NPA à `LOCATIONS`, puis `docker compose up -d`.

**Ajouter une source** (un autre vendeur qui publie ses prix) :

```mermaid
flowchart LR
    A["1. créer sources/vendeur.py<br/>NAME, NEEDS_BROWSER, fetch"] --> B["2. fetch renvoie des Offer<br/>voir common.py"]
    B --> C["3. l'ajouter au REGISTRY<br/>de sources/__init__.py"]
    C --> D["4. tester :<br/>--once --dry-run"]
    D --> E["5. SOURCES=…,vendeur<br/>docker compose up -d --build"]
```

`fetch(locations, quantities, browser)` reçoit la liste des NPA (avec coordonnées) et des
quantités, et renvoie une liste d'`Offer`. La base et le tableau de bord n'ont pas à changer.

**Publier une nouvelle version** : incrémenter `VERSION` (ex. `1.1.0`), committer, puis
`docker compose up -d --build` sur le serveur. Le pied de page affiche alors la nouvelle version
et le nouveau commit.

**Modifier un texte de l'interface** : `dashboard/i18n.py` (français et anglais côte à côte), puis
`docker compose up -d --build`. Pour le guide : `templates/guide_fr.html` et `guide_en.html`.

**Mettre Playwright à jour** : changer la version **à la fois** dans `scraper/requirements.txt`
et dans le tag d'image de `scraper/Dockerfile`.

---

*Coordonnées des NPA : [GeoNames](https://www.geonames.org/), licence
[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).*
