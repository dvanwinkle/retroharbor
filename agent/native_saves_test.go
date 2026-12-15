package main

import (
	"encoding/json"
	"io"
	"net/http"
	"os"
	"path/filepath"
	"strings"
	"sync/atomic"
	"testing"
	"time"
)

func TestNativeSaveBackup(t *testing.T) {
	f := sample()
	binding, err := parseSaveBinding(f.Game + "=Moon.srm")
	if err != nil {
		t.Fatal(err)
	}
	for _, v := range []string{"bad=Moon.srm", f.Game + "=../Moon.srm", f.Game + "=Moon.gb"} {
		if _, err := parseSaveBinding(v); err == nil {
			t.Fatal("unsafe mapping")
		}
	}
	var calls atomic.Int32
	a, _ := testAgent(t, func(w http.ResponseWriter, r *http.Request) {
		data, err := io.ReadAll(r.Body)
		if err != nil || string(data) != "progress" || !strings.HasPrefix(r.URL.Path, "/api/v1/agent/saves/"+f.Game+"/") || r.URL.Query().Get("name") != "Moon.srm" {
			t.Error("unexpected upload")
		}
		calls.Add(1)
		w.Header().Set("Content-Type", "application/json")
		json.NewEncoder(w).Encode(map[string]string{"sha": checksum(data)})
	})
	a.nativeSaves = []saveBinding{binding}
	a.saves, err = os.OpenRoot(t.TempDir())
	if err != nil {
		t.Fatal(err)
	}
	defer a.saves.Close()
	journal := filepath.Join(a.state, "inventory.json")
	set := func(files ...artifact) {
		inv, err := groups(manifest{Files: files})
		if err != nil {
			t.Fatal(err)
		}
		if err = save(journal, inv); err != nil {
			t.Fatal(err)
		}
	}
	set(f)
	if err = os.MkdirAll(filepath.Join(a.roms.Name(), "gb", "RetroHarbor-"+f.Game), 0755); err != nil {
		t.Fatal(err)
	}
	if err = a.backup(); err != nil {
		t.Fatal(err)
	}
	dir := filepath.Join(a.saves.Name(), "gb")
	if err = os.Mkdir(dir, 0700); err != nil {
		t.Fatal(err)
	}
	write := func(name string) {
		dest := filepath.Join(dir, name)
		if err := os.WriteFile(dest, []byte("progress"), 0600); err != nil {
			t.Fatal(err)
		}
		past := time.Now().Add(-time.Minute)
		if err := os.Chtimes(dest, past, past); err != nil {
			t.Fatal(err)
		}
	}
	write("Other.srm")
	if err = os.Symlink("Other.srm", filepath.Join(dir, "Moon.srm")); err != nil {
		t.Fatal(err)
	}
	if a.backup() != conflict {
		t.Fatal("followed link")
	}
	if err = os.Remove(filepath.Join(dir, "Moon.srm")); err != nil {
		t.Fatal(err)
	}
	write("Moon.srm")
	other := sample()
	other.Path = "gb/moon.gbc"
	set(f, other)
	if a.backup() != conflict {
		t.Fatal("accepted ambiguous save")
	}
	set(f)
	busy := filepath.Join(a.state, "running")
	if err = os.WriteFile(busy, nil, 0600); err != nil {
		t.Fatal(err)
	}
	if a.backup() != errBusy {
		t.Fatal("captured while busy")
	}
	if err = os.Remove(busy); err != nil {
		t.Fatal(err)
	}
	if calls.Load() != 0 {
		t.Fatal("premature upload")
	}
	for range 2 {
		if err = a.backup(); err != nil {
			t.Fatal(err)
		}
	}
	if calls.Load() != 1 {
		t.Fatal("expected exactly one backup")
	}
}
