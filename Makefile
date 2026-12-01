.PHONY: help up down logs seed prepare reset migrate db-shell test types lint lint-fix lint-api lint-fix-api type-check type-check-api cloud-login cloud-config cloud-check deploy-config deploy-api build-web bundle-check deploy-web deploy prod-smoke prod-seed export-leads export-accounts change-plan resend-notifications set-admin prod-export-leads prod-export-accounts prod-change-plan prod-resend-notifications prod-set-admin

DRY_RUN ?= 0
DRY_FLAG = $(if $(filter 1 true TRUE yes,$(DRY_RUN)),--dry-run,)

help:
	@echo "Available commands:"
	@echo "  make up           - Build and start full stack (postgres, auth emulator, api, web)"
	@echo "  make down         - Gracefully stop full stack (persists emulator and db data)"
	@echo "  make logs         - Follow container logs"
	@echo "  make seed         - Seed demo user (demo@vixenone.app / demo1234) into Auth emulator"
	@echo "  make prepare      - Run prepare command (MODE=migrate or MODE=seed, default seed)"
	@echo "  make reset        - Stop stack, wipe db volume, emulator data & uploads, start fresh"
	@echo "  make migrate      - Run Alembic database migrations"
	@echo "  make db-shell     - Open psql shell inside postgres container"
	@echo "  make test         - Run backend unit tests inside api container"
	@echo "  make types        - Generate frontend types from OpenAPI schema"
	@echo "  make lint         - Run lint/syntax checks (read-only)"
	@echo "  make lint-fix     - Auto-fix lint errors"
	@echo "  make type-check   - Run type checker (mypy)"
	@echo "  make cloud-login  - Authenticate gcloud, ADC, and Firebase via interactive terminal"
	@echo "  make cloud-config - Set gcloud project (vixenone) and region (asia-south1)"
	@echo "  make cloud-check  - Verify active account, project, Cloud SQL, buckets, secrets, and Firebase"
	@echo "  make deploy-config - Validate and print production environment configuration"
	@echo "  make deploy-api   - Build production API image, apply migrations, and deploy Cloud Run service"
	@echo "  make build-web    - Build frontend in one-off container without dev stack (DRY_RUN=1 supported)"
	@echo "  make bundle-check - Verify built bundle for production API key and absence of test tokens"
	@echo "  make deploy-web   - Build frontend, run bundle check, and deploy to Firebase Hosting"
	@echo "  make deploy       - Full production deploy (config, api, web, smoke check; DRY_RUN=1 supported)"
	@echo "  make prod-smoke   - Run smoke check against production deployment"
	@echo "  make prod-seed    - Seed demo user in production Cloud Run job (prompts for confirmation)"
	@echo "  make export-leads          - Export local trial leads to exports/ CSV"
	@echo "  make export-accounts       - Export local company accounts to exports/ CSV"
	@echo "  make change-plan           - Change local account plan (EMAIL=<email> | ACCOUNT_ID=<uuid>) ACTION=<mark-paid|extend-trial|end-paid|mark-internal> [LIMIT=N] [DAYS=N] [APPLY=1]"
	@echo "  make resend-notifications  - Resend failed local trial lead notifications"
	@echo "  make set-admin             - Grant or revoke local admin access (EMAIL=<email> | ACCOUNT_ID=<uuid>) ACTION=<grant|revoke> [APPLY=1]"
	@echo "  make prod-export-leads     - Export production trial leads to exports/ CSV (DRY_RUN=1 supported)"
	@echo "  make prod-export-accounts  - Export production company accounts to exports/ CSV (DRY_RUN=1 supported)"
	@echo "  make prod-change-plan      - Change production account plan (ACCOUNT_ID=<uuid> ACTION=<mark-paid|extend-trial|end-paid|mark-internal> [LIMIT=N] [DAYS=N] [APPLY=1] [DRY_RUN=1])"
	@echo "  make prod-resend-notifications - Resend failed production trial lead notifications (DRY_RUN=1 supported)"
	@echo "  make prod-set-admin        - Grant or revoke production admin access (ACCOUNT_ID=<uuid> ACTION=<grant|revoke> [APPLY=1] [DRY_RUN=1])"

up:
	@mkdir -p emulator-data uploads
	docker compose up -d --build

down:
	docker compose down

