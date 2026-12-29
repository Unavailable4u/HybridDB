PSQL = docker compose exec -T -u postgres db psql -d hybriddb -v ON_ERROR_STOP=1
APPLIER = docker compose exec -T -u postgres db env PYTHONPATH=/opt/hybriddb python3 -u -m hybriddb_applier

.PHONY: setup up down logs psql status observe advice rehearse apply check undo changes traffic demo demo-writes experiment probe test reset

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

# Builds one verified index on the real database, and removes it if it does not help.
apply:
	@test -n "$(ID)" || { echo "usage: make apply ID=3"; exit 1; }
	$(APPLIER) apply $(ID)

# Judges changes that are still being watched.
check:
	$(APPLIER) check

undo:
	@test -n "$(ID)" || { echo "usage: make undo ID=3"; exit 1; }
	$(APPLIER) undo $(ID)

changes:
	$(PSQL) -x -c "SELECT id, advice_id, at, status, statement, reason FROM hybriddb.changes ORDER BY id"

# Steady demo queries on shop.orders. Run it in a second terminal during `make apply`.
traffic:
	$(PSQL) -q -o /dev/null < demo/traffic.sql

# Runs the hard cases and saves what happened. ASK_MODEL=1 tests your model's suggestions; MODEL= picks one.
# CASE= runs the named cases only; GRID=1 runs the grid instead; GAPS=1 measures at several gaps between queries; WATCH= sets how many seconds the applier watches (10).
RUNS ?= 3
experiment:
	@mkdir -p paper/results
	@out=paper/results/$$(date +%Y%m%d-%H%M%S).jsonl; \
	docker compose exec -T -u postgres $(if $(MODEL),-e LLM_MODEL=$(MODEL)) db env PYTHONPATH=/opt/hybriddb \
	    python3 -u -m hybriddb_lab --runs $(RUNS) $(if $(ASK_MODEL)$(MODEL),--ask-model) $(foreach c,$(CASE),--case $(c)) $(if $(GRID),--grid) $(if $(GAPS),--gaps) $(if $(WATCH),--watch $(WATCH)) > $$out; \
	status=$$?; echo "Records saved in $$out"; exit $$status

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

# Times one read with and without its index, side by side, in a throwaway database.
probe:
	docker compose exec -T -u postgres db psql -q -d postgres < failure_lab/pair_probe.sql

test:
	PYTHONPATH=agent:failure_lab python3 -m unittest discover -s tests -v

# Deletes the database volume and everything in it.
reset:
	docker compose down -v
