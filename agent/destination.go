package main

import (
	"encoding/json"
	"errors"
	"io/fs"
	"os"
	"path"
	"path/filepath"
)

// Keep the local destination out of heartbeat and deployment reports.
func (a *agent) bindDestination(mode string, confirm bool) error {
	resolved, err := filepath.EvalSymlinks(a.roms.Name())
	if err != nil {
		return errors.New("cannot resolve ROM directory")
	}
	root, err := filepath.Abs(resolved)
	if err != nil {
		return errors.New("cannot identify ROM directory")
	}
	opened, err := a.roms.Stat(".")
	info, e := os.Stat(root)
	if err != nil || e != nil || !os.SameFile(opened, info) {
		return errors.New("ROM directory changed during startup")
	}
	key := checksum([]byte(mode + "\x00" + root))
	if a.identity.Destination != "" {
		if a.identity.Destination != key {
			return errors.New("paired ROM directory or adapter changed. Restore the original settings or pair a fresh state directory")
		}
		return nil
	}
	journal := filepath.Join(a.state, "inventory.json")
	if a.identity.Token == "" {
		if _, err := os.Lstat(journal); !errors.Is(err, fs.ErrNotExist) {
			return errors.New("existing inventory without identity. Use a fresh state directory")
		}
		if confirm {
			return errors.New("no existing identity to upgrade")
		}
		a.identity.Destination = key
		return nil
	}
	if !confirm {
		return errors.New("legacy identity. Verify the original ROM directory and adapter before using -confirm-original-root")
	}
	if err := a.verifyOriginalInventory(journal); err != nil {
		return err
	}
	a.identity.Destination = key
	return a.persist()
}

func (a *agent) verifyOriginalInventory(journal string) error {
	info, err := os.Lstat(journal)
	if errors.Is(err, fs.ErrNotExist) {
		return nil
	}
	if err != nil || !info.Mode().IsRegular() {
		return conflict
	}
	data, err := os.ReadFile(journal)
	if err != nil {
		return err
	}
	var managed inventory
	if json.Unmarshal(data, &managed) != nil || managed == nil {
		return conflict
	}
	for id, b := range managed {
		platform := path.Dir(b.Target)
		if !shaRE.MatchString(id) || !fs.ValidPath(b.Target) || path.Dir(platform) != "." || platform == "." || path.Base(b.Target) != "RetroHarbor-"+id || len(b.Files) == 0 {
			return conflict
		}
		fi, err := a.roms.Lstat(platform)
		if err != nil || !fi.IsDir() || a.check(b.Target, b) != nil {
			return conflict
		}
	}
	return nil
}