logs:
	docker compose logs -f

seed:
	@if docker compose ps --services --filter "status=running" | grep -q "^api$$"; then \
		docker compose exec -T api python -m app.cli.seed; \
	else \
		docker compose run --rm -T api python -m app.cli.seed; \
	fi

prepare:
	@if docker compose ps --services --filter "status=running" | grep -q "^api$$"; then \
		docker compose exec -T api python -m app.cli.prepare $(MODE); \
	else \
		docker compose run --rm -T api prepare $(MODE); \
	fi

reset:
	docker compose down -v
	rm -rf emulator-data uploads
	mkdir -p emulator-data uploads
	docker compose up -d --build

migrate:
	docker compose exec -T api alembic upgrade head

db-shell:
	docker compose exec postgres psql -U vixenone -d vixenone

test:
	@set -e; \
	PG_USER=$$(docker compose exec -T postgres printenv POSTGRES_USER 2>/dev/null | tr -d '\r\n'); \
	PG_USER=$${PG_USER:-vixenone}; \
	PG_DB=$$(docker compose exec -T postgres printenv POSTGRES_DB 2>/dev/null | tr -d '\r\n'); \
	PG_DB=$${PG_DB:-vixenone}; \
	PG_PASS=$$(docker compose exec -T postgres printenv POSTGRES_PASSWORD 2>/dev/null | tr -d '\r\n'); \
	PG_PASS=$${PG_PASS:-vixenone}; \
	TEST_DB="$${PG_DB}_test"; \
	TEST_DB_URL="postgresql+psycopg://$${PG_USER}:$${PG_PASS}@postgres:5432/$${TEST_DB}"; \
	TEST_UPLOAD_DIR="/tmp/test_uploads"; \
	echo "Creating fresh test database $${TEST_DB}..."; \
	docker compose exec -T postgres psql -U "$$PG_USER" -d postgres -c "DROP DATABASE IF EXISTS $${TEST_DB} WITH (FORCE);" >/dev/null; \
	docker compose exec -T postgres psql -U "$$PG_USER" -d postgres -c "CREATE DATABASE $${TEST_DB};" >/dev/null; \
	cleanup() { \
		EXIT_CODE=$$?; \
		echo "Dropping test database $${TEST_DB}..."; \
		docker compose exec -T postgres psql -U "$$PG_USER" -d postgres -c "DROP DATABASE IF EXISTS $${TEST_DB} WITH (FORCE);" >/dev/null 2>&1 || true; \
		if docker compose ps --services --filter "status=running" | grep -q "^api$$"; then \
			docker compose exec -T api rm -rf "$$TEST_UPLOAD_DIR" >/dev/null 2>&1 || true; \
		fi; \
		exit $$EXIT_CODE; \
	}; \
	trap cleanup EXIT INT TERM; \
	echo "Running migrations on $${TEST_DB}..."; \
	if docker compose ps --services --filter "status=running" | grep -q "^api$$"; then \
		docker compose exec -T -e DATABASE_URL="$$TEST_DB_URL" -e UPLOAD_DIR="$$TEST_UPLOAD_DIR" api alembic upgrade head && \
		echo "Running tests against $${TEST_DB}..." && \
		docker compose exec -T -e DATABASE_URL="$$TEST_DB_URL" -e UPLOAD_DIR="$$TEST_UPLOAD_DIR" api pytest tests $(ARGS); \
	else \
		docker compose run --rm -T -e DATABASE_URL="$$TEST_DB_URL" -e UPLOAD_DIR="$$TEST_UPLOAD_DIR" api alembic upgrade head && \
		echo "Running tests against $${TEST_DB}..." && \
		docker compose run --rm -T -e DATABASE_URL="$$TEST_DB_URL" -e UPLOAD_DIR="$$TEST_UPLOAD_DIR" api pytest tests $(ARGS); \
	fi

types:
	docker compose exec -T web npx --no-install openapi-typescript http://api:8000/api/openapi.json -o src/lib/types/schema.ts

lint: lint-api

lint-fix: lint-fix-api

lint-api:
	@if docker compose ps --services --filter "status=running" | grep -q "^api$$"; then \
		docker compose exec -T api ruff check app tests; \
	else \
		docker compose run --rm -T api ruff check app tests; \
	fi

