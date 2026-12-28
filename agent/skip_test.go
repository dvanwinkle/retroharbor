package main

import (
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"testing"
)

func sendFile(w http.ResponseWriter, _ *http.Request) {
	w.Header().Set("ETag", `"`+sample().SHA+`"`)
	fmt.Fprint(w, "abcdef")
}

func menuAgent(t *testing.T, folders ...string) *agent {
	t.Helper()
	return servedAgent(t, sendFile, folders...)
}

// servedAgent is a KNULLI agent whose menu lists what was installed at the
// last reload.
func servedAgent(t *testing.T, server http.HandlerFunc, folders ...string) *agent {
	t.Helper()
	a, _ := testAgent(t, server)
	listed := []runningGame{}
	es := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch r.URL.Path {
		case "/runningGame":
			w.WriteHeader(201)
			fmt.Fprint(w, `{"msg":"NO GAME RUNNING"}`)
		case "/reloadgames":
			listed = []runningGame{}
			files, _ := filepath.Glob(filepath.Join(a.roms.Name(), "*", "RetroHarbor-*", "*"))
			for _, file := range files {
				rel, _ := filepath.Rel(a.roms.Name(), file)
				system, _, _ := strings.Cut(rel, "/")
				listed = append(listed, runningGame{file, system})
			}
		default:
			system := strings.Split(r.URL.Path, "/")[2]
			json.NewEncoder(w).Encode(append([]runningGame{}, slices.DeleteFunc(slices.Clone(listed), func(g runningGame) bool { return g.SystemName != system })...))
		}
	}))
	t.Cleanup(es.Close)
	a.adapter = knulli{endpoint: es.URL}
	for _, folder := range folders {
		if err := a.roms.Mkdir(folder, 0755); err != nil {
			t.Fatal(err)
		}
	}
	return a
}

func game(path string) artifact {
	f := sample()
	f.Path = path
	return f
}

func (a *agent) has(path string) bool {
	_, err := a.roms.Lstat(path)
	return err == nil
}

func place(f artifact) string {
	return filepath.Join(filepath.Dir(f.Path), "RetroHarbor-"+f.Game, filepath.Base(f.Path))
}

func expect(t *testing.T, a *agent, m manifest, want skips) {
	t.Helper()
	got, err := a.apply(m)
	if err != nil || len(got) != len(want) {
		t.Fatalf("skipped %v, want %v, err %v", got, want, err)
	}
	for id, why := range want {
		if got[id] != why {
			t.Fatalf("skipped %v, want %v", got, want)
		}
	}
}

func TestOneGameNeverHoldsUpTheRest(t *testing.T) {
	a := menuAgent(t, "gb", "nes")
	good, noSystem, huge := game("gb/Moon.gb"), game("missing/Fog.bin"), game("gb/Huge.gb")
	huge.Size = 1 << 44
	m := manifest{Revision: 1, Files: []artifact{good, noSystem, huge}}
	expect(t, a, m, skips{noSystem.Game: noFolder, huge.Game: noSpace})
	if !a.has(place(good)) || a.has("missing") || a.has("gb/RetroHarbor-"+huge.Game) {
		t.Fatal("wrong games installed")
	}

	// A changed game and a deleted one stay as they are, and a folder already
	// in place is not replaced. New games still arrive.
	fresh, second, taken := game("nes/Star.nes"), game("gb/Tide.gb"), game("gb/Taken.gb")
	m = manifest{Revision: 2, Files: []artifact{good, second}}
	expect(t, a, m, nil)
	if err := a.roms.WriteFile(place(good), []byte("edited"), 0600); err != nil {
		t.Fatal(err)
	}
	if err := os.RemoveAll(filepath.Join(a.roms.Name(), "gb", "RetroHarbor-"+second.Game)); err != nil {
		t.Fatal(err)
	}
	if err := a.roms.Mkdir("gb/RetroHarbor-"+taken.Game, 0755); err != nil {
		t.Fatal(err)
	}
	m = manifest{Revision: 3, Files: []artifact{good, second, taken, fresh}}
	expect(t, a, m, skips{good.Game: changed, second.Game: deleted, taken.Game: inTheWay})
	if data, _ := a.roms.ReadFile(place(good)); string(data) != "edited" || !a.has(place(fresh)) {
		t.Fatal("overwrote a changed game or missed a new one")
	}

	// Removing the changed game leaves it, and the others still go.
	expect(t, a, manifest{Revision: 4}, skips{good.Game: changed})
	if !a.has(place(good)) || a.has(place(fresh)) {
		t.Fatal("removed a changed game or kept an unchanged one")
	}
	if err := a.roms.WriteFile(place(good), []byte("abcdef"), 0600); err != nil {
		t.Fatal(err)
	}
	expect(t, a, manifest{Revision: 5}, nil)
	if a.has(place(good)) {
		t.Fatal("kept a removed game")
	}
	inv, err := readInventory(filepath.Join(a.state, "inventory.json"))
	if err != nil || len(inv) != 0 {
		t.Fatal(inv, err)
	}
}

