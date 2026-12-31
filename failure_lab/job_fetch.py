"""Fetches the Join Order Benchmark: its IMDb tables, schema and 113 queries. `make job-data` runs this in a
throwaway Python container.

Neither the data nor the queries are kept in this repository. The data is the copy of the benchmark's May 2013
IMDb snapshot that DuckDB publishes (IMDb allows non-commercial use); the schema and queries come from a fixed
commit, so that every run sends the same text. Every table's row count is checked."""
import io
import os
import shutil
import subprocess
import sys
import tarfile
import urllib.request

CONVERTER = "duckdb==2.0.1"
DATA = "https://github.com/duckdb/duckdb-data/releases/download/v1.0/job_{}.parquet"
QUERIES = ("https://github.com/gregrahn/join-order-benchmark/archive/"
           "a39603662e023e449cb2121997a5034df9e02ebf.tar.gz")
NEEDED_GB = 30             # the files, their copy inside the database's container, the database and its clone
ROWS = {
    "aka_name": 901343, "aka_title": 361472, "cast_info": 36244344, "char_name": 3140339, "comp_cast_type": 4,
    "company_name": 234997, "company_type": 4, "complete_cast": 135086, "info_type": 113, "keyword": 134170,
    "kind_type": 7, "link_type": 18, "movie_companies": 2609129, "movie_info": 14835720,
    "movie_info_idx": 1380035, "movie_keyword": 4523930, "movie_link": 29997, "name": 4167491,
    "person_info": 2963664, "role_type": 12, "title": 2528312,
}


def main(folder: str) -> None:
    done = os.path.join(folder, "complete")
    if os.path.exists(done):
        print(f"the benchmark is already in {folder}")
        return
    free = shutil.disk_usage(folder).free / 1e9
    if free < NEEDED_GB:
        sys.exit(f"{free:.0f} GB free; the benchmark needs about {NEEDED_GB} GB")
    subprocess.run([sys.executable, "-m", "pip", "install", "--quiet", "--user", CONVERTER], check=True)
    import site
    sys.path.append(site.getusersitepackages())
    import duckdb

    with urllib.request.urlopen(QUERIES, timeout=120) as response:
        with tarfile.open(fileobj=io.BytesIO(response.read()), mode="r:gz") as archive:
            for member in archive.getmembers():
                name = os.path.basename(member.name)
                if member.isfile() and name.endswith(".sql"):
                    with open(os.path.join(folder, name), "wb") as handle:
                        handle.write(archive.extractfile(member).read())

    for number, (table, expected) in enumerate(ROWS.items(), 1):
        print(f"table {number}/{len(ROWS)}  {table}", flush=True)
        parquet, csv = os.path.join(folder, f"{table}.parquet"), os.path.join(folder, f"{table}.csv")
        urllib.request.urlretrieve(DATA.format(table), parquet)
        converter = duckdb.connect()
        source = f"read_parquet('{parquet}')"
        # Some whole-number columns with gaps are stored as fractions, which would be written as 2011.0.
        floats = [c[0] for c in converter.execute(f"DESCRIBE SELECT * FROM {source}").fetchall() if c[1] == "DOUBLE"]
        for column in floats:
            if converter.execute(f"SELECT count(*) FROM {source} WHERE {column} <> floor({column})").fetchone()[0]:
                sys.exit(f"{table}.{column} holds fractions, expected whole numbers")
        whole = ", ".join(f"CAST({c} AS BIGINT) AS {c}" for c in floats)
        select = f"SELECT * {f'REPLACE ({whole})' if whole else ''} FROM {source}"
        converter.execute(f"COPY ({select}) TO '{csv}' (FORMAT csv, HEADER false)")
        rows = converter.execute(f"SELECT count(*) FROM {source}").fetchone()[0]
        converter.close()
        os.remove(parquet)
        if rows != expected:
            sys.exit(f"{table} has {rows} rows, expected {expected}")
    with open(done, "w") as handle:
        handle.write("ok")
    print(f"the Join Order Benchmark is in {folder}")


if __name__ == "__main__":
    main(sys.argv[1])
