# RMC+ — provider expérimental 0.6

Laboratoire autonome Python de consultation du catalogue public RMC+, développé les 26 et 27 novembre 2026 sous Debian 13. Non intégré à Captvty CLI 2.9.3. Projet indépendant, non officiel.

## 1. Origine et diagnostic

Captvty 3.0.1.28 retournait un catalogue vide pour RMC Story, RMC Découverte et RMC Life, sous Windows comme sous Mono. BFMTV et BFM Business continuaient à retourner des émissions. Les traces Mono contenaient notamment des erreurs de résolution DNS et des InvalidCastException dont la cause n'a pas été établie.

Le 26 novembre, `proxies.nextradiotv-production.eu-west-1.alphanetworks.tv` retournait NXDOMAIN, y compris auprès du serveur DNS faisant autorité. Cela explique au moins une partie des erreurs réseau observées ; la disparition définitive de cette API n'est pas démontrée.

Le laboratoire a exploré les métadonnées publiques de la nouvelle interface RMC+, indépendamment du moteur Captvty.

## 2. Source de référence

- `rmcplus-provider.py` : version 0.6, 261 lignes.
- Versions historiques locales : `rmcplus-provider-0.1.py` à `rmcplus-provider-0.5.py`.
- SHA-256 vérifié sur le source 0.6 :

```text
1d9344e49076ca38ace56714b4b68dd05fa68e4366845a81e735928c47ec3476  rmcplus-provider.py
```

## 3. Installation et utilisation

Python 3 avec sa bibliothèque standard (argparse, urllib, sqlite3, json, subprocess). Aucun paquet pip nécessaire pour le catalogue. Validation historique sous Python 3.13.5 ; version minimale non déterminée. Pour les médias publics, yt-dlp et FFmpeg doivent être disponibles. Les essais ont utilisé yt-dlp 2026.10.26.

```bash
python3 rmcplus-provider.py --version
python3 rmcplus-provider.py --help
python3 rmcplus-provider.py update
python3 rmcplus-provider.py update 'RMC Découverte'
python3 rmcplus-provider.py list 'RMC Life' Castle
python3 rmcplus-provider.py info 'RMC Life' ba-castle-saison-trois-intempo --refresh
```

| Commande | Fonction |
|---|---|
| `update [channel]` | Actualiser une chaîne ou les trois |
| `list channel [query]` | Lire le catalogue local |
| `info channel id` | Afficher les métadonnées JSON locales |
| `info channel id --refresh` | Consulter les métadonnées distantes sans modifier le cache |
| `formats channel id` | Lister les formats d'un contenu confirmé public |
| `get channel id` | Télécharger un contenu confirmé public, non direct, pris en charge par yt-dlp |

Options globales avant la sous-commande : `--db` (défaut `rmcplus.sqlite`), `--version`.

Options update : `--delay` (0,5 s par défaut entre requêtes), `--limit` (0 = sans limite ; une valeur positive interdit la publication du résultat), `--enrich` (métadonnées supplémentaires pour les tuiles directement lisibles), `--allow-partial` (accepter les avertissements de pagination, jamais les erreurs ; retour 1 si partiel accepté).

Options formats/get : `--ytdlp` pour choisir l'exécutable. Option get : `-o` / `--output`, modèle de nom yt-dlp. La qualité est fixée à `bestvideo+bestaudio` avec fusion MP4 demandée ; pas de sélection high/low/numérique en 0.6.

`list` effectue une recherche par sous-chaîne insensible à la casse (casefold) sur titre et sous-titre concaténés. Pas de suppression des accents ni de wildcards. Tri lexicographique des identifiants. Sortie TSV : id, titre, sous-titre, saison/épisode, durée, date de diffusion, date d'expiration.

## 4. Architecture du catalogue public

Le client interroge le BFF `https://bff.rmcplus.fr/v1` avec `model=web`. Les chemins acceptés sont `/page` et `/composant/contenu/…`, relatifs au BFF. Aucun compte, cookie de session ou jeton d'authentification n'est configuré par le provider.

| Chaîne | Composant de catalogue |
|---|---|
| RMC Story | `carrou-hybrid-tous-les-replays-rmc-story-1` |
| RMC Découverte | `hybrid-carrou-rmc-decouverte-tous-les-programmes` |
| RMC Life | `carrou-hybrid-tous-les-replays-rmc-life` |

