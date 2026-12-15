package main

import (
	"errors"
	"io/fs"
	"path"
	"strings"
)

type saveBinding struct{ game, name string }

func parseSaveBinding(value string) (saveBinding, error) {
	game, name, ok := strings.Cut(value, "=")
	if !ok || !shaRE.MatchString(game) || !saveName.MatchString(name) {
		return saveBinding{}, errors.New("expected a managed game ID and supported save filename")
	}
	return saveBinding{game, name}, nil
}

func stem(name string) string { return strings.TrimSuffix(name, path.Ext(name)) }

// A flat save filename is not an ownership record. Require an operator binding
// and a unique managed stem on that platform before reading any selected save.
func (a *agent) captureNative(inv inventory, q *saveQueue, file string) error {
	sources := map[string]saveBinding{}
	for _, binding := range a.nativeSaves {
		b, ok := inv[binding.game]
		if !ok {
			continue
		}
		sys := path.Dir(b.Target)
		if !systemName.MatchString(sys) || len(b.Files) != 1 {
			return conflict
		}
		for rel := range b.Files {
			if stem(path.Base(rel)) != stem(binding.name) {
				return conflict
			}
		}
		for id, other := range inv {
			if id == binding.game || !strings.EqualFold(path.Dir(other.Target), sys) {
				continue
			}
			for rel := range other.Files {
				if strings.EqualFold(stem(path.Base(rel)), stem(binding.name)) {
					return conflict
				}
			}
		}
		source := path.Join(sys, binding.name)
		for prior := range sources {
			if strings.EqualFold(prior, source) {
				return conflict
			}
		}
		sources[source] = binding
	}
	for source, binding := range sources {
		// Inventory entries are also written before a download finishes.
		b := inv[binding.game]
		system, err := a.roms.Lstat(path.Dir(b.Target))
		if err != nil || !system.IsDir() {
			return conflict
		}
		target, err := a.roms.Lstat(b.Target)
		if errors.Is(err, fs.ErrNotExist) {
			continue
		}
		if err != nil || !target.IsDir() {
			return conflict
		}
		platform, err := a.saves.Lstat(path.Dir(source))
		if errors.Is(err, fs.ErrNotExist) {
			continue
		}
		if err != nil || !platform.IsDir() {
			return conflict
		}
		info, err := a.saves.Lstat(source)
		if errors.Is(err, fs.ErrNotExist) {
			continue
		}
		if err != nil || !info.Mode().IsRegular() {
			return conflict
		}
		if err := a.adapter.idle(); err != nil {
			return err
		}
		if err := a.queueSave(q, file, binding.game, binding.name, source, binding.game+"/"+source); err != nil {
			return err
		}
	}
	return nil
}
