package main

import (
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"os"
	"path"
	"path/filepath"
	"regexp"
)

var systemName = regexp.MustCompile(`^[A-Za-z0-9_+-]{1,80}$`)
var errIndexPending = errors.New("waiting for the frontend index to reflect game changes")
var errIndex = errors.New("cannot verify frontend game index")

type menuReport struct {
	Revision                 int64
	Games, Verified, Indexed int
	Passed                   bool
}

// A successful reload only queues work. Check the actual index separately.
// Retain no metadata from unrelated games and never return paths in errors.
func (a *agent) checkMenu(k knulli) (menuReport, error) {
	if err := k.idle(); err != nil {
		return menuReport{}, err
	}
	var m manifest
	if err := a.call("manifest", nil, &m); err != nil {
		return menuReport{}, err
	}
	bundles, err := a.bundles(m)
	if err != nil {
		return menuReport{}, err
	}
	return a.indexReport(k, m.Revision, bundles, inspectMenu)
}

type indexMode int

const (
	inspectMenu indexMode = iota
	verifyAdded
	verifyRemoved
)

// Native sync already verifies each bundle during reconciliation. The
// independent diagnostic must verify it again before trusting the index.
func (a *agent) indexReport(k knulli, revision int64, bundles inventory, mode indexMode) (menuReport, error) {
	root, err := filepath.Abs(a.roms.Name())
	if err != nil {
		return menuReport{}, errIndex
	}
	r := menuReport{Revision: revision, Games: len(bundles)}
	targets := map[string]map[string]string{}
	for id, b := range bundles {
		sys := path.Dir(b.Target)
		if !systemName.MatchString(sys) {
			return menuReport{}, errIndex
		}
		if mode == inspectMenu {
			fi, err := a.roms.Lstat(sys)
			if err != nil || !fi.IsDir() || a.check(b.Target, b) != nil {
				continue
			}
		}
		r.Verified++
		if targets[sys] == nil {
			targets[sys] = map[string]string{}
		}
		for rel := range b.Files {
			targets[sys][filepath.Join(root, b.Target, rel)] = id
		}
	}
	found := map[string]bool{}
	for sys, want := range targets {
		if err := k.idle(); err != nil {
			return menuReport{}, err
		}
		if err := k.matchIndex(sys, want, found, mode); err != nil {
			return menuReport{}, err
		}
	}
	r.Indexed = len(found)
	r.Passed = r.Revision > 0 && r.Games > 0 && r.Indexed == r.Games
	return r, nil
}

func (k knulli) matchIndex(sys string, want map[string]string, found map[string]bool, mode indexMode) error {
	res, err := k.local("systems/" + sys + "/games")
	if err != nil {
		return errIndex
	}
	defer res.Body.Close()
	if res.StatusCode != http.StatusOK {
		return errIndex
	}
	body := &io.LimitedReader{R: res.Body, N: (16 << 20) + 1}
	dec := json.NewDecoder(body)
	if t, err := dec.Token(); err != nil || t != json.Delim('[') {
		return errIndex
	}
	for dec.More() {
		var game struct{ Path, SystemName string }
		if dec.Decode(&game) != nil {
			return errIndex
		}
		// A partial or unrelated entry cannot prove that a removed path is absent.
		if mode == verifyRemoved && (game.SystemName != sys || !filepath.IsAbs(game.Path) || filepath.Clean(game.Path) != game.Path) {
			return errIndex
		}
		if id, ok := want[game.Path]; ok && game.SystemName == sys {
			found[id] = true
		}
	}
	if t, err := dec.Token(); err != nil || t != json.Delim(']') {
		return errIndex
	}
	if _, err := dec.Token(); err != io.EOF || body.N == 0 {
		return errIndex
	}
	return nil
}

// A reload request is asynchronous. Retry the read on the next poll rather
// than repeatedly interrupting the menu when an entry never appears.
func (a *agent) refreshNative(k knulli, revision int64, desired inventory) error {
	if revision <= 0 {
		return errIndex
	}
	receipt := filepath.Join(a.state, "native-refresh.json")
	var accepted struct {
		Device   string
		Revision int64
	}
	raw, err := os.ReadFile(receipt)
	if err == nil {
		if json.Unmarshal(raw, &accepted) != nil {
			return errors.New("invalid native refresh receipt")
		}
	} else if !errors.Is(err, os.ErrNotExist) {
		return err
	}
	if accepted.Device != a.identity.ID || accepted.Revision != revision {
		if err := k.reload(); err != nil {
			return err
		}
		accepted.Device = a.identity.ID
		accepted.Revision = revision
		if err := save(receipt, accepted); err != nil {
			return err
		}
	}
	if len(desired) == 0 {
		return nil
	}
	report, err := a.indexReport(k, revision, desired, verifyAdded)
	if err != nil {
		return err
	}
	if !report.Passed {
		return errIndexPending
	}
	return nil
}

// Record old paths before moving any folder. On restart the active inventory
// may already be empty. This journal never authorizes a filesystem change.
func (a *agent) pendingRemovals(desired, managed inventory) (inventory, error) {
	name := filepath.Join(a.state, "native-removals.json")
	pending, err := readInventory(name)
	if errors.Is(err, os.ErrNotExist) {
		pending = inventory{}
	} else if err != nil {
		return nil, err
	}
	changed := false
	for id, b := range managed {
		if _, keep := desired[id]; !keep {
			if old, ok := pending[id]; ok && old.Target != b.Target {
				return nil, conflict
			}
			pending[id] = b
			changed = true
		}
	}
	for id, b := range pending {
		if next, ok := desired[id]; ok && next.Target == b.Target {
			delete(pending, id)
			changed = true
		}
	}
	if changed {
		if err := save(name, pending); err != nil {
			return nil, err
		}
	}
	return pending, nil
}
