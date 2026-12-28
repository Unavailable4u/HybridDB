# PostgreSQL with the HybridDB agent inside: one image, one container.
FROM postgres:18

RUN apt-get update \
 && apt-get install -y --no-install-recommends ca-certificates python3 python3-psycopg tini \
 && rm -rf /var/lib/apt/lists/* \
 && useradd --system --no-create-home hybriddb_agent

COPY extension/ /usr/share/postgresql/${PG_MAJOR}/extension/
COPY agent/hybriddb_agent /opt/hybriddb/hybriddb_agent
COPY agent/hybriddb_rehearser /opt/hybriddb/hybriddb_rehearser
COPY agent/hybriddb_applier /opt/hybriddb/hybriddb_applier
COPY failure_lab/hybriddb_lab /opt/hybriddb/hybriddb_lab
COPY docker/entrypoint.sh /usr/local/bin/hybriddb-entrypoint.sh
COPY docker/init/ /docker-entrypoint-initdb.d/
RUN chmod 755 /usr/local/bin/hybriddb-entrypoint.sh

# Local logins must match the operating system user, so the agent cannot log in as anyone else.
ENV POSTGRES_INITDB_ARGS="--auth-local=peer"

ENTRYPOINT ["/usr/bin/tini", "--", "/usr/local/bin/hybriddb-entrypoint.sh"]
CMD ["postgres", "-c", "shared_preload_libraries=pg_stat_statements"]