lint-fix-api:
	@if docker compose ps --services --filter "status=running" | grep -q "^api$$"; then \
		docker compose exec -T api ruff check --fix app tests; \
	else \
		docker compose run --rm -T api ruff check --fix app tests; \
	fi

type-check: type-check-api

type-check-api:
	@if docker compose ps --services --filter "status=running" | grep -q "^api$$"; then \
		docker compose exec -T api mypy app; \
	else \
		docker compose run --rm -T api mypy app; \
	fi

cloud-login:
	./scripts/cloud-tools.sh gcloud auth login --no-launch-browser
	./scripts/cloud-tools.sh gcloud auth application-default login --no-launch-browser
	./scripts/cloud-tools.sh firebase login --no-localhost

cloud-config:
	./scripts/cloud-tools.sh gcloud config set project vixenone
	./scripts/cloud-tools.sh gcloud config set compute/region asia-south1

cloud-check:
	@echo "=== Active Account ==="
	@./scripts/cloud-tools.sh gcloud auth list --filter=status:ACTIVE
	@echo ""
	@echo "=== Active Project ==="
	@./scripts/cloud-tools.sh gcloud config get-value project
	@echo ""
	@echo "=== Cloud SQL Instances ==="
	@./scripts/cloud-tools.sh gcloud sql instances list
	@echo ""
	@echo "=== Cloud Storage Buckets ==="
	@./scripts/cloud-tools.sh gcloud storage buckets list
	@echo ""
	@echo "=== Secrets ==="
	@./scripts/cloud-tools.sh gcloud secrets list
	@echo ""
	@echo "=== Firebase Projects ==="
	@./scripts/cloud-tools.sh firebase projects:list

deploy-config:
	@./scripts/deploy.sh $(DRY_FLAG) config

deploy-api:
	@./scripts/deploy.sh $(DRY_FLAG) deploy-api

build-web:
	@./scripts/deploy.sh $(DRY_FLAG) build-web

bundle-check:
	@./scripts/deploy.sh $(DRY_FLAG) bundle-check

deploy-web:
	@./scripts/deploy.sh $(DRY_FLAG) deploy-web

deploy:
	@./scripts/deploy.sh $(DRY_FLAG) deploy

prod-smoke:
	@./scripts/deploy.sh $(DRY_FLAG) smoke

prod-seed:
	@./scripts/deploy.sh $(DRY_FLAG) seed

export-leads:
	@set -e; \
	mkdir -p exports; \
	STAMP=$$(date +%Y%m%d-%H%M%S); \
	OUT="exports/leads-$${STAMP}.csv"; \
	TMP="exports/.leads-$${STAMP}-$$$$.tmp"; \
	trap 'rm -f "$$TMP"' EXIT INT TERM; \
	if docker compose exec -T api python -m app.cli.export_leads_csv > "$$TMP"; then \
		mv "$$TMP" "$$OUT"; \
		echo "Exported to $$OUT"; \
	else \
		rm -f "$$TMP"; \
		exit 1; \
	fi

export-accounts:
	@set -e; \
	mkdir -p exports; \
	STAMP=$$(date +%Y%m%d-%H%M%S); \
	OUT="exports/accounts-$${STAMP}.csv"; \
	TMP="exports/.accounts-$${STAMP}-$$$$.tmp"; \
	trap 'rm -f "$$TMP"' EXIT INT TERM; \
	if docker compose exec -T api python -m app.cli.export_accounts_csv > "$$TMP"; then \
		mv "$$TMP" "$$OUT"; \
		echo "Exported to $$OUT"; \
	else \
		rm -f "$$TMP"; \
		exit 1; \
	fi

