package main

import (
	"errors"
	"io/fs"
	"path"
	"strings"
	"syscall"
)

// Deliberately omit game names, hashes, device IDs, and local paths.
type installReport struct {
	Revision                              int64
	Games, Files                          int
	RequiredBytes, AvailableBytes         uint64
	UnavailablePlatforms, OccupiedTargets int
	Frontend                              string
	Passed                                bool
}

// Assess a new destination even if the server already recorded an applied
// revision for a different root. Never adopt existing folders on this basis.
func (a *agent) inspectInstall(k knulli) (installReport, error) {
	var m manifest
	if err := a.call("manifest", nil, &m); err != nil {
		return installReport{}, err
	}
	var disk syscall.Statfs_t
	if syscall.Statfs(a.roms.Name(), &disk) != nil {
		return installReport{}, errors.New("cannot measure ROM storage")
	}
	return a.assessInstall(m, uint64(disk.Bavail)*uint64(disk.Bsize), k.status())
}

func (a *agent) assessInstall(m manifest, free uint64, status string) (installReport, error) {
	bundles, err := a.bundles(m)
	if err != nil {
		return installReport{}, err
	}
	r := installReport{Revision: m.Revision, Games: len(bundles), Files: len(m.Files), AvailableBytes: free, Frontend: status}
	missing := map[string]bool{}
	for _, b := range bundles {
		for _, f := range b.Files {
			r.RequiredBytes += uint64(f.Size)
		}
		platform := path.Dir(b.Target)
		info, err := a.roms.Lstat(platform)
		if !systemName.MatchString(platform) || err != nil || !info.IsDir() {
			missing[platform] = true
			continue
		}
		if _, err = a.roms.Lstat(b.Target); !errors.Is(err, fs.ErrNotExist) {
			r.OccupiedTargets++
		}
	}
	r.UnavailablePlatforms = len(missing)
	r.Passed = r.Revision > 0 && r.Games > 0 && status == "idle" && r.UnavailablePlatforms == 0 && r.OccupiedTargets == 0 && free >= r.RequiredBytes+(1<<20)
	return r, nil
}

var errPlatform = errors.New("native platform directory is missing, linked or unsupported. Check the platform mapping")

func (a *agent) platformDirectory(b bundle) error {
	system := path.Dir(b.Target)
	if _, native := a.adapter.(knulli); !native {
		return directories(a.roms, system)
	}
	if !systemName.MatchString(system) {
		return errPlatform
	}
	info, err := a.roms.Lstat(system)
	if err != nil || !info.IsDir() {
		return errPlatform
	}
	return nil
}

// Check the whole assignment before the first transfer. Never create a
// missing native platform, including when a card was removed before an unassign.
func (a *agent) preflightNative(desired, managed inventory) error {
	for _, b := range managed {
		if err := a.platformDirectory(b); err != nil {
			return err
		}
	}
	var required uint64
	for id, b := range desired {
		if err := a.platformDirectory(b); err != nil {
			return err
		}
		old, known := managed[id]
		if known && (old.Target != b.Target || len(old.Files) != len(b.Files)) {
			return conflict
		}
		for rel, f := range b.Files {
			if known && old.Files[rel].SHA != f.SHA {
				return conflict
			}
		}
		info, err := a.roms.Lstat(b.Target)
		if err == nil {
			if !known || !info.IsDir() {
				return conflict
			}
			continue
		}
		if !errors.Is(err, fs.ErrNotExist) {
			return conflict
		}
		for rel, f := range b.Files {
			bytes := f.Size
			if known {
				if path.Dir(old.Stage) != path.Dir(b.Target) || !strings.HasPrefix(path.Base(old.Stage), ".partial-") || !shaRE.MatchString(strings.TrimPrefix(path.Base(old.Stage), ".partial-")) {
					return conflict
				}
				stage, err := a.roms.Lstat(old.Stage)
				if err != nil || !stage.IsDir() {
					return conflict
				}
				// Count only regular partial files under real staging directories.
				offset, err := a.partialSize(old.Stage, rel)
				if err != nil || offset > bytes {
					return conflict
				}
				bytes -= offset
			}
			required += uint64(bytes)
		}
	}
	if required == 0 {
		return nil
	}
	var disk syscall.Statfs_t
	if syscall.Statfs(a.roms.Name(), &disk) != nil {
		return errors.New("cannot measure ROM storage")
	}
	if uint64(disk.Bavail)*uint64(disk.Bsize) < required+(1<<20) {
		return errors.New("insufficient space for the native assignment")
	}
	return nil
}

func (a *agent) partialSize(stage, rel string) (int64, error) {
	parts := strings.Split(rel, "/")
	for i, part := range parts {
		stage = path.Join(stage, part)
		info, err := a.roms.Lstat(stage)
		if errors.Is(err, fs.ErrNotExist) {
			return 0, nil
		}
		if err != nil {
			return 0, conflict
		}
		if i == len(parts)-1 && info.Mode().IsRegular() {
			return info.Size(), nil
		}
		if !info.IsDir() {
			return 0, conflict
		}
	}
	return 0, conflict
}