La mosaïque utilise les paramètres `source=cms`, `type=mosaique`, `page_id=accueil`. Les actions `regarder` identifient les tuiles directement lisibles ; les actions `lien` conduisent aux pages de programmes. Le parcours récursif des objets JSON repère les rails `type_tuile=episode`. Les métadonnées sont normalisées et fusionnées par identifiant ; la première valeur non vide est conservée lors de la fusion.

Le client utilise un timeout HTTP de 30 s et jusqu'à trois tentatives pour les erreurs réseau prévues et HTTP 408, 429, 500, 502, 503, 504. Attentes de 2 puis 4 s, éventuellement prolongées par Retry-After numérique (maximum accepté 120 s). Les autres erreurs HTTP ne sont pas automatiquement reprises.

## 5. Pagination : évolution 0.5 vers 0.6

La version 0.5 a rencontré une mosaïque Découverte de 300 éléments annoncés avec seulement 299 identifiants uniques. Le cache précédent a été conservé.

Essais du 26 novembre sur la mosaïque Découverte : tailles 50, 60, 75, 100, 125, 150 et 200 acceptées ; tailles 225, 250, 275, 299, 300 et 301 retournant HTTP 404. La plage 201–224 n'a pas été testée. Les tailles 100, 150 et 200 ont chacune fourni le même ensemble de 301 identifiants uniques, sans doublon.

La 0.6 commence les mosaïques à 200 et les rails incomplets à 100. Un rail embarqué peut ne contenir que les 50 premiers épisodes. Une nouvelle première page est demandée avant de changer la taille. En cas d'incohérence, les tailles inférieures parmi 150, 100, 75, 50 sont essayées.

Contrôles : total non négatif, taille attendue de chaque page, stabilité du total, nombre d'identifiants uniques égal au total. Si toutes les tentatives échouent, pages incomplètes ou total variable produisent une erreur ; des doublons persistants seuls produisent un avertissement. Une exception HTTP définitive ne déclenche pas cette réduction de taille. Les rails déjà complets ne passent pas par ces contrôles ; la stabilité du contenu à total constant n'est pas garantie.

## 6. Cache SQLite

```sql
CREATE TABLE IF NOT EXISTS videos(
    channel TEXT, id TEXT, data TEXT,
    PRIMARY KEY(channel,id)
);
```

`data` contient les métadonnées JSON normalisées. Le remplacement des lignes d'une chaîne se fait dans une transaction SQLite : suppression puis insertion. Une erreur ou un avertissement non accepté conserve le cache précédent de la chaîne. Les autres chaînes peuvent néanmoins être actualisées. Une mise à jour limitée par `--limit` ne publie jamais ses résultats, même avec retour 0.

`info --refresh` exige une section player unique correspondant à l'identifiant demandé ; il conserve les titres et les informations de navigation du catalogue et enrichit uniquement la réponse affichée. Les champs absents ne remplacent pas les valeurs existantes. La valeur authent absente du cache ne signifie pas que le contenu est public.

Codes : 0 pour succès (y compris liste vide ou essai limité sans erreur), 1 pour erreur gérée ou catalogue partiel accepté, 2 pour erreur de syntaxe argparse. formats/get propagent le code de yt-dlp. Les exceptions SQLite non gérées peuvent produire une trace Python.

## 7. Validation historique du catalogue 0.6

| Chaîne | Programmes | Vidéos | Requêtes | Durée |
|---|---:|---:|---:|---:|
| RMC Découverte | 301/301 | 1829 | 70 | 65,5 s |
| RMC Story | 238/238 | 1389 | 78 | 77,6 s |
| RMC Life | 100/100 | 1336 | 48 | 46,9 s |
| Total | 639/639 | 4554 | 196 | 190 s |

Trois actualisations réussies, sans avertissement ni erreur. Ces chiffres sont des instantanés historiques, pas une garantie de disponibilité actuelle. Rails observés : Seuls face à l'Alaska (202), Un gars, une fille (198 et 58), autres rails de 58 à 89 épisodes.

Contrôle SQLite historique : intégrité OK avant et après passage à 0.6. Ancien cache 4545 vidéos, nouveau 4554 (+9 net). La comparaison détaillée des identifiants n'a pas été effectuée.

