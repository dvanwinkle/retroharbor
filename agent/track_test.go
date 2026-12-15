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
	"time"
)

func TestTrackInterval(t *testing.T) {
	start := time.Date(2026, 12, 20, 23, 59, 58, 0, time.UTC)
	s := playState{Policy: policy{Revision: 1, Issued: start.Unix() - 60, Expires: start.Unix() + 30}, Days: map[string]int{}}
	if n, err := s.recordInterval(start, start.Add(5*time.Second)); err != nil || n != 5 || s.Days["2026-12-20"] != 2 || s.Days["2026-12-21"] != 3 {
		t.Fatal("midnight split failed")
	}
	for _, pair := range [][2]int{{0, 5}, {6, 4}, {6, 22}, {29, 32}} {
		if _, err := s.recordInterval(start.Add(time.Duration(pair[0])*time.Second), start.Add(time.Duration(pair[1])*time.Second)); err == nil {
			t.Fatal("accepted invalid interval")
		}
	}
	if s.Last != start.Unix()+5 || s.Days["2026-12-21"] != 3 {
		t.Fatal("invalid interval changed usage")
	}
}

func TestOfflineTrackAndReconnect(t *testing.T) {
	f := sample()
	inv, err := groups(manifest{Files: []artifact{f}})
	if err != nil {
		t.Fatal(err)
	}
	now := time.Date(2026, 12, 15, 10, 0, 0, 0, time.UTC)
	p := policy{Revision: 1, Issued: now.Unix() - 60, Expires: now.Unix() + 3600, Games: []string{f.Game}}
	var ack atomic.Int32
	a, _ := testAgent(t, func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		switch r.URL.Path {
		case "/api/v1/agent/policy":
			json.NewEncoder(w).Encode(p)
		case "/api/v1/agent/policy/ack":
			var receipt struct{ Days map[string]int }
			if json.NewDecoder(r.Body).Decode(&receipt) != nil || receipt.Days["2026-12-15"] != 10 {
				t.Error("incorrect usage")
			}
			ack.Add(1)
			fmt.Fprint(w, "{}")
		default:
			t.Error("unexpected request")
		}
	})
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
	if err = save(filepath.Join(a.state, "play.json"), playState{Policy: p}); err != nil {
		t.Fatal(err)
	}
	var samples atomic.Int32
	es := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Method != "GET" || r.URL.Path != "/runningGame" {
			t.Error("unexpected frontend action")
		}
		if samples.Add(1) > 4 {
			w.WriteHeader(201)
			fmt.Fprint(w, `{"msg":"NO GAME RUNNING"}`)
			return
		}
		json.NewEncoder(w).Encode(runningGame{file, "gb"})
	}))
	defer es.Close()
	offline := agent{roms: a.roms, state: a.state}
	n, err := offline.trackPlay(knulli{endpoint: es.URL}, func() time.Time { return now }, func(d time.Duration) { now = now.Add(d) })
	if err != nil || n != 10 || ack.Load() != 0 {
		t.Fatalf("tracking %d %v", n, err)
	}
	raw, err := os.ReadFile(filepath.Join(a.state, "play.json"))
	if err != nil || strings.Contains(string(raw), "Moon") {
		t.Fatal("unexpected state")
	}
	if err = a.refreshPolicy(); err != nil || ack.Load() != 1 {
		t.Fatalf("reconnect %v", err)
	}
}
