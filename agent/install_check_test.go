package main

import (
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func TestInspectInstall(t *testing.T) {
	f := sample()
	m := manifest{Revision: 2, Files: []artifact{f}}
	a, _ := testAgent(t, func(w http.ResponseWriter, r *http.Request) {
		if r.Method != "GET" || r.URL.Path != "/api/v1/agent/manifest" || r.Header.Get("Authorization") == "" {
			t.Error("unexpected request")
		}
		w.Header().Set("Content-Type", "application/json")
		json.NewEncoder(w).Encode(m)
	})
	es := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Method != "GET" || r.URL.Path != "/runningGame" {
			t.Error("unexpected frontend action")
		}
		w.WriteHeader(201)
		w.Write([]byte(`{"msg":"NO GAME RUNNING"}`))
	}))
	defer es.Close()
	k := knulli{endpoint: es.URL}
	check := func(pass bool, missing, occupied int) {
		t.Helper()
		r, err := a.inspectInstall(k)
		if err != nil || r.Passed != pass || r.UnavailablePlatforms != missing || r.OccupiedTargets != occupied || r.RequiredBytes != 6 || r.Revision != 2 {
			t.Fatalf("%+v %v", r, err)
		}
		raw, _ := json.Marshal(r)
		for _, secret := range []string{f.Game, f.Path, f.SHA, f.ID, a.state, a.token} {
			if strings.Contains(string(raw), secret) {
				t.Fatal("private report data")
			}
		}
	}
	check(false, 1, 0)
	if err := a.roms.Mkdir("gb", 0755); err != nil {
		t.Fatal(err)
	}
	check(true, 0, 0)
	for _, dir := range []string{a.state, filepath.Join(a.roms.Name(), "gb")} {
		if entries, err := os.ReadDir(dir); err != nil || len(entries) != 0 {
			t.Fatal("inspection wrote files")
		}
	}
	for _, tc := range []struct {
		free   uint64
		status string
	}{{1 << 20, "idle"}, {2 << 20, "busy-or-unknown"}, {2 << 20, "unreachable"}} {
		if r, err := a.assessInstall(m, tc.free, tc.status); err != nil || r.Passed {
			t.Fatal("unsafe pass")
		}
	}
	if err := a.roms.Mkdir("gb/RetroHarbor-"+f.Game, 0755); err != nil {
		t.Fatal(err)
	}
	check(false, 0, 1)
	if err := os.Symlink("gb", filepath.Join(a.roms.Name(), "alias")); err != nil {
		t.Fatal(err)
	}
	m.Files[0].Path = "alias/Moon.gb"
	check(false, 1, 0)
	m.Files[0].Path = "../outside"
	if _, err := a.inspectInstall(k); err == nil {
		t.Fatal("accepted invalid path")
	}
}

func TestNativePartialAccounting(t *testing.T) {
	a, _ := testAgent(t, func(w http.ResponseWriter, r *http.Request) { t.Error("unexpected transfer") })
	f := sample()
	f.Path = "gb/disc/Moon.gb"
	inv, err := groups(manifest{Files: []artifact{f}})
	if err != nil {
		t.Fatal(err)
	}
	b := inv[f.Game]
	stage := filepath.Join(a.roms.Name(), b.Stage)
	if err := os.MkdirAll(filepath.Join(stage, "disc"), 0755); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(stage, "disc", "Moon.gb"), []byte("abc"), 0600); err != nil {
		t.Fatal(err)
	}
	if n, err := a.partialSize(b.Stage, "disc/Moon.gb"); err != nil || n != 3 {
		t.Fatalf("offset %d: %v", n, err)
	}
	if out, err := a.plan(inv, inv, true); err != nil || len(out) != 0 {
		t.Fatal(out, err)
	}
	a.adapter = knulli{}
	if n, err := a.remaining(b, b, true); err != nil || n != 3 {
		t.Fatalf("remaining %d: %v", n, err)
	}
	if err := os.Symlink("disc", filepath.Join(stage, "alias")); err != nil {
		t.Fatal(err)
	}
	if _, err := a.partialSize(b.Stage, "alias/Moon.gb"); err != conflict {
		t.Fatal("followed linked directory")
	}
	if err := os.WriteFile(filepath.Join(stage, "disc", "Moon.gb"), []byte("oversized"), 0600); err != nil {
		t.Fatal(err)
	}
	if out, err := a.plan(inv, inv, true); err != nil || out[f.Game] != changed {
		t.Fatal("accepted oversized partial")
	}
}
