package main

import (
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"sync/atomic"
	"testing"
)

func TestInventoryRecovery(t *testing.T) {
	for _, scenario := range []string{"recover", "missing", "extra", "edited", "symlink", "wrong revision", "reassigned", "changed hash", "busy", "existing", "race", "empty"} {
		t.Run(scenario, func(t *testing.T) {
			f := sample()
			m := manifest{Revision: 2, Files: []artifact{f}}
			if scenario == "empty" {
				m.Files = nil
			}
			var reads, checks atomic.Int32
			var state string
			a, _ := testAgent(t, func(w http.ResponseWriter, r *http.Request) {
				if r.Method != "GET" || r.URL.Path != "/api/v1/agent/manifest" {
					t.Error("unexpected transfer or report")
					w.WriteHeader(400)
					return
				}
				w.Header().Set("Content-Type", "application/json")
				reply := m
				if reads.Add(1) == 2 {
					switch scenario {
					case "reassigned":
						reply.Revision++
					case "changed hash":
						other := f
						other.SHA = randomKey()
						reply.Files = []artifact{other}
					case "race":
						if err := os.WriteFile(state, []byte("prior"), 0600); err != nil {
							t.Error(err)
						}
					}
				}
				json.NewEncoder(w).Encode(reply)
			})
			state = filepath.Join(a.state, "inventory.json")
			es := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				if r.Method != "GET" || r.URL.Path != "/runningGame" {
					t.Error("unexpected menu request")
				}
				if checks.Add(1) == 3 && scenario == "busy" {
					w.WriteHeader(200)
					return
				}
				w.WriteHeader(201)
				fmt.Fprint(w, `{"msg":"NO GAME RUNNING"}`)
			}))
			defer es.Close()
			a.adapter = knulli{endpoint: es.URL}
			dir := filepath.Join(a.roms.Name(), "gb", "RetroHarbor-"+f.Game)
			if err := os.MkdirAll(dir, 0755); err != nil {
				t.Fatal(err)
			}
			file := filepath.Join(dir, "Moon.gb")
			write := func(name, data string) {
				t.Helper()
				if err := os.WriteFile(name, []byte(data), 0600); err != nil {
					t.Fatal(err)
				}
			}
			revision := int64(2)
			switch scenario {
			case "missing":
			case "edited":
				write(file, "edited")
			case "symlink":
				other := filepath.Join(a.roms.Name(), "other")
				write(other, "abcdef")
				if err := os.Symlink(other, file); err != nil {
					t.Fatal(err)
				}
			default:
				write(file, "abcdef")
			}
			switch scenario {
			case "existing":
				write(state, "prior")
			case "extra":
				write(filepath.Join(dir, "custom.txt"), "keep")
			case "wrong revision":
				revision++
			}
			n, err := a.recoverInventory(revision)
			data, readErr := os.ReadFile(state)
			if scenario == "recover" {
				var recovered inventory
				if n != 1 || err != nil || readErr != nil || json.Unmarshal(data, &recovered) != nil || recovered[f.Game].Files["Moon.gb"] != f {
					t.Fatalf("recovery failed %d %v", n, err)
				}
				if _, err = a.recoverInventory(revision); err == nil {
					t.Fatal("replaced existing inventory")
				}
				a.adapter = simulator{state: a.state}
				if out, err := a.apply(m); err != nil || len(out) != 0 {
					t.Fatal("reconciliation after recovery", err)
				}
			} else {
				if err == nil || n != 0 {
					t.Fatal("unsafe recovery")
				}
				if scenario == "existing" || scenario == "race" {
					if string(data) != "prior" {
						t.Fatal("replaced existing inventory")
					}
				} else if !os.IsNotExist(readErr) {
					t.Fatal("created inventory on failure")
				}
			}
			if scenario == "edited" || scenario == "extra" {
				want, name := "edited", file
				if scenario == "extra" {
					want, name = "keep", filepath.Join(dir, "custom.txt")
				}
				if b, e := os.ReadFile(name); e != nil || string(b) != want {
					t.Fatal("modified user data")
				}
			}
		})
	}
}
