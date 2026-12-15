package main

import (
	"encoding/json"
	"errors"
	"io"
	"io/fs"
	"net/http"
	"os"
	"path/filepath"
	"time"
)

type runningGame struct{ Path, SystemName string }
type playReport struct {
	Status     string
	CachedRule string
	Enforced   bool
}

var errRunning = errors.New("cannot verify running game")

func (k knulli) running() (runningGame, error) {
	res, err := k.local("runningGame")
	if err != nil {
		return runningGame{}, errRunning
	}
	defer res.Body.Close()
	body, err := io.ReadAll(io.LimitReader(res.Body, 131073))
	if err != nil || len(body) > 131072 {
		return runningGame{}, errRunning
	}
	if res.StatusCode == 201 {
		var v struct{ Msg string }
		if json.Unmarshal(body, &v) == nil && v.Msg == "NO GAME RUNNING" {
			return runningGame{}, nil
		}
	}
	var game runningGame
	if res.StatusCode != http.StatusOK || json.Unmarshal(body, &game) != nil || !systemName.MatchString(game.SystemName) || !filepath.IsAbs(game.Path) {
		return runningGame{}, errRunning
	}
	return game, nil
}

// This is a snapshot. Never upload frontend data, debit play time or stop play.
func (a *agent) checkPlaying(k knulli, clock func() time.Time) (playReport, error) {
	current, err := k.running()
	if err != nil {
		return playReport{}, err
	}
	r := playReport{Status: "idle", CachedRule: "not-evaluated"}
	if current.Path == "" {
		return r, nil
	}
	r.Status = "unmatched"
	id, err := a.verifyRunning(k, current)
	if err != nil {
		return playReport{}, err
	}
	if id == "" {
		return r, nil
	}
	r.Status = "verified"
	s, err := a.loadPlay()
	if errors.Is(err, fs.ErrNotExist) {
		r.CachedRule = "unavailable"
		return r, nil
	}
	if err != nil {
		return playReport{}, errRunning
	}
	now := clock()
	switch {
	case s.Policy.Revision <= 0:
		r.CachedRule = "unavailable"
	case now.Unix() < s.Last || now.Unix() < s.Policy.Issued:
		r.CachedRule = "clock-unreliable"
	case now.Unix() >= s.Policy.Expires:
		r.CachedRule = "expired"
	case s.remaining(id, now) > 0:
		r.CachedRule = "would-allow"
	default:
		r.CachedRule = "would-block"
	}
	return r, nil
}

func (a *agent) verifyRunning(k knulli, current runningGame) (string, error) {
	root, err := filepath.Abs(a.roms.Name())
	if err != nil {
		return "", errRunning
	}
	raw, err := os.ReadFile(filepath.Join(a.state, "inventory.json"))
	if errors.Is(err, fs.ErrNotExist) {
		return "", nil
	}
	var inv inventory
	if err != nil || json.Unmarshal(raw, &inv) != nil || inv == nil {
		return "", errRunning
	}
	for id, b := range inv {
		if !shaRE.MatchString(id) || b.Target != current.SystemName+"/RetroHarbor-"+id {
			continue
		}
		for rel, f := range b.Files {
			if !fs.ValidPath(rel) || rel == "." || filepath.Join(root, b.Target, rel) != current.Path {
				continue
			}
			info, err := a.roms.Lstat(current.SystemName)
			if err != nil || !info.IsDir() || f.Game != id || a.check(b.Target, b) != nil {
				return "", errRunning
			}
			// Hashing a multi-file game may take long enough for the user to exit.
			again, err := k.running()
			if err != nil || again != current {
				return "", errRunning
			}
			return id, nil
		}
	}
	return "", nil
}
