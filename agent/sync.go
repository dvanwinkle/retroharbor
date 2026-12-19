package main

import (
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"fmt"
	"io"
	"io/fs"
	"os"
	"path"
	"path/filepath"
	"regexp"
	"strings"
	"syscall"
	"time"
)

type artifact struct {
	ID, Path, SHA, Game string
	Size                int64
}
type manifest struct {
	Assets   []extra
	Revision int64
	Files    []artifact
}
type bundle struct {
	Target string
	Stage  string
	Files  map[string]artifact
}
type inventory map[string]bundle

var idRE = regexp.MustCompile("^[a-f0-9]{32}$")
var shaRE = regexp.MustCompile("^[a-f0-9]{64}$")
var conflict = errors.New("unmanaged or modified content, inspect device storage")

func artifactPath(f artifact) (string, string, error) {
	if !idRE.MatchString(f.ID) || !shaRE.MatchString(f.Game) || !shaRE.MatchString(f.SHA) || !fs.ValidPath(f.Path) || strings.ContainsAny(f.Path, "\\:\x00") || f.Size < 0 || f.Size > 1<<44 {
		return "", "", errors.New("invalid manifest")
	}
	system, rel, ok := strings.Cut(f.Path, "/")
	if !ok {
		system = "other"
		rel = f.Path
	}
	if strings.HasPrefix(system, ".") || rel == "." {
		return "", "", conflict
	}
	return system, rel, nil
}

// knulliFolders maps library folder names, such as RomM's, to the system
// folders KNULLI already has. The agent never creates a native system folder.
var knulliFolders = map[string]string{
	"genesis":              "megadrive",
	"sms":                  "mastersystem",
	"ps":                   "psx",
	"sfam":                 "snes",
	"famicom":              "nes",
	"sega32":               "sega32x",
	"tg16":                 "pcengine",
	"turbografx-cd":        "pcenginecd",
	"dc":                   "dreamcast",
	"ngc":                  "gamecube",
	"neo-geo-pocket":       "ngp",
	"neo-geo-pocket-color": "ngpc",
	"neogeoaes":            "neogeo",
	"neogeomvs":            "neogeo",
	"wonderswan":           "wswan",
	"wonderswan-color":     "wswanc",
	"atari-st":             "atarist",
}

func knulliFolder(system string) string {
	if folder, ok := knulliFolders[system]; ok {
		return folder
	}
	return system
}

// bundles groups the manifest into games, in KNULLI's system folders when
// the agent manages a KNULLI handheld.
func (a *agent) bundles(m manifest) (inventory, error) {
	if _, native := a.adapter.(knulli); native {
		result, err := groupInto(m, knulliFolder)
		if err == nil {
			a.skipPresent(result)
		}
		return result, err
	}
	return groups(m)
}

const presentScanLimit = 20000

// skipPresent drops single-file games whose exact file the owner already
// keeps in that system folder. The owner's copy is used and never touched;
// a managed duplicate is then removed like any game leaving the collection.
func (a *agent) skipPresent(inv inventory) {
	bySystem := map[string]map[int64][]string{}
	for key, b := range inv {
		if len(b.Files) != 1 {
			continue
		}
		sys := path.Dir(b.Target)
		if bySystem[sys] == nil {
			bySystem[sys] = map[int64][]string{}
		}
		for _, f := range b.Files {
			bySystem[sys][f.Size] = append(bySystem[sys][f.Size], key)
		}
	}
	for sys, sizes := range bySystem {
		root, err := a.roms.OpenRoot(sys)
		if err != nil {
			continue
		}
		seen := 0
		fs.WalkDir(root.FS(), ".", func(name string, d fs.DirEntry, err error) error {
			if seen++; err != nil || seen > presentScanLimit {
				return fs.SkipAll
			}
			if d.IsDir() {
				if name != "." && (strings.HasPrefix(d.Name(), ".") || strings.HasPrefix(d.Name(), "RetroHarbor-") || strings.Count(name, "/") >= 2) {
					return fs.SkipDir
				}
				return nil
			}
			info, err := d.Info()
			if err != nil || !d.Type().IsRegular() || len(sizes[info.Size()]) == 0 {
				return nil
			}
			file, err := root.Open(name)
			if err != nil {
				return nil
			}
			defer file.Close()
			h := sha256.New()
			if _, err = io.Copy(h, file); err != nil {
				return nil
			}
			sum := hex.EncodeToString(h.Sum(nil))
			for _, key := range sizes[info.Size()] {
				for _, f := range inv[key].Files {
					if f.SHA == sum {
						delete(inv, key)
					}
				}
			}
			return nil
		})
		root.Close()
	}
}

