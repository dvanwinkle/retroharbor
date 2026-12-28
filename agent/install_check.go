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

// platformDirectory accepts only a real folder for a native system and never
// creates one. An unreadable card is not a missing folder.
func (a *agent) platformDirectory(b bundle) error {
	system := path.Dir(b.Target)
	if _, native := a.adapter.(knulli); !native {
		return directories(a.roms, system)
	}
	if !systemName.MatchString(system) {
		return noFolder
	}
	info, err := a.roms.Lstat(system)
	if errors.Is(err, fs.ErrNotExist) || err == nil && !info.IsDir() {
		return noFolder
	}
	return err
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
			return 0, err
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