// A retry of the same revision may install a game that was skipped before. The
// menu must reload again to list it.
func TestSkippedGameInstallsOnARetry(t *testing.T) {
	a := menuAgent(t, "gb")
	first, later := game("gb/Moon.gb"), game("nes/Star.nes")
	m := manifest{Revision: 1, Files: []artifact{first, later}}
	expect(t, a, m, skips{later.Game: noFolder})
	if err := a.roms.Mkdir("nes", 0755); err != nil {
		t.Fatal(err)
	}
	expect(t, a, m, nil)
}

func TestUnavailableCardIsNotASkip(t *testing.T) {
	kept, gone := game("gb/Moon.gb"), game("nes/Star.nes")
	both := manifest{Revision: 1, Files: []artifact{kept, gone}}
	for _, tc := range []struct {
		name string
		lose []string // folders missing afterwards
		make []string // folders on the card that is in now
		next manifest
		want skips // nil means the sync must stop
	}{
		{"empty mount point", []string{"gb", "nes"}, nil, both, nil},
		{"empty mount point, all removed", []string{"gb", "nes"}, nil, manifest{Revision: 2}, nil},
		{"another card", []string{"gb", "nes"}, []string{"gb", "nes", "psx"}, both, nil},
		{"another card, one removed", []string{"gb", "nes"}, []string{"gb", "nes"}, manifest{Revision: 2, Files: []artifact{kept}}, nil},
		{"another card without the folders", []string{"gb", "nes"}, []string{"psx"}, manifest{Revision: 2}, nil},
		{"one folder missing", []string{"nes"}, nil, both, skips{gone.Game: noFolder}},
		{"one folder missing, its game removed", []string{"nes"}, nil, manifest{Revision: 2, Files: []artifact{kept}}, skips{gone.Game: noFolder}},
	} {
		t.Run(tc.name, func(t *testing.T) {
			a := menuAgent(t, "gb", "nes")
			expect(t, a, both, nil)
			journal := filepath.Join(a.state, "inventory.json")
			before, err := os.ReadFile(journal)
			if err != nil {
				t.Fatal(err)
			}
			away := t.TempDir()
			for _, dir := range tc.lose {
				if err := os.Rename(filepath.Join(a.roms.Name(), dir), filepath.Join(away, dir)); err != nil {
					t.Fatal(err)
				}
			}
			for _, dir := range tc.make {
				if err := a.roms.Mkdir(dir, 0755); err != nil {
					t.Fatal(err)
				}
			}
			if tc.want != nil {
				expect(t, a, tc.next, tc.want)
			} else if out, err := a.apply(tc.next); err != errCard || out != nil {
				t.Fatalf("got %v %v", out, err)
			}
			if after, err := os.ReadFile(journal); err != nil || string(after) != string(before) {
				t.Fatal("forgot installed games")
			}
			// The original card comes back complete.
			for _, dir := range tc.make {
				if err := a.roms.Remove(dir); err != nil {
					t.Fatal(err)
				}
			}
			for _, dir := range tc.lose {
				if err := os.Rename(filepath.Join(away, dir), filepath.Join(a.roms.Name(), dir)); err != nil {
					t.Fatal(err)
				}
			}
			both.Revision = 3
			expect(t, a, both, nil)
		})
	}

	// A card with nothing on it is not a handheld without the right folders.
	a := menuAgent(t)
	if out, err := a.apply(both); err != errCard || out != nil {
		t.Fatalf("got %v %v", out, err)
	}
}

