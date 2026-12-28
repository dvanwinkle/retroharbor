package main

import (
	"cmp"
	"encoding/json"
	"io"
	"io/fs"
	"log"
	"maps"
	"os"
	"path"
	"path/filepath"
	"slices"
	"syscall"
	"time"
)

const (
	cacheLimit = 64 << 20 // bytes of cache file worth reading
	stampLimit = 200000   // files remembered

	// FAT keeps times to two seconds and exFAT to a hundredth, and a mounted
	// card can show a finer time than it will after the next mount. So times
	// are compared as coarsely as the worst of them.
	stampSeconds = 2
	// A file written this shortly before it was read could change again
	// without its time showing it, so its hash is not remembered.
	freshSeconds = 2 * stampSeconds

	recheckAfter = 30 * 24 * time.Hour
	recheckShare = 20 // at most one part in this many of the bytes per sync
	recheckFloor = 64 << 20

	refillAfter = 24 * time.Hour
)

// stamp is what a file looked like when its contents were last read. Inode
// numbers and change times are left out: FAT and exFAT keep neither.
type stamp struct {
	Size, Time, Checked int64
	SHA                 string
}

// offer is what a details sidecar has for the menu, so that a later sync can
// tell without fetching it whether the menu still lacks any of it.
type offer struct {
	SHA, File string
	Fields    []string
}

// cache only saves work (decision 048). Without it everything is read and
// fetched again. A nil cache does that too, and remembers nothing.
type cache struct {
	Files    map[string]stamp // by path below the ROM folder
	Details  map[string]offer // by game
	Revision int64            // the assignment that Reread counts for
	Reread   int64            // bytes checked again only because of their age
	Filled   int64            // when details and covers were last complete

	due, used map[string]bool
	dirty     bool
}

func (a *agent) cacheFile() string { return filepath.Join(a.state, "verified.json") }

// openCache accepts a missing or damaged file, as an empty cache.
func (a *agent) openCache() {
	c := &cache{}
	if raw, err := readCache(a.cacheFile()); err != nil || json.Unmarshal(raw, c) != nil {
		c = &cache{}
	}
	if c.Files == nil {
		c.Files = map[string]stamp{}
	}
	if c.Details == nil {
		c.Details = map[string]offer{}
	}
	c.due, c.used = map[string]bool{}, map[string]bool{}
	a.cache = c
}

func readCache(name string) ([]byte, error) {
	file, err := os.OpenFile(name, os.O_RDONLY|syscall.O_NOFOLLOW|syscall.O_NONBLOCK, 0)
	if err != nil {
		return nil, err
	}
	defer file.Close()
	if info, err := file.Stat(); err != nil || !info.Mode().IsRegular() || info.Size() > cacheLimit {
		return nil, conflict
	}
	return io.ReadAll(io.LimitReader(file, cacheLimit))
}

// closeCache never fails a sync. What is not saved is only checked again.
func (a *agent) closeCache() {
	if a.cache != nil && a.cache.dirty {
		if err := save(a.cacheFile(), a.cache); err != nil {
			log.Print("Could not remember the checked files: ", err)
		}
	}
	a.cache = nil
}

func stampTime(info fs.FileInfo) int64 {
	seconds := info.ModTime().Unix()
	return seconds - (seconds%stampSeconds+stampSeconds)%stampSeconds
}

// known returns the hash of a file that still looks as it did when read.
func (c *cache) known(name string, info fs.FileInfo) (string, bool) {
	if c == nil {
		return "", false
	}
	c.used[name] = true
	s, ok := c.Files[name]
	return s.SHA, ok && !c.due[name] && s.Size == info.Size() && s.Time == stampTime(info)
}

// remember records a hash read between the two looks at the file.
func (c *cache) remember(name, sha string, before, after fs.FileInfo, started time.Time) {
	if c == nil {
		return
	}
	c.used[name] = true
	if c.due[name] {
		c.Reread += before.Size()
		delete(c.due, name)
		c.dirty = true
	}
	// The clock may have been wrong when the file was written, so a time in
	// the future is fine. Only one close to now is ambiguous.
	age := started.Unix() - stampTime(before)
	_, exists := c.Files[name]
	if before.Size() != after.Size() || !before.ModTime().Equal(after.ModTime()) || age > -freshSeconds && age < freshSeconds || !exists && len(c.Files) >= stampLimit {
		delete(c.Files, name)
		c.dirty = c.dirty || exists
		return
	}
	c.Files[name] = stamp{before.Size(), stampTime(before), started.Unix(), sha}
	c.dirty = true
}

// recheck picks files to read in full again because nothing has for a while,
// longest ago first. Damage does not change a file's size or time. Retries of
// one assignment share the allowance, so no sync reads the whole card again.
func (c *cache) recheck(revision int64, now time.Time) {
	if c.Revision != revision {
		c.Revision, c.Reread, c.dirty = revision, 0, c.dirty || len(c.Files) > 0
	}
	var total int64
	old := []string{}
	for name, s := range c.Files {
		total += s.Size
		// A later time than now means that the clock was wrong once.
		if age := now.Unix() - s.Checked; age < 0 || age >= int64(recheckAfter/time.Second) {
			old = append(old, name)
		}
	}
	slices.SortFunc(old, func(x, y string) int {
		return cmp.Or(cmp.Compare(c.Files[x].Checked, c.Files[y].Checked), cmp.Compare(x, y))
	})
	left := max(recheckFloor, total/recheckShare) - c.Reread
	for _, name := range old {
		// One file may be larger than the allowance and still gets its turn.
		size := c.Files[name].Size
		if size > left && (c.Reread > 0 || len(c.due) > 0) {
			break
		}
		c.due[name] = true
		left -= size
	}
}

// published keeps the hashes of a game that moved from staging into place.
func (c *cache) published(b bundle) {
	if c == nil {
		return
	}
	for rel := range b.Files {
		from := path.Join(b.Stage, rel)
		if s, ok := c.Files[from]; ok {
			c.Files[path.Join(b.Target, rel)] = s
			delete(c.Files, from)
		}
	}
}

// prune forgets files that a finished sync neither installed nor looked at.
func (c *cache) prune(managed inventory) {
	keep := map[string]bool{}
	for _, b := range managed {
		for rel := range b.Files {
			keep[path.Join(b.Target, rel)] = true
		}
	}
	maps.DeleteFunc(c.Files, func(name string, _ stamp) bool {
		gone := !keep[name] && !c.used[name]
		c.dirty = c.dirty || gone
		return gone
	})
}

// refillDue says whether to look at the menu again without a sync, in case
// its game list was reset or another card is in. At most once a day, and not
// before a sync has read the games, which can take long.
func (a *agent) refillDue(now time.Time) bool {
	if !a.autoFill || now.Before(a.nextRefill) || a.adapter.idle() != nil {
		return false
	}
	a.nextRefill = now.Add(refillAfter)
	a.openCache()
	defer a.closeCache()
	age := now.Unix() - a.cache.Filled
	return len(a.cache.Files) > 0 && (age < 0 || age >= int64(refillAfter/time.Second))
}
