package main

import (
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"sync/atomic"
	"testing"
)

func TestRestoreLateLaunchAndLostReceipt(t *testing.T) {
	data := []byte("earlier progress")
	job := snapshot{Game: randomKey(), ID: randomKey()[:32], Name: "Moon.srm", SHA: checksum(data)}
	var downloads, acks atomic.Int32
	var busy atomic.Bool
	es := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path != "/runningGame" {
			t.Error("unexpected frontend action")
		}
		if busy.Load() {
			w.WriteHeader(200)
			return
		}
		w.WriteHeader(201)
		fmt.Fprint(w, `{"msg":"NO GAME RUNNING"}`)
	}))
	defer es.Close()
	const base = "/api/v1/agent/restores"
	a, _ := testAgent(t, func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		switch r.URL.Path {
		case base:
			json.NewEncoder(w).Encode([]snapshot{job})
		case base + "/" + job.ID:
			if downloads.Add(1) == 1 {
				busy.Store(true)
			}
			w.Write(data)
		case base + "/" + job.ID + "/ack":
			if acks.Add(1) == 1 {
				w.WriteHeader(503)
				return
			}
			fmt.Fprint(w, `{"ok":true}`)
		default:
			t.Error("unexpected endpoint")
		}
	})
	a.adapter = knulli{endpoint: es.URL}
	a.saves = a.roms
	if err := a.restore(); err != errBusy || acks.Load() != 0 {
		t.Fatal("published during play", err)
	}
	if _, err := a.saves.Lstat("RetroHarbor-Restores"); !os.IsNotExist(err) {
		t.Fatal("wrote during play")
	}
	busy.Store(false)
	if err := a.restore(); err == nil || acks.Load() != 1 {
		t.Fatal("ignored lost receipt")
	}
	if err := a.restore(); err != nil || acks.Load() != 2 || downloads.Load() != 2 {
		t.Fatal("failed local retry", err)
	}
	dest := filepath.Join("RetroHarbor-Restores", job.Game, job.ID, job.Name)
	if err := a.saves.WriteFile(dest, []byte("changed progress"), 0600); err != nil {
		t.Fatal(err)
	}
	if err := a.restore(); !errors.Is(err, conflict) || acks.Load() != 2 || downloads.Load() != 2 {
		t.Fatal("accepted edited copy", err)
	}
}
