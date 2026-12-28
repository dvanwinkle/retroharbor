package main

import (
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"sync/atomic"
	"testing"
)

func TestMenuInspection(t *testing.T) {
	f := sample()
	a, _ := testAgent(t, func(w http.ResponseWriter, r *http.Request) {
		if r.Method != "GET" || r.URL.Path != "/api/v1/agent/manifest" {
			t.Error("unexpected API request")
		}
		w.Header().Set("Content-Type", "application/json")
		json.NewEncoder(w).Encode(manifest{Revision: 3, Files: []artifact{f}})
	})
	dir := filepath.Join(a.roms.Name(), "gb", "RetroHarbor-"+f.Game)
	if err := os.MkdirAll(dir, 0755); err != nil {
		t.Fatal(err)
	}
	file := filepath.Join(dir, "Moon.gb")
	if err := os.WriteFile(file, []byte("abcdef"), 0600); err != nil {
		t.Fatal(err)
	}
	entry := fmt.Sprintf(`{"systemName":"gb","path":%q}`, file)
	for _, tc := range []struct {
		body          string
		pass, invalid bool
	}{
		{"[" + entry + "," + entry + "]", true, false},
		{"[" + strings.Replace(entry, "Moon.gb", "Other.gb", 1) + "]", false, false},
		{"[" + strings.Replace(entry, `"gb"`, `"nes"`, 1) + "]", false, false},
		{"[]", false, false}, {"[" + entry + "] garbage", false, true}, {"[" + entry, false, true},
	} {
		es := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
			if r.Method != "GET" {
				t.Error("unexpected mutation")
			}
			switch r.URL.Path {
			case "/runningGame":
				w.WriteHeader(201)
				fmt.Fprint(w, `{"msg":"NO GAME RUNNING"}`)
			case "/systems/gb/games":
				fmt.Fprint(w, tc.body)
			default:
				t.Error("unexpected frontend request")
			}
		}))
		report, err := a.checkMenu(knulli{endpoint: es.URL})
		es.Close()
		if (err != nil) != tc.invalid || report.Passed != tc.pass || (!tc.invalid && report.Verified != 1) {
			t.Fatalf("%+v %v", report, err)
		}
		raw, _ := json.Marshal(report)
		if strings.Contains(string(raw), f.Game) || strings.Contains(string(raw), "Moon") {
			t.Fatal("report leaked metadata")
		}
	}

	if err := os.WriteFile(file, []byte("edited"), 0600); err != nil {
		t.Fatal(err)
	}
	for _, busy := range []bool{false, true} {
		es := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
			if r.URL.Path != "/runningGame" {
				t.Error("index queried for busy or modified game")
			}
			if !busy {
				w.WriteHeader(201)
				fmt.Fprint(w, `{"msg":"NO GAME RUNNING"}`)
			}
		}))
		report, err := a.checkMenu(knulli{endpoint: es.URL})
		es.Close()
		if (busy && err != errBusy) || (!busy && err != nil) || report.Passed || report.Verified != 0 {
			t.Fatalf("%+v %v", report, err)
		}
	}
	if b, err := os.ReadFile(file); err != nil || string(b) != "edited" {
		t.Fatal("changed local game")
	}
}

func TestNativeRefreshReceipt(t *testing.T) {
	var reloads atomic.Int32
	es := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch r.URL.Path {
		case "/runningGame":
			w.WriteHeader(201)
			fmt.Fprint(w, `{"msg":"NO GAME RUNNING"}`)
		case "/reloadgames":
			reloads.Add(1)
		default:
			t.Error("unexpected request for empty assignment")
		}
	}))
	defer es.Close()
	k := knulli{endpoint: es.URL}
	dir := t.TempDir()
	for _, tc := range []struct {
		id   string
		rev  int64
		want int32
	}{{"first", 1, 1}, {"first", 1, 1}, {"first", 2, 2}, {"second", 2, 3}} {
		a := agent{state: dir, identity: identity{ID: tc.id}}
		if err := a.refreshNative(k, tc.rev, inventory{}); err != nil || reloads.Load() != tc.want {
			t.Fatalf("reloads %d err %v", reloads.Load(), err)
		}
	}
}

func TestRemovalWaitsForIndexAcrossRestarts(t *testing.T) {
	f := sample()
	inv, err := groups(manifest{Files: []artifact{f}})
	if err != nil {
		t.Fatal(err)
	}
	a, _ := testAgent(t, func(http.ResponseWriter, *http.Request) { t.Error("unexpected transfer") })
	dir := filepath.Join(a.roms.Name(), inv[f.Game].Target)
	if err = os.MkdirAll(dir, 0755); err != nil {
		t.Fatal(err)
	}
	file := filepath.Join(dir, "Moon.gb")
	if err = os.WriteFile(file, []byte("abcdef"), 0600); err != nil {
		t.Fatal(err)
	}
	if err = save(filepath.Join(a.state, "inventory.json"), inv); err != nil {
		t.Fatal(err)
	}
	var reloads, reads atomic.Int32
	es := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch r.URL.Path {
		case "/runningGame":
			w.WriteHeader(201)
			fmt.Fprint(w, `{"msg":"NO GAME RUNNING"}`)
		case "/reloadgames":
			reloads.Add(1)
		case "/systems/gb/games":
			switch reads.Add(1) {
			case 1:
				json.NewEncoder(w).Encode([]runningGame{{file, "gb"}})
			case 2:
				fmt.Fprint(w, "[{}]")
			case 3:
				fmt.Fprint(w, `[{"systemName":"gb","path":"/other.gb"}]`)
			default:
				t.Error("rechecked cleared removal")
			}
		default:
			t.Error("unexpected frontend action")
		}
	}))
	defer es.Close()
	for _, want := range []error{errIndexPending, errIndex, nil, nil} {
		restart := agent{state: a.state, roms: a.roms, adapter: knulli{endpoint: es.URL}}
		if _, err := restart.apply(manifest{Revision: 2}); err != want {
			t.Fatalf("got %v want %v", err, want)
		}
	}
	if reloads.Load() != 1 || reads.Load() != 3 {
		t.Fatal("incorrect reload or index retry count")
	}
	archived, err := filepath.Glob(filepath.Join(filepath.Dir(dir), ".removed-*", "Moon.gb"))
	if err != nil || len(archived) != 1 {
		t.Fatal("missing or duplicate archive")
	}
	if data, err := os.ReadFile(archived[0]); err != nil || string(data) != "abcdef" {
		t.Fatal("archive changed")
	}
}

func TestReassignmentCancelsPendingRemoval(t *testing.T) {
	a := agent{state: t.TempDir()}
	inv, err := groups(manifest{Files: []artifact{sample()}})
	if err != nil {
		t.Fatal(err)
	}
	if pending, err := a.pendingRemovals(nil, inv); err != nil || len(pending) != 1 {
		t.Fatal("missing removal")
	}
	if pending, err := a.pendingRemovals(inv, nil); err != nil || len(pending) != 0 {
		t.Fatal("reassignment still pending")
	}
}
