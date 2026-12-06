# DAT : front web et carnet de parcours personnel

| | |
|---|---|
| Statut | Cadrage validé, rien n'est développé |
| Date | 06/12/2026 |
| Nom | `dora-carte` |
| Modèle | Logiciel libre à auto-héberger, **un seul utilisateur par instance**, tout derrière une authentification |
| Clients | Le front web, et Bob par l'API |

## 1. Contexte et objectif

Dora génère des boucles à pied et les expose par une API HTTP, sans interface web. L'idée est d'ajouter un **projet
parallèle** qui apporte :

1. un **front** : une carte pour demander des boucles à Dora et récupérer le GPX ;
2. un **carnet de parcours** : garder les parcours qu'on aime, les siens ou ceux générés, avec une note ;
3. une **API** sur ce carnet, pour que Bob puisse y lire et y écrire.

dora-carte est un outil personnel. Chaque instance appartient à une personne, qui est la seule à s'y connecter. Quelqu'un
d'autre qui veut la même chose installe la sienne.

### Dans le périmètre

- Course à pied, randonnée, marche (comme Dora).
- Générer, enregistrer, importer un GPX, chercher sur la carte, noter, télécharger en GPX.
- Une authentification unique : un mot de passe, pas de comptes.
- Une API HTTP versionnée et documentée, ouverte à Bob par un jeton.

### Hors périmètre

- Plusieurs utilisateurs, rôles, inscription, partage entre personnes, pages ou liens publics.
- Modération, signalement, anonymisation des traces : sans objet avec un seul utilisateur.
- Vélo, suivi d'activité en direct, chronos.
- Application mobile native (le site doit en revanche marcher sur téléphone).
- SSO et double authentification.

## 2. Exigences

| Domaine | Exigence |
|---|---|
| Accès | Aucune page ni aucun appel d'API ne répond sans session ou jeton valide, hors connexion et `/health`. |
| API | Le front et Bob utilisent la même API. Elle est versionnée (`/api/v1`) et ne casse pas sans changement de version. |
| Simplicité | Installation en une commande `docker compose`, réglages par `.env`, aucune dépendance externe obligatoire. |
| Charge visée | Une personne, quelques centaines de parcours. |
| Performance | Affichage de la carte et des parcours d'une zone en moins d'une seconde. |
| Coût | Aucun service payant obligatoire. |
| Langues | Français et anglais. |

## 3. Architecture

### 3.1 Deux projets, une frontière nette

Dora reste **sans état** : pas de base, pas de notion d'utilisateur. dora-carte est un dépôt séparé qui consomme l'API de
Dora par `DoraClient`. Dora ignore l'existence de dora-carte.

```mermaid
flowchart LR
    U[Navigateur] -->|HTTPS, cookie de session| P[Reverse proxy]
    P --> A[carte : front statique + API]
    BOB[bob] -->|réseau interne, jeton| A
    BOB -->|DoraClient, inchangé| D
    A --> DB[(SQLite)]
    A -->|DoraClient, réseau interne| D[dora]
    D --> B[brouter]
    U -->|tuiles| T[Serveur de tuiles]
```

**Dora n'est jamais exposé sur Internet** : il n'a ni authentification ni limitation de débit. Seul dora-carte est
publié.

**Bob garde son lien direct avec Dora** pour générer des boucles : rien ne change de ce côté. Il s'adresse à
dora-carte pour tout ce qui touche au carnet. Si les deux tournent dans la même stack, Bob joint dora-carte par le
réseau interne, sans passer par le reverse proxy.

### 3.2 Authentification

Deux moyens de s'authentifier, pour deux clients : **un mot de passe** pour le propriétaire dans son navigateur, et
des **jetons d'API** pour les programmes comme Bob. Pas d'identifiant, pas de table d'utilisateurs.

**Mot de passe**

- Défini en ligne de commande : `docker compose exec carte dora-carte set-password`. La même commande sert à le changer
  ou à le retrouver en cas d'oubli : qui a la main sur le serveur a la main sur l'instance.
- Stocké haché en Argon2id (`argon2-cffi`) dans la base. Jamais dans `.env`, jamais journalisé.
- 12 caractères minimum, sans règle de composition.
- **Tant qu'aucun mot de passe n'est défini, dora-carte ne sert rien** (réponse 503 avec la commande à lancer). Pas de page
  « premier lancement » où le premier visiteur choisirait le mot de passe.

**Session**

