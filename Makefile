PSQL = docker compose exec -T -u postgres db psql -d hybriddb -v ON_ERROR_STOP=1
APPLIER = docker compose exec -T -u postgres db env PYTHONPATH=/opt/hybriddb python3 -u -m hybriddb_applier

.PHONY: setup up down logs psql status observe advice rehearse values-on values-off apply check undo changes traffic demo demo-writes experiment tpch-data tpch job-data job-probe job job-steady job-steady-drop job-stop job-analyze probe test reset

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

# Lets rehearsal replay values your application really sent. Samples statements, with their values, into log
# files inside the database volume, kept about a week. Off unless you run this. Restarts the database.
RATE ?= 0.01
VALUE_SETTINGS = logging_collector log_destination log_directory log_filename log_truncate_on_rotation \
    log_rotation_age log_rotation_size log_timezone log_min_duration_sample log_statement_sample_rate

values-on:
	@for s in "logging_collector = on" "log_destination = 'jsonlog'" "log_directory = 'hybriddb_log'" \
	    "log_filename = 'hybriddb-%a.log'" "log_truncate_on_rotation = on" "log_rotation_age = '1d'" \
	    "log_rotation_size = 0" "log_timezone = 'UTC'" "log_min_duration_sample = 0" \
	    "log_statement_sample_rate = $(RATE)"; do $(PSQL) -q -c "ALTER SYSTEM SET $$s" || exit 1; done
	docker compose restart db
	docker compose up -d --wait

# Stops the sampling and deletes the sample files.
values-off:
	@for s in $(VALUE_SETTINGS); do $(PSQL) -q -c "ALTER SYSTEM RESET $$s" || exit 1; done
	docker compose restart db
	docker compose up -d --wait
	docker compose exec -T -u postgres db sh -c 'rm -rf "$$PGDATA/hybriddb_log"'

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
# CASE= runs the named cases only; GRID=1 runs the grid instead; GAPS=1 measures at several gaps between queries; GUESS=1 rehearses with guessed values; WATCH= sets how many seconds the applier watches (10).
RUNS ?= 3
# Which code a run used, saved in each record. An experiment also rebuilds first, so the database runs that code.
CODE = $(shell git rev-parse --short HEAD 2>/dev/null)$(shell git diff --quiet HEAD -- agent failure_lab extension docker 2>/dev/null || echo -changed)

experiment: up
	@mkdir -p paper/results
	@out=paper/results/$$(date +%Y%m%d-%H%M%S).jsonl; \
	docker compose exec -T -u postgres $(if $(MODEL),-e LLM_MODEL=$(MODEL)) db env PYTHONPATH=/opt/hybriddb HYBRIDDB_CODE=$(CODE) \
	    python3 -u -m hybriddb_lab --runs $(RUNS) $(if $(ASK_MODEL)$(MODEL),--ask-model) $(foreach c,$(CASE),--case $(c)) $(if $(GRID),--grid) $(if $(GAPS),--gaps) $(if $(GUESS),--guess) $(if $(WATCH),--watch $(WATCH)) > $$out; \
	status=$$?; echo "Records saved in $$out"; exit $$status

# TPC-H: the tables and queries are fetched into .tpch/, in a throwaway container. SF= sets the size.
SF ?= 0.1
tpch-data:
	@mkdir -p .tpch
	docker run --rm --user "$$(id -u):$$(id -g)" -e HOME=/tmp -v "$(CURDIR)/.tpch:/data" \
	    -v "$(CURDIR)/failure_lab/tpch_fetch.py:/fetch.py:ro" python:3.13-slim python /fetch.py /data $(SF)

# Every column the benchmark's queries search by, tried as an index. Needs `make values-on` first. Takes hours.
# ONLY="orders.o_orderdate" tries the named ones; WATCH= sets how long the applier watches (120).
tpch: up
	@test -f .tpch/scale || { echo 'run "make tpch-data" first'; exit 1; }
	docker compose exec -T -u root db rm -rf /tmp/tpch
	docker compose cp .tpch db:/tmp/tpch
	@mkdir -p paper/results
	@out=paper/results/tpch-$$(date +%Y%m%d-%H%M%S).jsonl; \
	docker compose exec -T -u postgres db env PYTHONPATH=/opt/hybriddb HYBRIDDB_CODE=$(CODE) python3 -u -m hybriddb_lab.tpch \
	    $(foreach c,$(ONLY),--only $(c)) $(if $(WATCH),--watch $(WATCH)) --runs $(if $(filter command line,$(origin RUNS)),$(RUNS),1) > $$out; \
	status=$$?; echo "Records saved in $$out"; exit $$status