func groups(m manifest) (inventory, error) {
	return groupInto(m, func(system string) string { return system })
}

func groupInto(m manifest, folder func(string) string) (inventory, error) {
	result := inventory{}
	for _, f := range m.Files {
		system, rel, err := artifactPath(f)
		if err != nil {
			return nil, err
		}
		system = folder(system)
		b, exists := result[f.Game]
		if !exists {
			b = bundle{path.Join(system, "RetroHarbor-"+f.Game), path.Join(system, ".partial-"+randomKey()), map[string]artifact{}}
		}
		if path.Dir(b.Target) != system {
			return nil, conflict
		}
		if _, ok := b.Files[rel]; ok {
			return nil, conflict
		}
		b.Files[rel] = f
		result[f.Game] = b
	}
	return result, nil
}
func directories(root *os.Root, dir string) error {
	current := ""
	for _, part := range strings.Split(dir, "/") {
		current = path.Join(current, part)
		if err := root.Mkdir(current, 0755); err != nil && !errors.Is(err, fs.ErrExist) {
			return err
		}
		info, err := root.Lstat(current)
		if err != nil || !info.IsDir() {
			return conflict
		}
	}
	return nil
}
func verified(file *os.File, want artifact) bool {
	if _, err := file.Seek(0, 0); err != nil {
		return false
	}
	h := sha256.New()
	n, err := io.Copy(h, file)
	return err == nil && n == want.Size && hex.EncodeToString(h.Sum(nil)) == want.SHA
}
func (a *agent) fetch(dest string, f artifact) error {
	if err := directories(a.roms, path.Dir(dest)); err != nil {
		return err
	}
	file, err := a.roms.OpenFile(dest, os.O_CREATE|os.O_RDWR|syscall.O_NOFOLLOW|syscall.O_NONBLOCK, 0644)
	if err != nil {
		return err
	}
	defer file.Close()
	info, err := file.Stat()
	if err != nil || !info.Mode().IsRegular() || info.Sys().(*syscall.Stat_t).Nlink != 1 {
		return conflict
	}
	offset := info.Size()
	if offset > f.Size {
		return conflict
	}
	if offset < f.Size {
		var disk syscall.Statfs_t
		if err = syscall.Fstatfs(int(file.Fd()), &disk); err != nil {
			return err
		}
		if uint64(disk.Bavail)*uint64(disk.Bsize) < uint64(f.Size-offset)+(1<<20) {
			return errors.New("insufficient space")
		}
		res, err := a.request("files/"+f.ID, nil, offset)
		if err != nil {
			return err
		}
		defer res.Body.Close()
		if res.ContentLength != f.Size-offset || res.Header.Get("ETag") != "\""+f.SHA+"\"" || offset > 0 && (res.StatusCode != 206 || res.Header.Get("Content-Range") != fmt.Sprintf("bytes %d-%d/%d", offset, f.Size-1, f.Size)) {
			return errors.New("invalid range response")
		}
		if _, err = file.Seek(offset, 0); err != nil {
			return err
		}
		if _, err = io.CopyN(&limitedWriter{out: file, rate: a.rate, start: time.Now()}, res.Body, f.Size-offset); err != nil {
			return err
		}
		if err = file.Sync(); err != nil {
			return err
		}
	}
	if !verified(file, f) {
		if err = file.Truncate(0); err != nil {
			return err
		}
		return errors.New("checksum mismatch")
	}
	return nil
}

