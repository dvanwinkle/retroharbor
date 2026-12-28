package main

import (
	"cmp"
	"errors"
	"fmt"
	"io/fs"
	"maps"
	"os"
	"path"
	"path/filepath"
	"slices"
	"strings"
	"syscall"
)

// skip is why one game was left alone while the rest of the sync goes on
// (decision 012). It is the code sent to the server. Any other error stops
// the sync, because it may affect every game.
type skip string

const (
	noFolder skip = "folder"   // the handheld has no folder for this system
	noSpace  skip = "space"    // the card is too full
	changed  skip = "changed"  // its files are not the ones RetroHarbor put there
	deleted  skip = "deleted"  // it was installed and its folder is gone
	inTheWay skip = "occupied" // something else is where it would go
)

// skipLimit is the most games one report may name.
const skipLimit = 5000

var skipText = map[skip]string{
	noFolder: "no folder for the system on the handheld",
	noSpace:  "not enough room on the card",
	changed:  "files changed on the handheld",
	deleted:  "deleted from the handheld",
	inTheWay: "something else in its place on the handheld",
}

func (s skip) Error() string { return skipText[s] }

// skips holds the reason for each game ID left alone in one sync.
type skips map[string]skip

// add records an error that concerns only this game. It returns any other.
func (s skips) add(game string, err error) error {
	var why skip
	if errors.As(err, &why) {
		s[game] = why
		return nil
	}
	return err
}

type skippedGame struct {
	Game   string `json:"game"`
	Reason skip   `json:"reason"`
}

func (s skips) list() []skippedGame {
	games := make([]skippedGame, 0, len(s))
	for _, game := range slices.Sorted(maps.Keys(s)) {
		games = append(games, skippedGame{game, s[game]})
	}
	return games
}

// Error describes the skips for a server that cannot take them per game.
func (s skips) Error() string {
	counts := map[skip]int{}
	for _, why := range s {
		counts[why]++
	}
	parts := []string{}
	for _, why := range slices.Sorted(maps.Keys(counts)) {
		parts = append(parts, fmt.Sprintf("%s (%d)", why.Error(), counts[why]))
	}
	return fmt.Sprintf("skipped games: %s", strings.Join(parts, ", "))
}

// onCard narrows an error from working in one game's own folder to a skip.
func onCard(err error) error {
	if errors.Is(err, conflict) {
		return changed
	}
	if errors.Is(err, syscall.ENOSPC) {
		return noSpace
	}
	return err
}

var errCard = errors.New("cannot find the installed games or any system folders. Check that the right card is in the handheld")

// checkCard tells an unavailable card from one missing folder, so that it
// never looks like games that were deleted or cannot be installed.
func (a *agent) checkCard(desired, managed inventory) error {
	if len(desired) == 0 && len(managed) == 0 {
		return nil
	}
	entries, err := fs.ReadDir(a.roms.FS(), ".")
	if err != nil || !slices.ContainsFunc(entries, func(e fs.DirEntry) bool { return e.IsDir() && systemName.MatchString(e.Name()) }) {
		return errCard
	}
	lost := false
	for id, b := range managed {
		for _, dir := range []string{b.Target, b.Stage} {
			if _, err := a.roms.Lstat(dir); err == nil {
				return nil
			} else if !errors.Is(err, fs.ErrNotExist) {
				return err
			}
		}
		// Archived just before a restart is fine: its folder may be gone.
		_, wanted := desired[id]
		if err := a.platformDirectory(b); wanted || err != nil {
			lost = true
		}
	}
	if lost {
		return errCard
	}
	return nil
}