// Game folders without a record mean that private state was lost. Stop before
// writing a new one, which would rule out recovery.
func TestLostRecordStopsBeforeInstalling(t *testing.T) {
	a := menuAgent(t, "gb")
	old, fresh := game("gb/Moon.gb"), game("gb/Star.gb")
	if err := a.roms.Mkdir("gb/RetroHarbor-"+old.Game, 0755); err != nil {
		t.Fatal(err)
	}
	if _, err := a.apply(manifest{Revision: 1, Files: []artifact{old, fresh}}); err != conflict {
		t.Fatal(err)
	}
	if entries, _ := os.ReadDir(a.state); len(entries) != 0 || a.has(place(fresh)) {
		t.Fatal("wrote state or games")
	}
}

func TestMostGamesFit(t *testing.T) {
	out := skips{}
	new(agent).fit(map[string]uint64{"a": 60, "b": 50, "c": 40, "d": 11}, 1<<20+100, out)
	if len(out) != 2 || out["a"] != noSpace || out["b"] != noSpace {
		t.Fatal(out)
	}
	out = skips{}
	new(agent).fit(map[string]uint64{"a": 1}, 10, out)
	if out["a"] != noSpace {
		t.Fatal("used the reserve")
	}
}

func TestSkipsAreReported(t *testing.T) {
	good, bad := game("gb/Moon.gb"), game("missing/Fog.bin")
	for _, supported := range []bool{true, false} {
		var last struct {
			Status, Detail string
			Skipped        []skippedGame
		}
		a := servedAgent(t, func(w http.ResponseWriter, r *http.Request) {
			w.Header().Set("Content-Type", "application/json")
			switch r.URL.Path {
			case "/api/v1/agent/heartbeat":
				fmt.Fprint(w, `{"id":"test","state":"approved","revision":1}`)
			case "/api/v1/agent/policy":
				fmt.Fprint(w, "{}")
			case "/api/v1/agent/manifest":
				reply := map[string]any{"revision": 1, "files": []artifact{good, bad}}
				if supported {
					reply["skips"] = true
				}
				json.NewEncoder(w).Encode(reply)
			case "/api/v1/agent/report":
				last.Status, last.Detail, last.Skipped = "", "", nil
				json.NewDecoder(r.Body).Decode(&last)
				fmt.Fprint(w, "{}")
			default:
				sendFile(w, r)
			}
		}, "gb")
		err := a.tick()
		if !a.has(place(good)) {
			t.Fatal("the other game was not installed")
		}
		if supported {
			if err != nil || last.Status != "applied" || !slices.Equal(last.Skipped, []skippedGame{{bad.Game, noFolder}}) {
				t.Fatalf("%+v %v", last, err)
			}
		} else if err == nil || last.Status != "failed" || last.Skipped != nil || !strings.Contains(last.Detail, "no folder for the system on the handheld (1)") {
			// An older server would show every game as installed.
			t.Fatalf("%+v %v", last, err)
		}
	}
}

func TestUnreadableGameIsNotCalledChanged(t *testing.T) {
	if os.Geteuid() == 0 {
		t.Skip("root reads every file")
	}
	a := menuAgent(t, "gb")
	f := game("gb/Moon.gb")
	m := manifest{Revision: 1, Files: []artifact{f}}
	expect(t, a, m, nil)
	if err := os.Chmod(filepath.Join(a.roms.Name(), place(f)), 0); err != nil {
		t.Fatal(err)
	}
	for _, next := range []manifest{m, {Revision: 2}} {
		if out, err := a.apply(next); err == nil || out != nil || !a.has(place(f)) {
			t.Fatalf("got %v %v", out, err)
		}
	}
}