## 8. Médias publics : validation Castle

Les commandes médias relisent les métadonnées distantes, exigent un player unique correspondant à l'identifiant, `authent is False`, `is_live is False` et une URL DASH HTTPS. Elles n'utilisent pas de session authentifiée. Le code ne contient pas d'analyseur DRM indépendant ; yt-dlp est utilisé sans option autorisant les formats non téléchargeables. Aucun contournement DRM n'est implémenté.

Bande-annonce publique Castle, identifiant `ba-castle-saison-trois-intempo`, RMC Life : six formats observés (cinq vidéo et un audio). Téléchargement de validation 1080p H.264, AAC, 34,219 s, 12 485 652 octets. Quatre essais (manuel, automatique, 0.5 et 0.6) ont produit le même SHA-256 :

```text
125c75c27b353929424aa6227d99bbe98c6f1259211b3fc79c13d910fc2793ff
```

En 0.6 : info 0,400 s, formats 1,210 s, get 4,278 s, retours 0. Le refus d'un contenu non confirmé public a également été vérifié (retour 1). Aucun replay authentifié n'a été téléchargé.

## 9. Observations DRM (27 novembre 2026)

Observations des manifestes pendant la lecture officielle, sans extraction de clés ni déchiffrement. Les replays examinés après connexion et publicité présentaient une protection vidéo DASH CENC, Widevine et PlayReady.

| Replay examiné | Chaîne | Résultat |
|---|---|---|
| Les restaus routiers sont toujours sympas | Story | DRM vidéo déclaré |
| Fred Sausset, épisode 2 | Découverte | DRM vidéo déclaré |
| Les experts du nettoyage | Life | DRM vidéo déclaré |
| Le Bigdil | Story | DRM vidéo déclaré |

Quatre replays distincts, pas cinq : Un gars, une fille n'a pas été validé indépendamment. L'identifiant exact de l'épisode du Bigdil n'a pas été confirmé. Un flux texte français a été observé pour ce dernier, sans validation du format. L'absence de déclaration DRM sur certaines pistes audio ne prouve pas leur absence de chiffrement.

| Direct | Manifeste observé |
|---|---|
| RMC Story | HLS fMP4, SAMPLE-AES, déclarations DRM |
| RMC Découverte | HLS fMP4, SAMPLE-AES, déclarations DRM |
| RMC Life | HLS fMP4, SAMPLE-AES, déclarations DRM |
| BFMTV | HLS MPEG-TS, aucune déclaration EXT-X-KEY dans la playlist examinée |

Les observations RMC incluent FairPlay et PlayReady ; une troisième déclaration n'a pas été entièrement identifiée. Le direct BFMTV n'a pas fait l'objet d'un téléchargement de validation. Aucun replay BFMTV testé. Ces échantillons ne permettent pas de généraliser à tous les contenus ou à toutes les dates.

## 10. Projet complémentaire : OBS TV Recorder

[obs-tv-recorder](https://github.com/k3ck3c/obs-tv-recorder) est un projet distinct à consulter pour l'enregistrement de lectures autorisées, dans les limites des droits et conditions du service. Il ne fait pas partie du provider RMC+ et ne constitue pas une garantie d'enregistrement des contenus protégés. Son fonctionnement avec RMC+ n'a pas été validé dans ce laboratoire. Les restrictions de capture éventuellement imposées par le lecteur doivent être respectées.

## 11. Limites et suites possibles

- Provider autonome expérimental, API susceptible de changer.
- Pas de gestion de compte, de directs ou de déchiffrement DRM.
- Pas de garantie de complétude au-delà des contrôles de pagination décrits.
- Pas de sélection de qualité high/low/numérique ; affichage de progression à approfondir.
- Tests historiques effectués sous Debian 13 ; pas de validation multi-distribution de ce provider.
- Éventuelle intégration du catalogue public dans Captvty CLI à étudier séparément.
- Ne pas publier les bases locales, vidéos, manifestes bruts ou informations de session. Les archives de versions Python doivent être relues avant publication.


## 12. Licence

Ce projet est distribué sous licence MIT. Voir le fichier [LICENSE](LICENSE).

Ce projet indépendant ne constitue pas un service officiel de RMC+.
