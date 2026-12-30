"""Makes the TPC-H tables and fetches its queries. `make tpch-data` runs this in a throwaway Python container.

Neither the data nor the queries are kept in this repository. The queries come from DuckDB's repository, at a
fixed commit, so that every run sends the same text."""
import os
import shutil
import site
import subprocess
import sys
import urllib.request

GENERATOR = "tpchgen-cli==4.0.0"
QUERIES = ("https://raw.githubusercontent.com/duckdb/duckdb/dcb7f0c7bbab3f71f5e589a5cc7b2313efc31695/"
           "extension/tpch/dbgen/queries/q{:02d}.sql")


def main(folder: str, scale: str) -> None:
    subprocess.run([sys.executable, "-m", "pip", "install", "--quiet", "--user", GENERATOR], check=True)
    tool = shutil.which("tpchgen-cli", path=f"{site.getuserbase()}/bin{os.pathsep}{os.environ.get('PATH', '')}")
    subprocess.run([tool, "tbl", "-s", scale, "--output-dir", folder], check=True)
    for number in range(1, 23):
        with urllib.request.urlopen(QUERIES.format(number), timeout=60) as response:
            text = response.read()
        with open(f"{folder}/q{number:02d}.sql", "wb") as handle:
            handle.write(text)
    with open(f"{folder}/scale", "w") as handle:
        handle.write(scale)
    print(f"TPC-H at scale {scale} is in {folder}")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
