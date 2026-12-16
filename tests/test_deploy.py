from pathlib import Path

STACK = Path(__file__).parents[1] / "deploy" / "portainer.swarm.yaml"


def test_swarm_stack_keeps_handheld_setup_off_by_default():
    # The image turns the device listener on; in Swarm the container address
    # is unreachable from handhelds, so the stack must opt in explicitly.
    lines = [line.strip() for line in STACK.read_text().splitlines()]
    assert 'DEVICE_PORT: "${RETROHARBOR_DEVICE_PORT:-}"' in lines
    assert 'DEVICE_URL: "${RETROHARBOR_DEVICE_URL:-}"' in lines


def test_swarm_stack_publishes_the_device_port_on_its_node_only():
    text = STACK.read_text()
    assert "target: 8443\n        published: 8443" in text
    assert "mode: host" in text
