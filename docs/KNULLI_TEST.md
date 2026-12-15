# KNULLI hardware test runbook · issue #7

One ordered session for validating the experimental KNULLI adapter on a stock handheld. It gathers steps from [agent/README.md](../agent/README.md) and adds stop points. The owner runs every command on the device or approves each one. Report only the redacted results listed in each step. Never record device identifiers, codes, pins, hostnames, addresses or game names.

Placeholders: `STATE` is the private state directory, `ROMS` is a disposable test ROM tree, `ORIGIN` is the trusted HTTPS origin and `PIN` is the proxy public key digest from trusted administrator records.

## 0 · Before the session

- Build the binaries from main with `sh scripts/build-agent.sh <new empty directory>`, copy `retroharbor-linux-arm64` and `SHA256SUMS` to a private executable location on the device, and run `sha256sum -c` against the matching line. Builds are unsigned previews.
- Use a disposable collection with small synthetic or owner-supplied test games, including one multi-disc set. Back up the gamelist and any test saves.
- Agree a time for each reboot. The agent never reboots the device.
- Server side needs nothing new. This adapter work changes no protocol, so the deployed release can stay as it is.

**Record:** the exact firmware build string and the agent commit.

## 1 · Old pairing state in RAM

The earlier Scarab test kept pairing state in temporary RAM. Before any reboot or new pairing, check whether that state directory still exists.

- **It exists and the device has not rebooted:** stop. Decide with the owner whether to finish disposable checks on it or retire it. Do not copy it to another location.
- **It is gone:** in Devices, revoke the lost enrollment. If games it installed are still on the card, keep them and use step 5b later.

**Record:** present or gone, and what was decided.

## 2 · Find persistent storage for state

```sh
./retroharbor-linux-arm64 -probe
./retroharbor-linux-arm64 -probe -state STATE
```

Run the first command with the frontend idle, and run it again with a game running. Then run the second command with each candidate directory you create (mode 0700, owned by the agent user). `Filesystems` shows what each location sits on. Rule out `exfat`, `vfat`, `ntfs`, `fuse`, `tmpfs` and `ramfs` for `STATE`. Do not reformat or repartition anything. If no candidate holds Unix permissions, stop and report it. That outcome is itself a result for #7.

```sh
./retroharbor-linux-arm64 -check-state -state STATE
```

**Record:** the `Frontend` value idle and while playing, the `Filesystems` values and the `-check-state` pass or fail.

## 3 · Prove state survives a reboot

```sh
./retroharbor-linux-arm64 -state STATE -test-persistence start
```

Keep the printed code off the device. Reboot normally, then run the same command with the code in place of `start`. Check that the location is not shared over the network.

**Record:** pass or fail. Stop on a failure.

## 4 · Pair

Generate a code in Devices, then run:

```sh
./retroharbor-linux-arm64 -adapter knulli -state STATE -roms ROMS -servers ORIGIN -pin "$PIN" -pair TestHandheld
```

Compare the full identifier on the device with the pending device before approving. Assign the test collection.

**Record:** pairing succeeded or failed, without the identifier.

## 5 · Install

a. **Fresh card:** stop the agent, then run `-check-install` with the same flags minus `-pair` and `-pin`. When it passes, run with `-once`, then `-check-menu`.
b. **Games left from step 1:** follow "Recover a KNULLI inventory" in agent/README.md. Use it only after confirming the owner, the complete assignment and the revision.

**Record:** the JSON counts from each check and whether Devices shows the revision as applied.

## 6 · Checklist

Do each item separately and note pass, fail or skipped:

1. Start a game, run `-once` and confirm the install is deferred.
2. Idle multi-disc install: the set appears in the menu after reload and launches.
3. Favorites and play history on unrelated games are unchanged afterward.
4. Interrupt a transfer (stop the agent or drop the network), then resume and confirm the game verifies without a full download again.
5. Revoke the device and confirm the next request is denied.
6. Before archiving, take checksums of a few unrelated files in `ROMS`. Remove games from the assignment, sync, and confirm only managed folders moved to `.removed-*` and the checksums match.

## 7 · Report

Post one comment on #7 with the firmware build, agent commit and the redacted results above. Keep main, released builds and verified deployments separate. Update agent/README.md for any observed behavior that differs from it.
