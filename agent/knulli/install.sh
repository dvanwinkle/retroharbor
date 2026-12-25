#!/bin/sh
# Install the RetroHarbor agent on a KNULLI handheld (decision 028).
# Run as root: install.sh SERVER PIN NAME [fresh], with the pairing code on
# stdin. "fresh" pairs again even if already paired, as after a revoke.
# Expects the agent binary uploaded beside it as .incoming-agent. Prints one
# "STEP <name> ok|fail <reason>" line per step and stops at the first failure.
# Never touches ROMs or saves and never reboots.
set -u
SERVER=$1 PIN=$2 NAME=$3 FRESH=${4:-}
USERDATA=${RH_USERDATA:-/userdata}
# Firmware goes only where KNULLI keeps it; the agent checks KNULLI's own list.
BIOS_ARG=
[ -d "$USERDATA/bios" ] && BIOS_ARG=" -bios $USERDATA/bios"
MOUNT=${RH_MOUNT:-/run/retroharbor}
RUNDIR=${RH_RUNDIR:-/run}
MOUNTS=${RH_PROC_MOUNTS:-/proc/mounts}
LOG=${RH_LOG:-/var/log/retroharbor-agent.log}
HOME_DIR=$USERDATA/system/retroharbor
SERVICES=$USERDATA/system/services
STATE=$MOUNT/state
IMAGE=$HOME_DIR/state.img
AGENT=$HOME_DIR/retroharbor-linux-arm64

step() { printf 'STEP %s %s %s\n' "$1" "$2" "$3"; }
fail() {
	step "$1" fail "$2"
	exit 1
}

read -r CODE || fail check "Missing pairing code"

[ -d "$USERDATA/roms" ] || fail check "No KNULLI ROM folder found"
for tool in mkfs.ext4 e2fsck mount knulli-services; do
	command -v "$tool" >/dev/null || fail check "Missing $tool on the handheld"
done
free_kb=$(df -Pk "$USERDATA" | awk 'NR==2 {print $4}')
[ "${free_kb:-0}" -ge 131072 ] || fail check "Free at least 128 MiB on the card"
step check ok ""

[ -f "$HOME_DIR/.incoming-agent" ] || fail install "The agent upload is missing"
[ -x "$SERVICES/retroharbor_agent" ] && "$SERVICES/retroharbor_agent" stop >/dev/null 2>&1
chmod 700 "$HOME_DIR/.incoming-agent" && mv -f "$HOME_DIR/.incoming-agent" "$AGENT" ||
	fail install "Could not place the agent"
step install ok ""

# exFAT cannot keep 0700 and / is RAM, so state lives in an ext4 image on the card.
if [ ! -f "$IMAGE" ]; then
	dd if=/dev/zero of="$IMAGE.partial" bs=1M count=64 2>/dev/null &&
		mkfs.ext4 -q -F -m 0 -L rhstate "$IMAGE.partial" &&
		mv "$IMAGE.partial" "$IMAGE" || fail storage "Could not create the state image"
fi
# A fresh card may not have this folder yet.
mkdir -p "$SERVICES" 2>/dev/null || fail storage "Could not create the services folder"
cat >"$SERVICES/retroharbor_state" <<SERVICE || fail storage "Could not add the storage service"
#!/bin/sh
# Mount the ext4 image that holds RetroHarbor agent state.
IMAGE="$IMAGE"
MOUNT="$MOUNT"
mounted() { grep -q " \$MOUNT ext4 " "$MOUNTS"; }
case "\$1" in
start)
	mounted && exit 0
	mkdir -p "\$MOUNT" && chmod 700 "\$MOUNT"
	e2fsck -p "\$IMAGE" >/dev/null 2>&1
	if [ \$? -ge 4 ]; then
		echo "RetroHarbor state image needs manual repair"
		exit 1
	fi
	mount -o loop,nosuid,nodev,noexec "\$IMAGE" "\$MOUNT"
	;;
stop) mounted && sync && umount "\$MOUNT" ;;
status) mounted && echo "RetroHarbor state mounted" || echo "RetroHarbor state not mounted" ;;
esac
SERVICE
chmod 755 "$SERVICES/retroharbor_state"
knulli-services enable retroharbor_state >/dev/null 2>&1
"$SERVICES/retroharbor_state" start >/dev/null 2>&1 || fail storage "Could not mount the state image"
mkdir -p "$STATE" && chmod 700 "$MOUNT" "$STATE" || fail storage "Could not create private state"
"$AGENT" -check-state -state "$STATE" >/dev/null 2>&1 || fail storage "State permissions check failed"
step storage ok ""

paired() { grep -q '"ID":"[0-9a-f]' "$STATE/identity.json" 2>/dev/null; }
ours() { grep -q "\"Pin\":\"$PIN\"" "$STATE/identity.json" 2>/dev/null; }
if paired && ours && [ "$FRESH" != fresh ]; then
	step pairing ok "Already paired"
else
	# An identity for another server, a revoked or an unfinished one is kept aside.
	if [ -e "$STATE/identity.json" ]; then
		mv "$STATE/identity.json" "$STATE/identity.json.$(date +%s)" ||
			fail pairing "Could not set aside the previous pairing"
	fi
	# The code travels on stdin so it never appears in a process listing. The
	# single pass fails while the device awaits approval, which is expected.
	printf '%s\n' "$CODE" | "$AGENT" -adapter knulli -state "$STATE" -roms "$USERDATA/roms" \
		-servers "$SERVER" -pin "$PIN" -server-identity -pair "$NAME" -once >"$HOME_DIR/pairing.log" 2>&1
	paired || fail pairing "Pairing failed. See $HOME_DIR/pairing.log"
	step pairing ok ""
fi
# Tells the server which device record this handheld holds.
printf 'DEVICE %s\n' "$(sed -n 's/.*"ID":"\([0-9a-f]*\)".*/\1/p' "$STATE/identity.json")"

cat >"$SERVICES/retroharbor_agent" <<SERVICE || fail agent "Could not add the agent service"
#!/bin/sh
# Run the RetroHarbor agent once its private state is mounted.
PIDFILE="$RUNDIR/retroharbor-agent.pid"
running() { [ -f "\$PIDFILE" ] && kill -0 "\$(cat "\$PIDFILE")" 2>/dev/null; }
case "\$1" in
start)
	# Boot starts services in parallel. Only retroharbor_state mounts the
	# image, because a second mount of it corrupts it, so wait for that.
	tries=0
	until grep -q " $MOUNT ext4 " "$MOUNTS"; do
		tries=\$((tries + 1))
		[ \$tries -lt 60 ] || exit 1
		sleep 1
	done
	running && exit 0
	nohup "$AGENT" -adapter knulli -fill-after-sync -state "$STATE" -roms "$USERDATA/roms" -servers "$SERVER"$BIOS_ARG >>"$LOG" 2>&1 &
	echo \$! >"\$PIDFILE"
	;;
stop)
	running && kill "\$(cat "\$PIDFILE")"
	rm -f "\$PIDFILE"
	;;
status) running && echo "RetroHarbor agent running" || echo "RetroHarbor agent stopped" ;;
esac
SERVICE
chmod 755 "$SERVICES/retroharbor_agent"
knulli-services enable retroharbor_agent >/dev/null 2>&1
# Restart so a running agent picks up the new binary and pairing.
"$SERVICES/retroharbor_agent" stop >/dev/null 2>&1
"$SERVICES/retroharbor_agent" start >/dev/null 2>&1 || fail agent "Could not start the agent"
step agent ok ""
