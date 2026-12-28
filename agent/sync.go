package main

import (
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"fmt"
	"io"
	"io/fs"
	"maps"
	"os"
	"path"
	"path/filepath"
	"regexp"
	"slices"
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
	Skips    bool // the server takes a reason per skipped game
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
			full := path.Join(sys, name)
			sum, known := a.cache.known(full, info)
			if !known {
				if sum, _, err = a.hash(root, name, full); err != nil {
					return nil
				}
			}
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

// verified reports a read error apart from different contents, because a
// failing card must not look like a changed game.
func (a *agent) verified(file *os.File, want artifact) (bool, error) {
	if _, err := file.Seek(0, 0); err != nil {
		return false, err
	}
	sum, n, err := a.digest(file)
	return n == want.Size && sum == want.SHA, err
}

func (a *agent) digest(file *os.File) (string, int64, error) {
	h := sha256.New()
	n, err := io.Copy(h, file)
	a.hashed += n
	return hex.EncodeToString(h.Sum(nil)), n, err
}

// hash reads a whole file and remembers the result under its full path.
func (a *agent) hash(root *os.Root, name, full string) (string, int64, error) {
	file, err := root.Open(name)
	if err != nil {
		return "", 0, err
	}
	defer file.Close()
	started := time.Now()
	before, err := file.Stat()
	if err != nil {
		return "", 0, err
	}
	sum, n, err := a.digest(file)
	if err != nil {
		return "", 0, err
	}
	after, err := file.Stat()
	if err != nil {
		return "", 0, err
	}
	a.cache.remember(full, sum, before, after, started)
	return sum, n, nil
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
			return noSpace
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
	if ok, err := a.verified(file, f); err != nil {
		return err
	} else if !ok {
		if err = file.Truncate(0); err != nil {
			return err
		}
		return errors.New("checksum mismatch")
	}
	return nil
}

// check reads the entire directory, including unknown entries, before it is
// moved or reported on. Returns conflict for different contents and other
// errors for a failed read.
func (a *agent) check(dir string, b bundle) error { return a.compare(dir, b, false) }

// unchanged is check for a game that stays where it is. Files that look as
// they did when their contents last matched are not read again.
func (a *agent) unchanged(dir string, b bundle) error { return a.compare(dir, b, true) }

func (a *agent) compare(dir string, b bundle, trust bool) error {
	info, err := a.roms.Lstat(dir)
	if errors.Is(err, fs.ErrNotExist) || err == nil && !info.IsDir() {
		return conflict
	}
	if err != nil {
		return err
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
		full := path.Join(dir, name)
		if trust {
			info, e := d.Info()
			if e != nil {
				return e
			}
			// A remembered mismatch may have been a bad read, so look again.
			if sum, known := a.cache.known(full, info); known && sum == want.SHA && info.Size() == want.Size {
				count++
				return nil
			}
		}
		sum, size, e := a.hash(root, name, full)
		if e != nil {
			return e
		}
		if size != want.Size || sum != want.SHA {
			return conflict
		}
		count++
		return nil
	})
	if err == nil && count != len(b.Files) {
		return conflict
	}
	return err
}

// install downloads, verifies and publishes one game, or verifies the copy
// already in place. A skip leaves whatever is there untouched.
func (a *agent) install(db, key string, b bundle, managed inventory) error {
	if err := a.platformDirectory(b); err != nil {
		return err
	}
	old, known := managed[key]
	if known {
		if !sameFiles(old, b) {
			return inTheWay
		}
		b.Stage = old.Stage
	}
	if _, err := a.roms.Lstat(b.Target); err == nil {
		if !known {
			return inTheWay
		}
		return onCard(a.unchanged(b.Target, b))
	} else if !errors.Is(err, fs.ErrNotExist) {
		return err
	}
	if !known {
		if err := a.roms.Mkdir(b.Stage, 0700); err != nil {
			return onCard(err)
		}
		managed[key] = b
		if err := save(db, managed); err != nil {
			return err
		}
	}
	for rel, f := range b.Files {
		if err := a.fetch(path.Join(b.Stage, rel), f); err != nil {
			return onCard(err)
		}
	}
	if err := a.check(b.Stage, b); err != nil {
		return onCard(err)
	}
	if err := a.adapter.idle(); err != nil {
		return err
	}
	if _, err := a.roms.Lstat(b.Target); err == nil {
		return inTheWay
	} else if !errors.Is(err, fs.ErrNotExist) {
		return err
	}
	if err := a.move(b.Stage, b.Target); err != nil {
		return err
	}
	a.cache.published(b)
	return nil
}

// apply installs and removes what it can and returns the games it left alone,
// including changed ones that should have been removed.
func (a *agent) apply(m manifest) (skips, error) {
	if err := a.adapter.idle(); err != nil {
		return nil, err
	}
	a.openCache()
	defer a.closeCache()
	a.cache.recheck(m.Revision, time.Now())
	desired, err := a.bundles(m)
	if err != nil {
		return nil, err
	}
	db := filepath.Join(a.state, "inventory.json")
	managed, err := readInventory(db)
	recorded := !errors.Is(err, fs.ErrNotExist)
	if !recorded {
		managed = inventory{}
	} else if err != nil {
		return nil, err
	}
	k, native := a.adapter.(knulli)
	if native {
		if err = a.checkCard(desired, managed); err != nil {
			return nil, err
		}
	}
	skipped, err := a.plan(desired, managed, recorded)
	if err != nil {
		return nil, err
	}
	installed := inventory{}
	for _, key := range slices.Sorted(maps.Keys(desired)) {
		if _, out := skipped[key]; out {
			continue
		}
		if err = skipped.add(key, a.install(db, key, desired[key], managed)); err != nil {
			return nil, err
		}
		if _, out := skipped[key]; !out {
			installed[key] = desired[key]
		}
	}
	var pending inventory
	if native {
		// The card may have been taken out during the downloads.
		if err = a.checkCard(desired, managed); err != nil {
			return nil, err
		}
		if pending, err = a.pendingRemovals(desired, managed); err != nil {
			return nil, err
		}
	}
	for key, b := range managed {
		if _, keep := desired[key]; keep {
			continue
		}
		if err = skipped.add(key, a.archive(b)); err != nil {
			return nil, err
		}
		if _, out := skipped[key]; out {
			// Still installed, so the menu keeps listing it. Try again next sync.
			delete(pending, key)
			continue
		}
		delete(managed, key)
		if err = save(db, managed); err != nil {
			return nil, err
		}
	}
	a.cache.prune(managed)
	if err = a.adapter.idle(); err != nil {
		return nil, err
	}
	if err = a.extras(m.Assets); err != nil {
		return nil, err
	}
	if !native {
		return skipped, a.adapter.reload()
	}
	if err = a.refreshNative(k, m.Revision, installed); err != nil || len(pending) == 0 {
		return skipped, err
	}
	removed, err := a.indexReport(k, m.Revision, pending, verifyRemoved)
	if err != nil {
		return nil, err
	}
	if removed.Indexed != 0 {
		return nil, errIndexPending
	}
	return skipped, save(filepath.Join(a.state, "native-removals.json"), inventory{})
}