// Verify the entire directory before moving it, including unknown entries.
func (a *agent) check(dir string, b bundle) error {
	info, err := a.roms.Lstat(dir)
	if err != nil || !info.IsDir() {
		return conflict
	}
	root, err := a.roms.OpenRoot(dir)
	if err != nil {
		return err
	}
	defer root.Close()
	count := 0
	err = fs.WalkDir(root.FS(), ".", func(name string, d fs.DirEntry, e error) error {
		if e != nil {
			return e
		}
		if d.IsDir() {
			if name == "." {
				return nil
			}
			for rel := range b.Files {
				if strings.HasPrefix(rel, name+"/") {
					return nil
				}
			}
			return conflict
		}
		want, ok := b.Files[name]
		if !ok || !d.Type().IsRegular() {
			return conflict
		}
		stream, e := root.Open(name)
		if e != nil {
			return e
		}
		defer stream.Close()
		if !verified(stream, want) {
			return conflict
		}
		count++
		return nil
	})
	if err != nil || count != len(b.Files) {
		return conflict
	}
	return nil
}
func (a *agent) apply(m manifest) error {
	if err := a.adapter.idle(); err != nil {
		return err
	}
	desired, err := a.bundles(m)
	if err != nil {
		return err
	}
	db := filepath.Join(a.state, "inventory.json")
	managed, err := readInventory(db)
	if errors.Is(err, fs.ErrNotExist) {
		managed = inventory{}
	} else if err != nil {
		return err
	}
	if _, native := a.adapter.(knulli); native {
		if err = a.preflightNative(desired, managed); err != nil {
			return err
		}
	}
	for key, b := range desired {
		if err = a.platformDirectory(b); err != nil {
			return err
		}
		old, known := managed[key]
		if known {
			if old.Target != b.Target || len(old.Files) != len(b.Files) {
				return conflict
			}
			for rel, f := range b.Files {
				if old.Files[rel].SHA != f.SHA {
					return conflict
				}
			}
			b.Stage = old.Stage
		}
		if _, err = a.roms.Lstat(b.Target); err == nil {
			if !known {
				return conflict
			}
			if err = a.check(b.Target, b); err != nil {
				return err
			}
			continue
		} else if !errors.Is(err, fs.ErrNotExist) {
			return err
		}
		if !known {
			if err = a.roms.Mkdir(b.Stage, 0700); err != nil {
				return err
			}
			managed[key] = b
			if err = save(db, managed); err != nil {
				return err
			}
		}
		for rel, f := range b.Files {
			if err = a.fetch(path.Join(b.Stage, rel), f); err != nil {
				return err
			}
		}
		if err = a.check(b.Stage, b); err != nil {
			return err
		}
		if err = a.adapter.idle(); err != nil {
			return err
		}
		if _, err = a.roms.Lstat(b.Target); !errors.Is(err, fs.ErrNotExist) {
			return conflict
		}
		if err = publishSibling(a.roms, b.Stage, b.Target); err != nil {
			return err
		}
	}
	var pending inventory
	if _, native := a.adapter.(knulli); native {
		pending, err = a.pendingRemovals(desired, managed)
		if err != nil {
			return err
		}
	}
	for key, b := range managed {
		if _, keep := desired[key]; keep {
			continue
		}
		if err = a.platformDirectory(b); err != nil {
			return err
		}
		if _, err = a.roms.Lstat(b.Target); err == nil {
			if err = a.check(b.Target, b); err != nil {
				return err
			}
			if err = a.adapter.idle(); err != nil {
				return err
			}
			if err = publishSibling(a.roms, b.Target, path.Join(path.Dir(b.Target), ".removed-"+randomKey())); err != nil {
				return err
			}
		} else if !errors.Is(err, fs.ErrNotExist) {
			return err
		}
		delete(managed, key)
		if err = save(db, managed); err != nil {
			return err
		}
	}
	if err = a.adapter.idle(); err != nil {
		return err
	}
	if err = a.extras(m.Assets); err != nil {
		return err
	}
	if k, ok := a.adapter.(knulli); ok {
		if err = a.refreshNative(k, m.Revision, desired); err != nil || len(pending) == 0 {
			return err
		}
		removed, err := a.indexReport(k, m.Revision, pending, verifyRemoved)
		if err != nil {
			return err
		}
		if removed.Indexed != 0 {
			return errIndexPending
		}
		return save(filepath.Join(a.state, "native-removals.json"), inventory{})
	}
	return a.adapter.reload()
}