// plan decides which games cannot be installed before the first transfer.
// Without a record of earlier installs, a game folder already in place means
// that the record was lost, so stop and leave recovery possible.
func (a *agent) plan(desired, managed inventory, recorded bool) (skips, error) {
	skipped, need := skips{}, map[string]uint64{}
	for id, b := range desired {
		old, known := managed[id]
		if !known {
			if _, err := a.roms.Lstat(b.Target); err == nil && !recorded {
				return nil, conflict
			}
		}
		bytes, err := a.remaining(b, old, known)
		if err = skipped.add(id, err); err != nil {
			return nil, err
		}
		if bytes > 0 {
			need[id] = bytes
		}
	}
	if len(need) == 0 {
		return skipped, nil
	}
	var disk syscall.Statfs_t
	if syscall.Statfs(a.roms.Name(), &disk) != nil {
		return nil, errors.New("cannot measure ROM storage")
	}
	a.fit(need, uint64(disk.Bavail)*uint64(disk.Bsize), skipped)
	return skipped, nil
}

// fit skips what does not fit, smallest first, so most games get in.
func (a *agent) fit(need map[string]uint64, free uint64, skipped skips) {
	free -= min(free, 1<<20)
	order := slices.SortedFunc(maps.Keys(need), func(x, y string) int {
		return cmp.Or(cmp.Compare(need[x], need[y]), strings.Compare(x, y))
	})
	for _, id := range order {
		if need[id] > free {
			skipped[id] = noSpace
			continue
		}
		free -= need[id]
	}
}

// remaining is how many bytes a game still needs, or a skip.
func (a *agent) remaining(b, old bundle, known bool) (uint64, error) {
	_, native := a.adapter.(knulli)
	if native {
		if err := a.platformDirectory(b); err != nil {
			return 0, err
		}
	}
	if known && !sameFiles(old, b) {
		return 0, inTheWay
	}
	if info, err := a.roms.Lstat(b.Target); err == nil {
		if !known {
			return 0, inTheWay
		}
		if !info.IsDir() {
			return 0, changed
		}
		return 0, nil
	} else if !errors.Is(err, fs.ErrNotExist) {
		return 0, err
	}
	if known && native {
		info, err := a.roms.Lstat(old.Stage)
		if errors.Is(err, fs.ErrNotExist) {
			return 0, deleted
		} else if err != nil {
			return 0, err
		} else if !info.IsDir() {
			return 0, changed
		}
	}
	var total uint64
	for rel, f := range b.Files {
		bytes := f.Size
		if known {
			// Count only regular partial files under real staging directories.
			offset, err := a.partialSize(old.Stage, rel)
			if err != nil {
				return 0, onCard(err)
			}
			if offset > bytes {
				return 0, changed
			}
			bytes -= offset
		}
		total += uint64(bytes)
	}
	return total, nil
}

func sameFiles(old, b bundle) bool {
	if old.Target != b.Target || len(old.Files) != len(b.Files) {
		return false
	}
	for rel, f := range b.Files {
		if old.Files[rel].SHA != f.SHA {
			return false
		}
	}
	return true
}

// archive hides a verified game that left the assignment. It reads the files
// in full however familiar they look: nothing checks them again afterwards,
// and a file changed on purpose must stay where the owner put it.
func (a *agent) archive(b bundle) error {
	if err := a.platformDirectory(b); err != nil {
		return err
	}
	if _, err := a.roms.Lstat(b.Target); errors.Is(err, fs.ErrNotExist) {
		return a.discard(b)
	} else if err != nil {
		return err
	}
	if err := a.check(b.Target, b); err != nil {
		return onCard(err)
	}
	if err := a.adapter.idle(); err != nil {
		return err
	}
	return a.move(b.Target, path.Join(path.Dir(b.Target), ".removed-"+randomKey()))
}

// move changes what the menu should list, so the last reload no longer counts.
// A retry of the same revision can install a game an earlier try skipped.
func (a *agent) move(from, to string) error {
	a.removed = nil // measure again
	if err := os.Remove(filepath.Join(a.state, "native-refresh.json")); err != nil && !errors.Is(err, fs.ErrNotExist) {
		return err
	}
	return publishSibling(a.roms, from, to)
}
