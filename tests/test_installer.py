import json
import os
import subprocess
import time
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[1] / "agent" / "knulli" / "install.sh"
SERVER, PIN, CODE = "https://192.0.2.10:8443", "a" * 64, "0123456789ab"

# Stand-ins for KNULLI tools. Each records its arguments for assertions.
STUBS = {
    "dd": 'for a; do case "$a" in of=*) : >"${a#of=}" ;; esac; done',
    "mkfs.ext4": "",
    "e2fsck": "",
    "mount": 'sleep "${MOUNT_DELAY:-0}"; mkdir -p "$4" && echo "x $4 ext4 rw 0 0" >>"$RH_PROC_MOUNTS"',
    "umount": "",
    "knulli-services": "",
}

# A fake agent: pairs by writing an identity, otherwise idles like a daemon.
AGENT = """#!/bin/sh
echo "$*" >>"$RH_CALLS/agent"
all="$*"
state=""
while [ $# -gt 0 ]; do
  case "$1" in -state) state=$2; shift ;; -pin) pin=$2; shift ;; -pair) pair=1 ;; esac
  shift
done
if [ -n "${pair:-}" ]; then
  read -r code
  [ "$code" = "$EXPECTED_CODE" ] || exit 2
  [ -n "${FAIL_PAIRING:-}" ] && exit 1
  [ -e "$state/identity.json" ] && exit 3
  printf '{"Pin":"%s","ID":"0123456789abcdef0123456789abcdef"}' "$pin" >"$state/identity.json"
  exit 1
fi
case "$all" in *-check-state*) exit 0 ;; esac
exec sleep 30
"""


@pytest.fixture
def device(tmp_path):
    userdata = tmp_path / "userdata"
    for folder in ("roms", "system/services", "system/retroharbor"):
        (userdata / folder).mkdir(parents=True)
    stubs, calls = tmp_path / "bin", tmp_path / "calls"
    stubs.mkdir()
    calls.mkdir()
    for name, body in STUBS.items():
        path = stubs / name
        path.write_text(f'#!/bin/sh\necho "$*" >>"$RH_CALLS/{name}"\n{body}\n')
        path.chmod(0o755)
    env = {
        "PATH": f"{stubs}:{os.environ['PATH']}",
        "RH_USERDATA": str(userdata),
        "RH_MOUNT": str(tmp_path / "run" / "retroharbor"),
        "RH_RUNDIR": str(tmp_path / "run"),
        "RH_PROC_MOUNTS": str(tmp_path / "mounts"),
        "RH_LOG": str(tmp_path / "agent.log"),
        "RH_CALLS": str(calls),
        "EXPECTED_CODE": CODE,
    }
    (tmp_path / "mounts").touch()
    (tmp_path / "run").mkdir()

    def upload():
        incoming = userdata / "system" / "retroharbor" / ".incoming-agent"
        incoming.write_text(AGENT)

    def run(extra=None, *more):
        result = subprocess.run(
            ["sh", str(SCRIPT), SERVER, PIN, "Living Room", *more],
            input=CODE + "\n",
            capture_output=True,
            text=True,
            env={**env, **(extra or {})},
            timeout=30,
        )
        lines = result.stdout.splitlines()
        steps = [line.split(" ", 3)[1:] for line in lines if line.startswith("STEP ")]
        assert any(line == "DEVICE " + "0123456789abcdef" * 2 for line in lines) or (
            result.returncode != 0
        ), "a finished install reports its device"
        return result.returncode, steps

    yield userdata, calls, env, upload, run
    pidfile = tmp_path / "run" / "retroharbor-agent.pid"
    if pidfile.exists():
        subprocess.run(["kill", pidfile.read_text().strip()], check=False)


def test_installs_pairs_and_starts(device):
    userdata, calls, env, upload, run = device
    upload()
    code, steps = run()
    assert code == 0, steps
    assert [s[:2] for s in steps] == [
        ["check", "ok"],
        ["install", "ok"],
        ["storage", "ok"],
        ["pairing", "ok"],
        ["agent", "ok"],
    ]
    home = userdata / "system" / "retroharbor"
    assert (home / "state.img").exists() and not (home / ".incoming-agent").exists()
    state = Path(env["RH_MOUNT"]) / "state"
    assert state.stat().st_mode & 0o777 == 0o700
    assert json.loads((state / "identity.json").read_text())["ID"]
    services = userdata / "system" / "services"
    for name in ("retroharbor_state", "retroharbor_agent"):
        assert os.access(services / name, os.X_OK)
    enabled = (calls / "knulli-services").read_text().split("\n")
    assert enabled[:2] == ["enable retroharbor_state", "enable retroharbor_agent"]
    agent_calls = (calls / "agent").read_text()
    assert CODE not in agent_calls, "the code must not appear in arguments"
    assert "-server-identity -pair Living Room" in agent_calls
    assert f"-servers {SERVER}" in agent_calls.splitlines()[-1]
    assert "-bios" not in (services / "retroharbor_agent").read_text(), "no BIOS folder"
    assert (
        "-adapter knulli -fill-after-sync "
        in (services / "retroharbor_agent").read_text()
    )
    assert set(os.listdir(userdata / "roms")) == set(), "ROMs untouched"


def test_installs_on_a_fresh_card_without_a_services_folder(device):
    userdata, calls, _, upload, run = device
    services = userdata / "system" / "services"
    services.rmdir()
    upload()
    code, steps = run()
    assert code == 0, steps
    for name in ("retroharbor_state", "retroharbor_agent"):
        assert os.access(services / name, os.X_OK)
    assert len((calls / "mount").read_text().splitlines()) == 1


