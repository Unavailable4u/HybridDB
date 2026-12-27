PSQL = docker compose exec -T -u postgres db psql -d hybriddb -v ON_ERROR_STOP=1

.PHONY: setup up down logs psql status observe advice rehearse demo demo-writes test reset

setup:
	@test -f .env || { sed "s/^POSTGRES_PASSWORD=.*/POSTGRES_PASSWORD=$$(openssl rand -hex 16)/" .env.example > .env; chmod 600 .env; }
	@echo "Now put your key after LLM_API_KEY= in .env"

up:
	docker compose up -d --build --wait
	@$(PSQL) -q -c "SET client_min_messages = warning" -c "ALTER EXTENSION hybriddb UPDATE"

down:
	docker compose down

logs:
	docker compose logs -f db

psql:
	docker compose exec -u postgres db psql -d hybriddb

status:
	$(PSQL) -c "SELECT * FROM hybriddb.status"

observe:
	$(PSQL) -c "SELECT hybriddb.observe_now()"

advice:
	$(PSQL) -x -c "SELECT id, risk, source, title, verdict, evidence, suggested_sql FROM hybriddb.open_advice ORDER BY risk, id"

# Tries each open suggestion on a temporary copy of the database.
rehearse:
	docker compose exec -T -u postgres db env PYTHONPATH=/opt/hybriddb python3 -m hybriddb_rehearser

demo:
	$(PSQL) -q -o /dev/null < demo/01_missing_index.sql
	@sleep 2
	$(MAKE) observe
	@sleep 15
	$(MAKE) status advice

# Scenario with many writes and few reads.
demo-writes:
	$(PSQL) -q -o /dev/null < demo/02_write_heavy.sql
	@sleep 2
	$(MAKE) observe

test:
	PYTHONPATH=agent python3 -m unittest discover -s tests -v

# Deletes the database volume and everything in it.
reset:
	docker compose down -v
