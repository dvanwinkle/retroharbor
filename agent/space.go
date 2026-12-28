package main

import (
	"errors"
	"io/fs"
	"log"
	"path"
	"path/filepath"
	"regexp"
	"syscall"
	"time"
)

// Folders only this agent makes: games it hid and downloads it left behind.
var leftoverRE = regexp.MustCompile(`^\.(removed|partial)-[0-9a-f]{64}$`)

var errForeign = errors.New("a removed game's folder holds something that is not a plain file")

// How long a measurement counts when nothing here changed it.
const measureEvery = time.Hour

// leftovers finds the folders that no assigned game uses any more. A download
// still in the inventory may continue, so it is not one of them.
func (a *agent) leftovers() ([]string, error) {
	kept := map[string]bool{}
	managed, err := readInventory(filepath.Join(a.state, "inventory.json"))
	known := err == nil
	if err != nil && !errors.Is(err, fs.ErrNotExist) {
		return nil, err
	}
	for _, b := range managed {
		kept[b.Stage] = true
	}
	systems, err := fs.ReadDir(a.roms.FS(), ".")
	if err != nil {
		return nil, err
	}
	found := []string{}
	for _, system := range systems {
		if !system.IsDir() || system.Name()[0] == '.' {
			continue
		}
		entries, err := fs.ReadDir(a.roms.FS(), system.Name())
		if err != nil {
			return nil, err
		}
		for _, e := range entries {
			match := leftoverRE.FindStringSubmatch(e.Name())
			if match == nil || !e.IsDir() {
				continue
			}
			// Without an inventory a download could still be wanted.
			dir := path.Join(system.Name(), e.Name())
			if match[1] == "partial" && (!known || kept[dir]) {
				continue
			}
			found = append(found, dir)
		}
	}
	return found, nil
}

// size adds up a leftover folder and refuses one with anything but plain files.
func (a *agent) size(dir string) (uint64, error) {
	var total uint64
	err := fs.WalkDir(a.roms.FS(), dir, func(_ string, d fs.DirEntry, err error) error {
		if err != nil || d.IsDir() {
			return err
		}
		info, err := d.Info()
		if err != nil {
			return err
		}
		if !info.Mode().IsRegular() || info.Sys().(*syscall.Stat_t).Nlink != 1 {
			return errForeign
		}
		total += uint64(info.Size())
		return nil
	})
	return total, err
}

// measure updates what could be freed, for the next heartbeat.
func (a *agent) measure(now time.Time) {
	if a.removed != nil && now.Before(a.measured.Add(measureEvery)) && !now.Before(a.measured) {
		return
	}
	a.removed = nil
	dirs, err := a.leftovers()
	if err != nil {
		return
	}
	var total uint64
	for _, dir := range dirs {
		n, err := a.size(dir)
		if errors.Is(err, errForeign) {
			continue // it can't be freed either
		}
		if err != nil {
			return
		}
		total += n
	}
	a.removed, a.measured = &total, now
}

// free deletes the leftovers after the owner asked for it. A busy handheld
// tries again at a later poll; anything else is reported once.
func (a *agent) free(request int64) error {
	dirs, err := a.leftovers()
	for _, dir := range dirs {
		if _, e := a.size(dir); e != nil {
			err = errors.Join(err, e)
			continue
		}
		if e := a.adapter.idle(); e != nil {
			a.removed = nil
			return e
		}
		if e := a.roms.RemoveAll(dir); e != nil {
			err = errors.Join(err, e)
		}
	}
	a.removed = nil
	done := map[string]any{"cleaned": request}
	if err != nil {
		log.Print("Could not free all space: ", err)
		done["cleanup_error"] = "Some removed games could not be deleted from the card."
	}
	_, err = a.ping(done)
	return err
}

// discard deletes what was downloaded of a game that is no longer assigned.
// Only its own files go, so a folder with anything else in it stays.
func (a *agent) discard(b bundle) error {
	info, err := a.roms.Lstat(b.Stage)
	if errors.Is(err, fs.ErrNotExist) {
		return nil
	}
	if err != nil {
		return err
	}
	if !info.IsDir() {
		return nil
	}
	folders := map[string]bool{}
	for rel := range b.Files {
		name := path.Join(b.Stage, rel)
		info, err := a.roms.Lstat(name)
		if err == nil && info.Mode().IsRegular() {
			err = a.roms.Remove(name)
		}
		if err != nil && !errors.Is(err, fs.ErrNotExist) {
			return err
		}
		for dir := path.Dir(rel); dir != "."; dir = path.Dir(dir) {
			folders[dir] = true
		}
	}
	// Deepest first. A folder that isn't empty holds something else.
	for len(folders) > 0 {
		deepest := ""
		for dir := range folders {
			if len(dir) > len(deepest) {
				deepest = dir
			}
		}
		delete(folders, deepest)
		_ = a.roms.Remove(path.Join(b.Stage, deepest))
	}
	_ = a.roms.Remove(b.Stage)
	return nil
}
