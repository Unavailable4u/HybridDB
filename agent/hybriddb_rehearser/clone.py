"""A throwaway physical copy of the running database, reachable only through a private socket."""
import contextlib
import glob
import os
import shutil
import subprocess
import tempfile

PORT = 5499


def _base() -> str:
    return os.environ.get("HYBRIDDB_REHEARSAL_DIR") or "/var/lib/postgresql"


def remove_leftovers() -> None:
    """A copy holds all the data, so one left by a killed run must not stay on disk."""
    for data in glob.glob(os.path.join(_base(), "rehearsal-*")):
        subprocess.run(["pg_ctl", "-D", data, "-m", "immediate", "-w", "stop"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        shutil.rmtree(data, ignore_errors=True)


@contextlib.contextmanager
def clone(cluster_bytes: int):
    """Yields the socket directory of the copy. Everything is deleted afterwards."""
    base = _base()
    needed = int(cluster_bytes * 1.5) + 512 * 1024 * 1024
    free = shutil.disk_usage(base).free
    if free < needed:
        raise RuntimeError(f"not enough disk for a copy: {free >> 20} MB free, {needed >> 20} MB wanted")

    data = tempfile.mkdtemp(prefix="rehearsal-", dir=base)
    sockets = tempfile.mkdtemp(prefix="hybriddb-sock-")   # mode 0700: only this user can enter
    log = os.path.join(sockets, "clone.log")
    started = False
    try:
        subprocess.run(["pg_basebackup", "-D", data, "-h", "/var/run/postgresql", "--checkpoint=fast"], check=True)
        # Logins as any role are needed so each query runs with its owner's rights, not a superuser's.
        with open(os.path.join(data, "pg_hba.conf"), "w") as hba:
            hba.write("local all all trust\n")
        options = " ".join([
            f"-c port={PORT}", "-c listen_addresses=''", f"-c unix_socket_directories={sockets}",
            "-c archive_mode=off", "-c autovacuum=off", "-c max_logical_replication_workers=0",
            "-c shared_preload_libraries=pg_stat_statements", "-c logging_collector=off",
            "-c log_min_duration_sample=-1",
        ])
        result = subprocess.run(["pg_ctl", "-D", data, "-l", log, "-o", options, "-w", "-t", "120", "start"],
                                stdout=subprocess.DEVNULL)
        if result.returncode:
            with open(log) as handle:
                raise RuntimeError("the copy did not start:\n" + handle.read()[-2000:])
        started = True
        yield sockets
    finally:
        if started:
            subprocess.run(["pg_ctl", "-D", data, "-m", "immediate", "-w", "stop"], stdout=subprocess.DEVNULL)
        shutil.rmtree(data, ignore_errors=True)
        shutil.rmtree(sockets, ignore_errors=True)
