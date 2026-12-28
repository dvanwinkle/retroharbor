package main

import (
	"encoding/json"
	"errors"
	"maps"
	"net/http"
	"os"
	"path/filepath"
	"testing"
	"time"
)

// spaceServer keeps the heartbeats it gets and asks for a cleanup until one
// says that it is finished.
type spaceServer struct {
	beats   []map[string]any
	request int64
}

func (s *spaceServer) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	if filepath.Base(r.URL.Path) != "heartbeat" {
		http.Error(w, "{}", 404)
		return
	}
	var beat map[string]any
	json.NewDecoder(r.Body).Decode(&beat)
	s.beats = append(s.beats, beat)
	if n, ok := beat["cleaned"].(float64); ok && int64(n) == s.request {
		s.request = 0
	}
	w.Header().Set("Content-Type", "application/json")
	json.NewEncoder(w).Encode(map[string]any{"id": "d1", "state": "approved", "cleanup": s.request})
}

func (s *spaceServer) last() map[string]any { return s.beats[len(s.beats)-1] }

func write(t *testing.T, a *agent, name, body string) {
	t.Helper()
	full := filepath.Join(a.roms.Name(), name)
	if err := os.MkdirAll(filepath.Dir(full), 0755); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(full, []byte(body), 0644); err != nil {
		t.Fatal(err)
	}
}

func TestFreesOnlyWhatItLeftBehind(t *testing.T) {
	s := &spaceServer{}
	a, _ := testAgent(t, s.ServeHTTP)
	hidden := "gb/.removed-" + randomKey()
	orphan := "gba/.partial-" + randomKey()
	f := sample()
	stage := "gb/.partial-" + randomKey()
	wanted := inventory{f.Game: {"gb/RetroHarbor-" + f.Game, stage, map[string]artifact{"Moon.gb": f}}}
	if err := save(filepath.Join(a.state, "inventory.json"), wanted); err != nil {
		t.Fatal(err)
	}
	write(t, a, hidden+"/Moon.gb", "abcdef")
	write(t, a, hidden+"/disc/Two.bin", "abcd")
	write(t, a, orphan+"/Half.gba", "abc")
	kept := []string{
		stage + "/Moon.gb",
		"gb/RetroHarbor-" + randomKey() + "/Star.gb",
		"gb/Own.gb",
		"gb/.removed-mine/Own.gb",
		"gb/removed-" + randomKey() + "/Own.gb",
		".removed-" + randomKey() + "/Own.gb",
		"gb/deeper/.removed-" + randomKey() + "/Own.gb",
	}
	for _, name := range kept {
		write(t, a, name, "stays")
	}
	outside := t.TempDir()
	os.WriteFile(filepath.Join(outside, "Own.gb"), []byte("stays"), 0644)
	link := "gb/.removed-" + randomKey()
	if err := os.Symlink(outside, filepath.Join(a.roms.Name(), link)); err != nil {
		t.Fatal(err)
	}

	if _, err := a.ping(); err != nil {
		t.Fatal(err)
	}
	if s.last()["removed"] != 13.0 || s.last()["total"].(float64) < s.last()["free"].(float64) {
		t.Fatal(s.last())
	}
	// Nothing goes without a request.
	if !a.has(hidden) || !a.has(orphan) {
		t.Fatal("deleted unasked")
	}
	// A running game postpones it, and the request stays open.
	s.request = 4
	running := filepath.Join(a.state, "running")
	os.WriteFile(running, nil, 0600)
	if err := a.free(4); !errors.Is(err, errBusy) || !a.has(hidden) || s.request != 4 {
		t.Fatal(err, s.request)
	}
	os.Remove(running)
	if err := a.free(4); err != nil {
		t.Fatal(err)
	}
	if a.has(hidden) || a.has(orphan) {
		t.Fatal("still there")
	}
	for _, name := range append(kept, link) {
		if !a.has(name) {
			t.Error("deleted ", name)
		}
	}
	if _, err := os.Stat(filepath.Join(outside, "Own.gb")); err != nil {
		t.Error(err)
	}
	if s.request != 0 || s.last()["removed"] != 0.0 || s.last()["cleanup_error"] != nil {
		t.Fatal(s.request, s.last())
	}
}

func TestReportsLeftoversItCannotDelete(t *testing.T) {
	s := &spaceServer{request: 1}
	a, _ := testAgent(t, s.ServeHTTP)
	odd, plain := "gb/.removed-"+randomKey(), "gb/.removed-"+randomKey()
	write(t, a, odd+"/Moon.gb", "abcdef")
	write(t, a, plain+"/Star.gb", "abc")
	if err := os.Symlink("Moon.gb", filepath.Join(a.roms.Name(), odd, "link")); err != nil {
		t.Fatal(err)
	}
	if err := a.free(1); err != nil {
		t.Fatal(err)
	}
	if !a.has(odd+"/Moon.gb") || a.has(plain) {
		t.Fatal("wrong folder")
	}
	if s.request != 0 || s.last()["cleanup_error"] == nil || s.last()["removed"] != 0.0 {
		t.Fatal(s.last())
	}
}

func TestKeepsDownloadsWhenTheInventoryIsGoneOrDamaged(t *testing.T) {
	a, _ := testAgent(t, (&spaceServer{}).ServeHTTP)
	partial, hidden := "gb/.partial-"+randomKey(), "gb/.removed-"+randomKey()
	write(t, a, partial+"/Moon.gb", "abc")
	write(t, a, hidden+"/Moon.gb", "abc")
	if dirs, err := a.leftovers(); err != nil || len(dirs) != 1 || dirs[0] != hidden {
		t.Fatal(dirs, err)
	}
	os.WriteFile(filepath.Join(a.state, "inventory.json"), []byte("damaged"), 0600)
	if dirs, err := a.leftovers(); err == nil {
		t.Fatal(dirs)
	}
	if a.measure(time.Now()); a.removed != nil {
		t.Fatal("claimed a size")
	}
}

func TestDropsAnAbandonedDownloadOfARemovedGame(t *testing.T) {
	for _, extra := range []bool{false, true} {
		a := menuAgent(t, "gb")
		f := game("gb/Moon.gb")
		stage := "gb/.partial-" + randomKey()
		managed := inventory{f.Game: {"gb/RetroHarbor-" + f.Game, stage, map[string]artifact{"Moon.gb": f}}}
		if err := save(filepath.Join(a.state, "inventory.json"), maps.Clone(managed)); err != nil {
			t.Fatal(err)
		}
		write(t, a, stage+"/Moon.gb", "abc")
		if extra {
			write(t, a, stage+"/mine.txt", "not ours")
		}
		if _, err := a.apply(manifest{Revision: 2}); err != nil {
			t.Fatal(err)
		}
		if a.has(stage+"/Moon.gb") || a.has(stage) != extra || extra && !a.has(stage+"/mine.txt") {
			t.Fatal("wrong files left", extra)
		}
		left, err := readInventory(filepath.Join(a.state, "inventory.json"))
		if err != nil || len(left) != 0 {
			t.Fatal(left, err)
		}
	}
}