- Jeton aléatoire de 256 bits, stocké **haché** en base ; cookie `HttpOnly`, `Secure`, `SameSite=Lax`.
- Durée de 30 jours, prolongée à l'usage. Plusieurs appareils peuvent être connectés en même temps.
- « Se déconnecter » ferme la session courante ; changer le mot de passe les ferme toutes.
- `SameSite=Lax` plus vérification de l'en-tête `Origin` sur les écritures, contre le CSRF.

**Protection de la connexion**

- Délai croissant après 5 échecs (jusqu'à 15 minutes), global puisqu'il n'y a qu'un compte, plus une limitation par
  adresse IP. Un attaquant peut donc ralentir la connexion du propriétaire, pas la forcer.

**Jetons d'API**

- Créés en ligne de commande, un par client : `dora-carte token add bob` affiche le jeton **une seule fois**
  (préfixe reconnaissable `dc_`, 256 bits aléatoires). Il va dans le `.env` de Bob.
- Stockés hachés (SHA-256, suffisant pour un secret aléatoire de cette taille), avec leur nom et la date de dernier
  usage. `dora-carte token list` et `dora-carte token revoke bob` pour les suivre et les couper.
- Envoyés dans l'en-tête `Authorization: Bearer dc_…`. Jamais dans l'adresse.
- Un jeton donne accès à toute l'API du carnet, comme la session. Il ne permet ni de changer le mot de passe ni de
  gérer les jetons : ces actions n'existent qu'en ligne de commande.
- Changer le mot de passe ne révoque pas les jetons, et inversement.
- La vérification de l'en-tête `Origin` ne s'applique pas aux requêtes à jeton (pas de cookie, donc pas de CSRF).

| Alternative écartée | Raison |
|---|---|
| Donner le mot de passe à Bob | Un seul secret partout : impossible de couper Bob sans se déconnecter soi-même |
| Jeton fixé dans le `.env` de dora-carte | Secret en clair côté serveur ; la ligne de commande n'en garde que l'empreinte |
| Pas d'authentification sur le réseau interne | Tout conteneur de la stack aurait accès aux traces |
| Mot de passe en clair dans `.env` | Lisible dans les sauvegardes et `docker inspect` |
| Authentification HTTP Basic | Mot de passe renvoyé à chaque requête, pas de déconnexion, gênant sur téléphone |
| Authentification déléguée au reverse proxy | Dépend de l'installation de chacun ; dora-carte doit être sûr tel quel |
| JWT sans état | Révocation compliquée, aucun gain ici |
| OIDC / SSO | Trop lourd pour une personne |

### 3.3 Choix techniques proposés

| Brique | Choix | Raison | Alternative écartée |
|---|---|---|---|
| API | Python, FastAPI, pydantic | Même socle que Dora, client déjà typé | Node : second écosystème à maintenir |
| Stockage | SQLite (WAL) | Un seul fichier, rien à administrer | PostgreSQL : un service de plus, sans besoin |
| Front | Svelte + Vite + TypeScript, build statique servi par l'API | Léger, un seul conteneur, même origine que l'API (cookie simple) | Framework avec rendu serveur : inutile ici |
| Carte | MapLibre GL JS | Libre, fluide sur mobile | Leaflet : plus simple, rendu vectoriel limité |
| Tuiles | Adresse réglable (`TILE_URL`), OpenFreeMap par défaut | Gratuit, et l'hébergeur peut pointer vers les siennes | `tile.openstreetmap.org` : réservé aux faibles volumes |

## 4. Parcours fonctionnels

### 4.1 Générer

Formulaire sur la carte : départ (clic ou nom de lieu), distance ou durée, activité, surface, dénivelé, lieux où
passer. Les boucles proposées s'affichent avec leurs statistiques ; chacune peut être téléchargée en GPX ou
enregistrée dans le carnet.

### 4.2 Enregistrer et importer

- Depuis une boucle générée : un clic, avec un titre proposé.
- Depuis un fichier GPX : la trace est gardée telle quelle (le carnet est privé), distance et dénivelé sont recalculés.
- Chaque parcours a un titre, une activité, des notes libres et une note de 1 à 5, tous modifiables.

### 4.3 Retrouver

Carte de tous les parcours enregistrés, plus une liste triable et filtrable par activité, distance, dénivelé et note.

### 4.4 Avec Bob

Ce que l'API doit permettre à Bob (les commandes exactes se décideront côté Bob) :

- **Enregistrer** dans le carnet une boucle qu'il vient d'envoyer (« garde celle-là »), avec une note.
- **Retrouver** un parcours : par nom, près d'un lieu, par distance, parmi les mieux notés, et renvoyer son GPX et son
  image.
- **Noter** ou annoter un parcours après la sortie.
- **Générer du nouveau** : récupérer les tracés du carnet pour les passer à Dora en `avoid_tracks`.

Un parcours enregistré par Bob apparaît dans le front comme les autres, avec l'origine « bob ».

## 5. Sécurité et données

- Tout est refusé par défaut : la vérification (session ou jeton) est un garde global, et les routes ouvertes
  (connexion, `/health`) forment une liste explicite, couverte par un test qui parcourt toutes les routes.
- Les GPX et les images de carte sont protégés de la même façon : pas d'adresse devinable en accès libre.
- Les jetons ne sont jamais journalisés ; les journaux portent le nom du jeton.
- GPX importé : taille maximale 5 Mo, 50 000 points, analyse avec `defusedxml`.
- Textes jamais interprétés en HTML.
- La génération par Dora passe par une file bornée, pour qu'un double clic ne sature pas BRouter.
- Aucun cookie de suivi, aucun outil d'audience tiers, aucune télémétrie vers le projet.
- Les traces contiennent le domicile du propriétaire : la base et ses sauvegardes sont à traiter comme des données
  sensibles. C'est la raison d'être du « tout privé ».

## 6. Modèle de données

```mermaid
erDiagram
    ROUTE {
        text id PK
        text title
        text notes
        text activity
        int stars "1 à 5, facultatif"
        text source "dora, gpx"
        text created_by "web, ou nom du jeton (bob)"
        blob geometry "polyline encodée, avec altitude"
        real distance_km
        int climb_m
        bool is_loop
        datetime created_at
        datetime updated_at
    }
    SESSION {
        text token_hash PK
        datetime expires
    }
    API_TOKEN {
        text name PK "bob"
        text token_hash
        datetime created_at
        datetime last_used_at
    }
    SETTING {
        text key PK "password_hash, …"
        text value
    }
```

## 7. API de dora-carte

Une seule API, sous `/api/v1`, pour le front et pour Bob. Chaque route accepte indifféremment le cookie de session ou
un jeton `Bearer`, sauf mention contraire.

| Méthode | Chemin | Rôle |
|---|---|---|
| `POST` | `/api/v1/login` | Ouverte. Ouvre une session (navigateur) |
| `POST` | `/api/v1/logout` | Ferme la session |
| `POST` | `/api/v1/loops` | Intermédiaire vers Dora, pour le front |
| `GET` | `/api/v1/routes` | Recherche dans le carnet |
| `POST` | `/api/v1/routes` | Enregistrer un parcours |
| `GET`, `PATCH`, `DELETE` | `/api/v1/routes/{id}` | Détail, modification (titre, notes, étoiles), suppression |
| `GET` | `/api/v1/routes/{id}.gpx` | GPX |
| `GET` | `/api/v1/routes/{id}.png` | Image de carte |
| `GET` | `/api/v1/tracks` | Tous les tracés en polylines encodées, prêts pour `avoid_tracks` |
| `GET` | `/health` | Ouverte. Healthcheck Docker |

**Recherche** (`GET /routes`) : `q` (texte dans le titre et les notes), `near=lat,lon` et `radius_km`, `activity`,
`min_km`, `max_km`, `min_stars`, `sort` (`stars`, `recent`, `distance`, `nearest`), pagination par curseur.

**Enregistrement** (`POST /routes`) : la géométrie est envoyée soit en GeoJSON `LineString` (le champ `geojson` d'une
boucle de Dora, repris tel quel), soit en GPX. Bob n'a donc rien à convertir. L'en-tête `Idempotency-Key` évite un
doublon si Bob renvoie la requête après une coupure.

**Erreurs** : même forme que Dora, `{"detail": "…"}`. `401` sans authentification valide, `404`, `422` avec le champ
en cause, `429` avec `Retry-After`, `502` si Dora est injoignable (uniquement sur `/loops`).

**Contrat**

- Schéma OpenAPI et documentation interactive sous `/api/v1/docs`, derrière l'authentification.
- Compatibilité : dans `v1`, on ajoute des champs et des routes, on n'en retire pas et on n'en change pas le sens. Une
  rupture passe par `/api/v2`.
- Un client Python typé, `CarteClient`, livré dans le paquet sur le modèle de `DoraClient` : Bob l'importe au lieu
  d'écrire les appels à la main.
- L'image de carte est dessinée avec la bibliothèque `dora_routes`, donc identique à celles de Dora.

Pour la génération depuis le front, dora-carte demande la réponse de Dora avec `?include=gpx`, car les identifiants de
Dora expirent au bout de 15 minutes : le navigateur garde ainsi de quoi enregistrer la boucle plus tard.

## 8. Licences

- Le fond de carte et les boucles générées dérivent d'OpenStreetMap : attribution affichée sur la carte et dans les
  GPX (ODbL).
- Code sous MIT, comme Dora.

## 9. Déploiement et exploitation

- Un `docker-compose.yml` qui démarre tout : `carte`, `dora`, `brouter`, `segments`, et un volume pour la base. Les
  images se construisent depuis les dépôts, comme pour Dora (pas d'image publiée).
- Un `.env.example` commenté ; seule la zone (`SEGMENTS_BBOX`) est à choisir.
- Première mise en route : `docker compose exec carte dora-carte set-password`, puis `dora-carte token add bob` si
  Bob est utilisé.
- Côté Bob : deux variables, l'adresse de dora-carte et le jeton. Sans elles, Bob fonctionne comme aujourd'hui.
- Seul `carte` est publié, derrière le reverse proxy, en HTTPS (le cookie `Secure` l'exige).
- Sauvegarde : `dora-carte backup` produit une copie cohérente de SQLite ; `dora-carte export` sort tous les parcours
  en GPX.
- CI et versions comme Dora : Conventional Commits, release-please, migrations de base appliquées au démarrage.

## 10. Lotissement

| Lot | Contenu | Valeur |
|---|---|---|
| 1 | Mot de passe, connexion, session ; front de génération : carte, formulaire, résultats, GPX | Dora utilisable sans ligne de commande, en privé |
| 2 | Carnet : enregistrer, importer un GPX, carte et liste, notes et étoiles | Garder et retrouver ses bons parcours |
| 3 | API pour Bob : jetons, recherche, `CarteClient`, documentation ; puis les commandes côté Bob | Le carnet accessible depuis Bob |
| 4 | « Jamais fait » : `/tracks` et son usage dans le front et dans Bob | Générer du nouveau à partir du carnet |
| 5 | Plus tard : photos, mode hors ligne sur téléphone | Confort |

L'authentification est dans le lot 1 : aucune version n'existe sans elle. L'API est `/api/v1` dès le lot 1, puisque
le front s'en sert ; le lot 3 l'ouvre aux jetons et en fige le contrat.

Le travail côté Bob (lot 3) se fait dans le dépôt de Bob, avec ses propres tickets.

## 11. Risques

| Risque | Réponse |
|---|---|
| Route laissée ouverte par oubli | Refus par défaut, liste explicite des routes ouvertes, test qui parcourt toutes les routes |
| Instance démarrée sans mot de passe | dora-carte ne sert rien tant qu'il n'est pas défini |
| Mot de passe attaqué | Argon2id, 12 caractères minimum, délai croissant après échecs |
| Vol de session | Cookie `HttpOnly` et `Secure`, jeton haché en base, fermeture de toutes les sessions au changement de mot de passe |
| Fuite du jeton de Bob | Jeton haché côté serveur, révocable seul, sans effet sur le mot de passe ; date de dernier usage visible |
| Évolution de l'API qui casse Bob | Contrat `v1` figé, `CarteClient` testé contre le serveur en CI |
| dora-carte indisponible | Bob continue de générer des boucles : son lien avec Dora ne dépend pas de dora-carte |
| Perte de la base | `dora-carte backup` et `dora-carte export` ; planification à la charge de l'hébergeur |
| Installation trop lourde pour un particulier | Une seule commande, valeurs par défaut utilisables, documentation testée sur machine vierge |

## 12. Décisions

Aucune décision ouverte à ce stade.

### Prises

- 06/12/2026 : le projet s'appelle `dora-carte`.
- 06/12/2026 : Bob doit pouvoir interagir avec dora-carte ; une API versionnée, ouverte par jeton, fait partie du
  projet.
- 06/12/2026 : le code vit dans un dépôt séparé, `dora-carte`.
- 06/12/2026 : Bob garde son lien direct avec Dora pour la génération ; il ne passe par dora-carte que pour le carnet.

- 06/12/2026 : logiciel libre à auto-héberger, pas d'instance publique centrale.
- 06/12/2026 : un seul utilisateur par instance, une authentification unique par mot de passe. L'aspect communautaire
  (dépôt par plusieurs personnes, notes des autres, modération, anonymat) est abandonné.
