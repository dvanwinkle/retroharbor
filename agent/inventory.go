package main

import (
	"encoding/json"
	"io"
	"os"
	"path"
	"strings"
	"syscall"
)

// Validate every entry before acting on any of them. Removed games no longer
// have a server manifest entry to constrain their archive destination.
func readInventory(name string) (inventory, error) {
	info, err := os.Lstat(name)
	if err != nil {
		return nil, err
	}
	if !info.Mode().IsRegular() {
		return nil, conflict
	}
	file, err := os.OpenFile(name, os.O_RDONLY|syscall.O_NOFOLLOW|syscall.O_NONBLOCK, 0)
	if err != nil {
		return nil, conflict
	}
	defer file.Close()
	opened, err := file.Stat()
	if err != nil || !os.SameFile(info, opened) {
		return nil, conflict
	}
	raw, err := io.ReadAll(file)
	var inv inventory
	if err != nil || json.Unmarshal(raw, &inv) != nil || inv == nil {
		return nil, conflict
	}
	stages := map[string]bool{}
	for id, b := range inv {
		if len(b.Files) == 0 || stages[b.Stage] {
			return nil, conflict
		}
		stages[b.Stage] = true
		for key, f := range b.Files {
			system, rel, err := artifactPath(f)
			if err == nil && b.Target != path.Join(system, "RetroHarbor-"+id) {
				system = knulliFolder(system)
			}
			if err != nil || f.Game != id || key != rel || b.Target != path.Join(system, "RetroHarbor-"+id) {
				return nil, conflict
			}
			token, ok := strings.CutPrefix(b.Stage, system+"/.partial-")
			if !ok || !shaRE.MatchString(token) {
				return nil, conflict
			}
		}
	}
	return inv, nil
}
