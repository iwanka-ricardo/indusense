# Indusense - commandes du projet. `make help` pour la liste.
.DEFAULT_GOAL := help
.PHONY: help env up down ps logs migrate revision check-schema schemas contracts bronze silver api test test-unit

help: ## Affiche cette aide
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  %-10s %s\n", $$1, $$2}'

env: ## Crée .env à partir de .env.example (sans écraser un .env existant)
	@test -f .env && echo ".env existe déjà" || (cp .env.example .env && echo ".env créé : pense à changer les mots de passe")

# --- Infrastructure (Docker Compose) ---------------------------------------
up: ## Démarre les services (db, pgAdmin, Prometheus, Alertmanager, Grafana)
	docker compose up -d

down: ## Arrête et supprime les conteneurs (les volumes sont conservés)
	docker compose down

ps: ## État des conteneurs
	docker compose ps

logs: ## Logs des services (make logs s=db pour un seul service)
	docker compose logs -f $(s)

# --- Schéma de base (Alembic, seule source de vérité) ----------------------
migrate: ## Applique les migrations Alembic
	uv run alembic upgrade head

revision: ## Génère une migration depuis les modèles (make revision m="message" [id=0003])
	uv run alembic revision --autogenerate -m "$(m)" $(if $(id),--rev-id $(id),)

check-schema: ## Vérifie que la base correspond aux modèles et contrats (aucune migration en attente)
	uv run alembic check

# --- Contrats de données ----------------------------------------------------
schemas: ## Régénère les JSON Schema des contrats depuis les modèles
	uv run python -m indusense.contracts.bronze
	uv run python -m indusense.contracts.silver

contracts: ## Valide les contrats config/bronze/*.yml et config/silver/*.yml
	@uv run python -c "from indusense.contracts.bronze import load_bronze_contracts as l; \
	[print(f'OK  {p}  ->  {c.qualified_table} (v{c.version})') for p, c in l('config/bronze').items()]"
	@uv run python -c "from indusense.contracts.silver import load_silver_contracts as l; c = l(); \
	[print(f'OK  config/silver/{t.table}.yml  ->  {t.qualified_table} (v{t.version})') for t in c.tables.values()]; \
	print('OK  règles SILVER : units, anonymization, deduplication, imputation, outliers, quality_rules')"

# --- Pipeline ---------------------------------------------------------------
bronze: ## Ingestion BRONZE
	uv run python -m indusense.cli bronze

silver: ## Calcul et publication SILVER (recalcul complet, rejouable)
	uv run python -m indusense.cli silver

api: ## Lance l'API sur l'hôte (scrapée par Prometheus)
	uv run python -m indusense.api.main

test: ## Lance tous les tests (intégration : base PostgreSQL temporaire, nécessite make up)
	uv run pytest

test-unit: ## Lance les tests sans base de données
	uv run pytest -m "not integration"
