package main

import (
	"encoding/json"
	"errors"
	"io/fs"
	"os"
	"path"
	"slices"
)

var errAssignment = errors.New("recovery requires the same nonempty assignment and revision throughout verification")

// Explicit local recovery after a lost journal. Never infer ownership during
// normal sync or replace even an empty inventory. Only private state changes.
func (a *agent) recoverInventory(revision int64) (int, error) {
	k, ok := a.adapter.(knulli)
	if !ok || revision <= 0 {
		return 0, errAssignment
	}
	state, err := os.OpenRoot(a.state)
	if err != nil {
		return 0, err
	}
	defer state.Close()
	if _, err = state.Lstat("inventory.json"); !errors.Is(err, fs.ErrNotExist) {
		return 0, errors.New("inventory already exists or cannot be inspected")
	}
	if err = k.idle(); err != nil {
		return 0, err
	}
	var m manifest
	if err = a.call("manifest", nil, &m); err != nil {
		return 0, err
	}
	if m.Revision != revision || len(m.Files) == 0 {
		return 0, errAssignment
	}
	desired, err := a.bundles(m)
	if err != nil {
		return 0, err
	}
	for _, b := range desired {
		sys := path.Dir(b.Target)
		if !systemName.MatchString(sys) {
			return 0, errPlatform
		}
		info, err := a.roms.Lstat(sys)
		if err != nil || !info.IsDir() {
			return 0, errPlatform
		}
		if err = k.idle(); err != nil {
			return 0, err
		}
		if a.check(b.Target, b) != nil {
			return 0, conflict
		}
	}
	var latest manifest
	if err = a.call("manifest", nil, &latest); err != nil {
		return 0, err
	}
	if latest.Revision != revision || !slices.Equal(m.Files, latest.Files) {
		return 0, errAssignment
	}
	data, err := json.Marshal(desired)
	if err != nil {
		return 0, err
	}
	if err = k.idle(); err != nil {
		return 0, err
	}
	if err = publishCopy(state, "inventory.json", data, checksum(data)); err != nil {
		return 0, err
	}
	return len(desired), nil
}
