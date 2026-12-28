package main

import (
	"crypto/md5"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"sync/atomic"
	"testing"
)

func TestNativeMetadata(t *testing.T) {
	for _, scenario := range []string{"fill", "busy", "wrong path", "bad hash", "ignored post", "concurrent edit", "changed history", "edited file", "default name"} {
		t.Run(scenario, func(t *testing.T) {
			f := sample()
			data := []byte(`{"title":"Server name","description":"Server text","developer":"Studio","genre":"Puzzle","players":4,"favorite":"false"}`)
			item := extra{ID: randomKey()[:32], Kind: "json", SHA: checksum(data), Game: f.Game}
			if scenario == "bad hash" {
				item.SHA = randomKey()
			}
			m := manifest{Revision: 1, Files: []artifact{f}, Assets: []extra{item}}
			a, _ := testAgent(t, func(w http.ResponseWriter, r *http.Request) {
				if r.Method != "GET" {
					t.Error("unexpected server write")
				}
				switch r.URL.Path {
				case "/api/v1/agent/manifest":
					w.Header().Set("Content-Type", "application/json")
					json.NewEncoder(w).Encode(m)
				case "/api/v1/agent/assets/" + item.ID:
					w.Write(data)
				default:
					t.Error("unexpected API path")
				}
			})
			inv, err := groups(m)
			if err != nil {
				t.Fatal(err)
			}
			if err = save(filepath.Join(a.state, "inventory.json"), inv); err != nil {
				t.Fatal(err)
			}
			dir := filepath.Join(a.roms.Name(), inv[f.Game].Target)
			if err = os.MkdirAll(dir, 0755); err != nil {
				t.Fatal(err)
			}
			file := filepath.Join(dir, "Moon.gb")
			contents := "abcdef"
			if scenario == "edited file" {
				contents = "edited"
			}
			if err = os.WriteFile(file, []byte(contents), 0600); err != nil {
				t.Fatal(err)
			}
			id := fmt.Sprintf("%x", md5.Sum([]byte(file)))
			var posted, reads atomic.Int32
			es := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				if r.URL.Path == "/runningGame" {
					if scenario == "busy" && reads.Load() > 0 {
						w.WriteHeader(200)
						return
					}
					w.WriteHeader(201)
					fmt.Fprint(w, `{"msg":"NO GAME RUNNING"}`)
					return
				}
				if r.URL.Path != "/systems/gb/games/"+id {
					t.Error("unexpected frontend route")
					return
				}
				if r.Method == "POST" {
					posted.Add(1)
					var patch map[string]string
					want := 3
					if scenario == "default name" {
						want = 4
					}
					if r.Header.Get("Content-Type") != "application/json" || json.NewDecoder(r.Body).Decode(&patch) != nil || len(patch) != want || patch["players"] != "4" || patch["developer"] != "Studio" || patch["genre"] != "Puzzle" || want == 4 && patch["name"] != "Server name" {
						t.Error("unsafe patch")
					}
					return
				}
				reads.Add(1)
				fields := map[string]string{"systemName": "gb", "path": file, "id": id, "name": "Custom", "desc": "Personal", "favorite": "true", "playcount": "8"}
				if scenario == "default name" {
					fields["name"] = "Moon"
				}
				if scenario == "concurrent edit" && reads.Load() > 1 {
					fields["developer"] = "New local value"
				}
				if scenario == "wrong path" {
					fields["path"] = "other"
				}
				if posted.Load() > 0 && scenario == "default name" {
					fields["name"] = "Server name"
				}
				if posted.Load() > 0 && scenario != "ignored post" {
					fields["developer"] = "Studio"
					fields["genre"] = "Puzzle"
					fields["players"] = "4"
				}
				if posted.Load() > 0 && scenario == "changed history" {
					fields["playcount"] = "0"
				}
				json.NewEncoder(w).Encode(fields)
			}))
			defer es.Close()
			k := knulli{endpoint: es.URL}
			report, previewErr := a.checkMetadata(k)
			if posted.Load() != 0 {
				t.Fatal("preview wrote metadata")
			}
			if scenario == "edited file" {
				// Skipped by the sync too, so it must not hold up other games.
				if previewErr != nil || report != (metadataReport{}) {
					t.Fatal("read details for a changed game")
				}
			} else if scenario == "bad hash" || scenario == "wrong path" {
				if previewErr == nil || report != (metadataReport{}) {
					t.Fatal("unsafe preview")
				}
			} else if want := (metadataReport{GamesChecked: 1, GamesToUpdate: 1, FieldsToFill: 3, PreservedFields: 2}); scenario == "default name" {
				if previewErr != nil || report != (metadataReport{GamesChecked: 1, GamesToUpdate: 1, FieldsToFill: 4, PreservedFields: 1}) {
					t.Fatalf("preview %+v %v", report, previewErr)
				}
			} else if previewErr != nil || report != want {
				t.Fatalf("preview %+v %v", report, previewErr)
			}
			reads.Store(0)
			n, err := a.fillMetadata(k)
			filled := scenario == "fill" || scenario == "default name"
			wantPost := filled || scenario == "ignored post" || scenario == "changed history"
			if (err == nil) != (filled || scenario == "edited file") || (n == 1) != filled || (posted.Load() == 1) != wantPost {
				t.Fatalf("count %d posts %d err %v", n, posted.Load(), err)
			}
			if scenario == "fill" {
				report, previewErr = a.checkMetadata(k)
				if previewErr != nil || report != (metadataReport{GamesChecked: 1, MatchingFields: 3, PreservedFields: 2}) || posted.Load() != 1 {
					t.Fatal("incorrect post-fill preview")
				}
				if n, err = a.fillMetadata(k); err != nil || n != 0 || posted.Load() != 1 {
					t.Fatal("reapplied metadata")
				}
			}
		})
	}
}

func TestPlayerMetadataPreservesLocalValues(t *testing.T) {
	for _, tc := range []struct {
		local, data, want string
		fail              bool
	}{
		{"", `{}`, "", false},
		{"", `{"players":1}`, "", false},
		{"1-2", `{"players":4}`, "", false},
		{"", `{"players":128}`, "128", false},
		{"", `{"players":129}`, "", true},
		{"", `{"players":0}`, "", true},
	} {
		file := "/games/sample.gb"
		id := fmt.Sprintf("%x", md5.Sum([]byte(file)))
		es := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
			if r.Method != "GET" {
				t.Error("unexpected write")
			}
			if r.URL.Path == "/runningGame" {
				w.WriteHeader(201)
				fmt.Fprint(w, `{"msg":"NO GAME RUNNING"}`)
				return
			}
			json.NewEncoder(w).Encode(map[string]string{"systemName": "gb", "path": file, "id": id, "players": tc.local})
		}))
		plan, err := (knulli{endpoint: es.URL}).planMetadata("gb", file, []byte(tc.data))
		es.Close()
		if (err != nil) != tc.fail || plan.patch["players"] != tc.want || (tc.local != "" && plan.preserved != 1) {
			t.Fatalf("%+v %v %v", tc, plan, err)
		}
	}
}