change-plan:
	@EMAIL='$(subst ','\'',$(EMAIL))' \
	ACCOUNT_ID='$(subst ','\'',$(ACCOUNT_ID))' \
	ACTION='$(subst ','\'',$(ACTION))' \
	LIMIT='$(subst ','\'',$(LIMIT))' \
	DAYS='$(subst ','\'',$(DAYS))' \
	APPLY='$(subst ','\'',$(APPLY))' \
	sh -e -c ' \
	if [ -z "$$ACTION" ]; then \
		echo "Usage: make change-plan (EMAIL=<email> | ACCOUNT_ID=<uuid>) ACTION=<mark-paid|extend-trial|end-paid|mark-internal> [LIMIT=N] [DAYS=N] [APPLY=1]" >&2; \
		exit 1; \
	fi; \
	if [ -n "$$EMAIL" ] && [ -n "$$ACCOUNT_ID" ]; then \
		echo "Error: Pass either EMAIL or ACCOUNT_ID, not both." >&2; \
		exit 1; \
	fi; \
	if [ -z "$$EMAIL" ] && [ -z "$$ACCOUNT_ID" ]; then \
		echo "Error: Pass either EMAIL or ACCOUNT_ID." >&2; \
		exit 1; \
	fi; \
	if [ -n "$$EMAIL" ]; then \
		set -- --email "$$EMAIL"; \
	else \
		set -- --account-id "$$ACCOUNT_ID"; \
	fi; \
	set -- "$$@" --action "$$ACTION"; \
	if [ -n "$$LIMIT" ]; then set -- "$$@" --limit "$$LIMIT"; fi; \
	if [ -n "$$DAYS" ]; then set -- "$$@" --days "$$DAYS"; fi; \
	if [ "$$APPLY" = "1" ]; then set -- "$$@" --apply; fi; \
	docker compose exec -T api python -m app.cli.change_plan "$$@" \
	'

resend-notifications:
	@docker compose exec -T api python -m app.cli.resend_trial_notifications

set-admin:
	@EMAIL='$(subst ','\'',$(EMAIL))' \
	ACCOUNT_ID='$(subst ','\'',$(ACCOUNT_ID))' \
	ACTION='$(subst ','\'',$(ACTION))' \
	APPLY='$(subst ','\'',$(APPLY))' \
	sh -e -c ' \
	if [ -n "$$EMAIL" ] && [ -n "$$ACCOUNT_ID" ]; then \
		echo "Error: Pass either EMAIL or ACCOUNT_ID, not both." >&2; \
		exit 1; \
	fi; \
	if [ -z "$$EMAIL" ] && [ -z "$$ACCOUNT_ID" ]; then \
		echo "Error: Pass either EMAIL or ACCOUNT_ID." >&2; \
		exit 1; \
	fi; \
	case "$$ACTION" in \
		grant) action_flag="--grant" ;; \
		revoke) action_flag="--revoke" ;; \
		*) \
			echo "Usage: make set-admin (EMAIL=<email> | ACCOUNT_ID=<uuid>) ACTION=<grant|revoke> [APPLY=1]" >&2; \
			exit 1 ;; \
	esac; \
	if [ -n "$$EMAIL" ]; then \
		set -- --email "$$EMAIL"; \
	else \
		set -- --account-id "$$ACCOUNT_ID"; \
	fi; \
	set -- "$$@" "$$action_flag"; \
	if [ "$$APPLY" = "1" ]; then set -- "$$@" --apply; fi; \
	docker compose exec -T api python -m app.cli.set_admin "$$@" \
	'

prod-export-leads:
	@./scripts/prod-ops.sh $(DRY_FLAG) export-leads

prod-export-accounts:
	@./scripts/prod-ops.sh $(DRY_FLAG) export-accounts

prod-change-plan:
	@ACCOUNT_ID="$(ACCOUNT_ID)" ACTION="$(ACTION)" LIMIT="$(LIMIT)" DAYS="$(DAYS)" APPLY="$(APPLY)" ./scripts/prod-ops.sh $(DRY_FLAG) change-plan

prod-resend-notifications:
	@./scripts/prod-ops.sh $(DRY_FLAG) resend-notifications

prod-set-admin:
	@EMAIL='$(subst ','\'',$(EMAIL))' \
	ACCOUNT_ID='$(subst ','\'',$(ACCOUNT_ID))' \
	ACTION='$(subst ','\'',$(ACTION))' \
	APPLY='$(subst ','\'',$(APPLY))' \
	sh -e -c ' \
	if [ -n "$$EMAIL" ]; then \
		echo "Error: prod-set-admin accepts ACCOUNT_ID only (EMAIL is not allowed)." >&2; \
		exit 1; \
	fi; \
	ACCOUNT_ID="$$ACCOUNT_ID" ACTION="$$ACTION" APPLY="$$APPLY" ./scripts/prod-ops.sh $(DRY_FLAG) set-admin \
	'

