"""A/B benchmark of two monitor_server binaries on a Red Pitaya.

Usage, from the root of the repository:

    python pyrpl/monitor_server/benchmark_monitor_server.py rp-xxxxxx.local

By default it compares the monitor_server_0.95 of the git reference
``fpga-profiles`` (old) with the one of this checkout (new). The binaries are
swapped on the board between rounds, so that both are measured under the same
network conditions. The packaged (new) binary is installed again at the end.

Rows:
    client read/write  one register through MonitorClient: network + server
    scope read         16384 words in one request (large transfer)
    attribute read/write  rp.hk.led, as conftest measures it: adds the PyRPL
                       attribute machinery (signals, config autosave)
"""

import argparse
import statistics
import subprocess
import sys
import tempfile
from pathlib import Path
from time import perf_counter

REPOSITORY = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPOSITORY))

from pyrpl.redpitaya import RedPitaya  # noqa: E402

PACKAGED = REPOSITORY / "pyrpl" / "monitor_server" / "monitor_server_0.95"
LED_REGISTER = 0x40000030
SCOPE_BUFFER = 0x40110000


def binary_from_git(reference, destination):
    data = subprocess.run(
        [
            "git",
            "-C",
            str(REPOSITORY),
            "show",
            f"{reference}:pyrpl/monitor_server/monitor_server_0.95",
        ],
        check=True,
        capture_output=True,
    ).stdout
    destination.write_bytes(data)
    return destination


def install(rp, binary):
    """Replaces the monitor_server on the board and reconnects."""
    path = rp.parameters["serverdirname"] + rp.parameters["monitor_server_name"]
    rp.end()
    rp.ssh.ask("rw")
    rp.put_file(str(binary), path)
    rp.ssh.ask(f"chmod 755 {path}")
    rp.ssh.ask("ro")
    rp.start()


def timed(function, n):
    function()  # warm up
    durations = []
    for _ in range(n):
        t0 = perf_counter()
        function()
        durations.append(perf_counter() - t0)
    return durations


def measure(rp, n):
    client = rp.client

    def set_led():
        rp.hk.led = 0

    return {
        "client read": timed(lambda: client.reads(LED_REGISTER, 1), n),
        "client write": timed(lambda: client.writes(LED_REGISTER, [0]), n),
        "scope read 16k": timed(lambda: client.reads(SCOPE_BUFFER, 16384), max(n // 20, 5)),
        "attribute read": timed(lambda: rp.hk.led, n),
        "attribute write": timed(set_led, n),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("hostname")
    parser.add_argument("--user", default="root")
    parser.add_argument("--password", default="root")
    parser.add_argument("--old", type=Path, help="old binary (default: from --old-ref)")
    parser.add_argument(
        "--old-ref", default="fpga-profiles", help="git reference of the old binary"
    )
    parser.add_argument("--new", type=Path, default=PACKAGED, help="new binary")
    parser.add_argument("-n", type=int, default=500, help="repetitions per measurement")
    parser.add_argument("--rounds", type=int, default=2)
    args = parser.parse_args()

    with tempfile.TemporaryDirectory() as tmp:
        old = args.old or binary_from_git(args.old_ref, Path(tmp) / "monitor_server_old")
        binaries = {"old": old, "new": args.new}
        rp = RedPitaya(
            config=None, hostname=args.hostname, user=args.user, password=args.password, gui=False
        )
        results = {label: {} for label in binaries}
        try:
            for round_number in range(args.rounds):
                for label, binary in binaries.items():
                    print(f"round {round_number + 1}/{args.rounds}: {label} server ({binary})")
                    install(rp, binary)
                    for name, durations in measure(rp, args.n).items():
                        results[label].setdefault(name, []).extend(durations)
        finally:
            install(rp, PACKAGED)
            rp.end_all()

    print()
    print(f"{'median / p90 in ms':<18}" + "".join(f"{label:>22}" for label in binaries))
    for name in results["old"]:
        row = f"{name:<18}"
        for label in binaries:
            durations = sorted(results[label][name])
            median = statistics.median(durations) * 1e3
            p90 = durations[int(0.9 * (len(durations) - 1))] * 1e3
            row += f"{median:>13.3f} / {p90:>6.3f}"
        print(row)


if __name__ == "__main__":
    main()
