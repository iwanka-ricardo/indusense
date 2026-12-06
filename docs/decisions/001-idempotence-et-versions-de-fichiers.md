# 001 — Idempotence et versions de fichiers

- **Statut** : acceptée, implémentée (BRONZE v0.1.0 ; version lue et publication SILVER v0.2.0)
- **Date** : 2026-12-02
- **Référence** : document d'architecture §1.1, §3.4, §3.5

## Contexte

L'ingestion doit pouvoir être rejouée sans créer de doublons techniques, tout en
conservant toutes les observations des sources, y compris les lignes identiques
d'un même fichier (qui peuvent être des événements légitimes). Les fournisseurs
peuvent aussi renvoyer un fichier corrigé ou complété.

## Décision

1. **Identité d'une ligne** : `PRIMARY KEY (_source_hash, _row_number)`, où
   `_source_hash` est le SHA-256 des octets du fichier et `_row_number` le numéro
   d'enregistrement dans la source.
2. **Chargement** : `INSERT … ON CONFLICT DO NOTHING`, par paquets, dans une seule
   transaction par source (tout ou rien). `RETURNING` compte exactement les lignes
   réellement insérées.
3. **Version de fichier** : une version = un `_source_hash`. Un fichier modifié est
   une nouvelle version, chargée **entièrement**, à côté des précédentes. BRONZE ne
   supprime ni ne remplace jamais une version.
4. **Traçabilité** : chaque exécution crée un lot par source dans
   `meta.ingestion_batches`, même lorsqu'aucune ligne n'est insérée
   (`rows_inserted = 0`, `rows_skipped = rows_read`).

## Conséquences

| Situation | Résultat |
|---|---|
| même fichier rejoué | 0 insertion, un lot de plus |
| même contenu sous un autre nom | même hash : 0 insertion ; `_source_file` garde le premier nom |
| deux lignes identiques dans un fichier | les deux conservées (numéros différents), même `_row_hash` |
| fichier corrigé (valeur modifiée) | nouvelle version complète ; l'ancienne reste |
| fichier complété (lignes ajoutées en fin) | nouvelle version complète : les lignes communes existent **dans les deux versions** |

- Le volume BRONZE croît avec les versions reçues : c'est le prix de la conservation intégrale.
- **SILVER doit choisir la version à utiliser.** Règle **validée avec le métier
  le 2026-12-04** ([005](005-regles-metier-silver.md), règle 12) : un nouveau
  fichier remplace entièrement le précédent. Implémentation (`silver/lineage.py`) :
  la version d'une table est désignée par son **dernier lot `SUCCESS`**, et ses
  lignes sont lues par **`_source_hash`** (et non par `_batch_id`). Un rejeu crée
  un lot sans insérer de ligne : il désigne la même version. Un retour à un fichier
  déjà reçu désigne bien ce fichier, même si son rejeu n'a inséré aucune ligne
  (la règle « dernier lot ayant `rows_inserted > 0` », envisagée au départ, aurait
  gardé la version intermédiaire). Contrôle : nombre de lignes lues = `rows_read`
  du lot. Les autres versions restent consultables en BRONZE.
- **Publication SILVER idempotente** (`silver/publisher.py`) : chaque exécution
  remplace le contenu des tables `silver.*` en une transaction (rien ne change en
  cas d'échec). Mêmes versions BRONZE, même configuration et même code donnent le
  même contenu : une empreinte SHA-256 des lignes publiées (hors `_run_id`),
  enregistrée dans `meta.silver_runs.details`, le prouve. Vérifié sur les données
  réelles et par `tests/integration/test_silver_publication.py`.
- Le hash de ligne dépend de la convention `json-array-utf8-v1` (enregistrée dans
  chaque lot) : la modifier impose une nouvelle version de convention.
- Garanti par le test d'intégration `tests/integration/test_bronze_idempotence.py`
  (vérifié par mutation : sans `ON CONFLICT`, il échoue).

## Alternatives écartées

- **Clé sur `_row_hash`** : fusionnerait des lignes identiques légitimes d'un même
  fichier — une décision métier qui relève de SILVER ([002](002-politique-de-dedoublonnage.md)).
- **Clé naturelle métier** : la source contient des conflits de clé (1 340 heures
  dans `telemetry`) ; ces lignes seraient perdues.
- **Remplacer l'ancienne version** (`DELETE` + `INSERT`) : contraire au principe
  de conservation, rend un résultat passé irreproductible.
- **Ne charger que les lignes nouvelles d'un fichier complété** : suppose que la
  partie commune est inchangée ; fragile et non vérifiable sans comparaison métier.
