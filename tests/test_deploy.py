from pathlib import Path

STACK = Path(__file__).parents[1] / "deploy" / "portainer.swarm.yaml"


def test_swarm_stack_keeps_handheld_setup_off_by_default():
    # The image turns the device listener on; in Swarm the container address
    # is unreachable from handhelds, so the stack must opt in explicitly.
    lines = [line.strip() for line in STACK.read_text().splitlines()]
    assert 'DEVICE_PORT: "${RETROHARBOR_DEVICE_PORT:-}"' in lines
    assert 'DEVICE_URL: "${RETROHARBOR_DEVICE_URL:-}"' in lines
    assert 'IGDB_CLIENT_ID: "${RETROHARBOR_IGDB_CLIENT_ID:-}"' in lines


def test_swarm_stack_publishes_no_host_ports():
    # A LAN proxy owns host port 8443; a second publisher blocks the app task.
    assert "ports:" not in STACK.read_text()


def test_swarm_stack_keeps_the_library_read_only_by_default():
    # Only an explicit opt-in lets the inbox write to the owner's library.
    assert ":/library:${RETROHARBOR_LIBRARY_MODE:-ro}" in STACK.read_text()