# Join Order Benchmark: about 2 GB to download into .job/. Needs about 30 GB free in all.
job-data:
	@mkdir -p .job
	docker run --rm --user "$$(id -u):$$(id -g)" -e HOME=/tmp -v "$(CURDIR)/.job:/data" \
	    -v "$(CURDIR)/failure_lab/job_fetch.py:/fetch.py:ro" python:3.13-slim python -u /fetch.py /data

# Loads it and times its 113 queries once each, to size the experiment. Tries no index.
job-probe: up
	@test -f .job/complete || { echo 'run "make job-data" first'; exit 1; }
	docker compose exec -T -u root db rm -rf /tmp/job
	docker compose cp .job db:/tmp/job
	@mkdir -p paper/results
	@out=paper/results/job-probe-$$(date +%Y%m%d-%H%M%S).jsonl; \
	docker compose exec -T -u postgres db env PYTHONPATH=/opt/hybriddb HYBRIDDB_CODE=$(CODE) python3 -u -m hybriddb_lab.job > $$out; \
	status=$$?; docker compose exec -T -u root db rm -rf /tmp/job; echo "Records saved in $$out"; exit $$status

# The checks on the Join Order Benchmark, one candidate index at a time. About a day in all. `make job-stop` stops
# it and `make job` goes on where it was: finished candidates stay in the record file. Needs `make values-on`.
JOB_RECORDS = paper/results/job-frozen.jsonl
job: up
	@test -f .job/complete || { echo 'run "make job-data" first'; exit 1; }
	docker compose exec -T -u root db rm -rf /tmp/job /tmp/job-done.jsonl
	docker compose cp .job db:/tmp/job
	@mkdir -p paper/results && touch $(JOB_RECORDS)
	docker compose cp $(JOB_RECORDS) db:/tmp/job-done.jsonl
	@docker compose exec -T -u postgres db env PYTHONPATH=/opt/hybriddb HYBRIDDB_CODE=$(CODE) python3 -u -m hybriddb_lab.jobrun \
	    --done /tmp/job-done.jsonl $(JOB_FLAGS) $(foreach c,$(ONLY),--only $(c)) $(if $(WATCH),--watch $(WATCH)) >> $(JOB_RECORDS); \
	status=$$?; echo "Records saved in $(JOB_RECORDS)"; exit $$status

# The same run with the planner's statistics taken once and held. Its database is kept between sessions.
job-steady: JOB_RECORDS = paper/results/job-steady.jsonl
job-steady: JOB_FLAGS = --steady
job-steady: job

# Removes that database when the run is over.
job-steady-drop:
	docker compose exec -T -u postgres db dropdb --if-exists --force hybriddb_job_steady
	docker compose exec -T -u postgres db dropuser --if-exists lab_app_steady

# Runs ANALYZE again and again, with no index and no change to the data, and times the queries after each. About 45 min.
job-analyze: up
	@test -f .job/complete || { echo 'run "make job-data" first'; exit 1; }
	docker compose exec -T -u root db rm -rf /tmp/job
	docker compose cp .job db:/tmp/job
	@mkdir -p paper/results
	@out=paper/results/job-analyze-$$(date +%Y%m%d-%H%M%S).jsonl; \
	docker compose exec -T -u postgres db env PYTHONPATH=/opt/hybriddb HYBRIDDB_CODE=$(CODE) python3 -u -m hybriddb_lab.jobanalyze > $$out; \
	status=$$?; docker compose exec -T -u root db rm -rf /tmp/job; echo "Records saved in $$out"; exit $$status

# Stops a running `make job`. The database starts again at once.
job-stop:
	docker compose restart db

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