@pytest.mark.parametrize(
    "blocked,step,reason",
    [
        ("", "storage", "Could not create the services folder"),
        ("retroharbor_state", "storage", "Could not add the storage service"),
        ("retroharbor_agent", "agent", "Could not add the agent service"),
    ],
)
def test_a_service_that_cannot_be_written_is_explained(device, blocked, step, reason):
    userdata, _, _, upload, run = device
    services = userdata / "system" / "services"
    if blocked:
        (services / blocked).mkdir()
    else:
        services.rmdir()
        services.touch()
    upload()
    code, steps = run()
    assert code != 0 and steps[-1] == [step, "fail", reason]


def test_installs_firmware_only_into_the_bios_folder(device):
    userdata, calls, _, upload, run = device
    (userdata / "bios").mkdir()
    upload()
    code, steps = run()
    assert code == 0, steps
    service = (userdata / "system" / "services" / "retroharbor_agent").read_text()
    assert f'-servers "{SERVER}" -bios {userdata / "bios"} ' in service
    assert os.listdir(userdata / "bios") == [], "the installer copies no firmware"


def test_rerun_keeps_identity_and_image(device):
    userdata, calls, _, upload, run = device
    upload()
    assert run()[0] == 0
    dd_calls = (calls / "dd").read_text()
    upload()
    code, steps = run()
    assert code == 0
    assert steps[3] == ["pairing", "ok", "Already paired"]
    assert (calls / "dd").read_text() == dd_calls, "existing image reused"


def test_pairs_again_for_another_server(device):
    _, calls, env, upload, run = device
    state = Path(env["RH_MOUNT"]) / "state"
    state.mkdir(parents=True)
    old = '{"Pin":"' + "b" * 64 + '","ID":"' + "f" * 32 + '"}'
    (state / "identity.json").write_text(old)
    upload()
    code, steps = run()
    assert code == 0 and steps[3] == ["pairing", "ok", ""]
    assert json.loads((state / "identity.json").read_text())["Pin"] == PIN
    kept = [p for p in state.iterdir() if p.name.startswith("identity.json.")]
    assert [p.read_text() for p in kept] == [old], "previous pairing kept aside"
    assert "-server-identity -pair" in (calls / "agent").read_text()


def test_fresh_pairs_again_and_restarts_the_agent(device):
    _, calls, env, upload, run = device
    upload()
    assert run()[0] == 0
    pidfile = Path(env["RH_RUNDIR"]) / "retroharbor-agent.pid"
    first = pidfile.read_text()
    upload()
    code, steps = run(None, "fresh")
    assert code == 0 and steps[3] == ["pairing", "ok", ""]
    state = Path(env["RH_MOUNT"]) / "state"
    assert [p for p in state.iterdir() if p.name.startswith("identity.json.")]
    assert (calls / "agent").read_text().count("-pair") == 2
    assert pidfile.read_text() != first, "the running agent was replaced"
    try:
        os.kill(int(first), 0)
        time.sleep(0.5)
        os.kill(int(first), 0)
        raise AssertionError("the old agent is still running")
    except ProcessLookupError:
        pass


def test_boot_mounts_state_once(device):
    userdata, calls, env, upload, run = device
    upload()
    assert run()[0] == 0
    services = userdata / "system" / "services"
    for name in ("retroharbor_agent", "retroharbor_state"):
        subprocess.run([str(services / name), "stop"], env=env, check=True)
    Path(env["RH_PROC_MOUNTS"]).write_text("")
    (calls / "mount").write_text("")
    (calls / "agent").write_text("")
    # KNULLI starts enabled services in parallel. The agent starts first and
    # the mount is slow, so the agent has to wait for it.
    slow = {**env, "MOUNT_DELAY": "1"}
    agent = subprocess.Popen([str(services / "retroharbor_agent"), "start"], env=slow)
    time.sleep(0.3)
    assert not (calls / "agent").read_text(), "the agent waits for its state"
    state = subprocess.Popen([str(services / "retroharbor_state"), "start"], env=slow)
    assert [p.wait(timeout=30) for p in (agent, state)] == [0, 0]
    assert len((calls / "mount").read_text().splitlines()) == 1
    for _ in range(50):
        if (calls / "agent").read_text():
            break
        time.sleep(0.1)
    assert "-servers" in (calls / "agent").read_text(), "the agent started"


def test_stops_with_a_reason(device):
    userdata, _, _, upload, run = device
    code, steps = run()
    assert code == 1 and steps[-1][:2] == ["install", "fail"]
    upload()
    code, steps = run({"FAIL_PAIRING": "1"})
    assert code == 1 and steps[-1][:2] == ["pairing", "fail"]
    assert not (userdata / "system" / "services" / "retroharbor_agent").exists()
    (userdata / "roms").rmdir()
    code, steps = run()
    assert code == 1 and steps == [["check", "fail", "No KNULLI ROM folder found"]]


def test_agent_service_stops_cleanly(device):
    userdata, _, env, upload, run = device
    upload()
    assert run()[0] == 0
    service = userdata / "system" / "services" / "retroharbor_agent"
    pidfile = Path(env["RH_RUNDIR"]) / "retroharbor-agent.pid"
    pid = int(pidfile.read_text())
    os.kill(pid, 0)
    subprocess.run([str(service), "stop"], env=env, check=True)
    assert not pidfile.exists()
    for _ in range(50):
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return
        time.sleep(0.05)
    raise AssertionError("agent still running")
