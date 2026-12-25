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

func TestCheckPlaying(t *testing.T) {
	now := time.Date(2026, 12, 15, 12, 0, 0, 0, time.UTC)
	f := sample()
	inv, err := groups(manifest{Files: []artifact{f}})
	if err != nil {
		t.Fatal(err)
	}
	for _, tc := range []struct {
		scenario, status, rule string
		fail                   bool
	}{
		{"idle", "idle", "not-evaluated", false}, {"unknown", "unmatched", "not-evaluated", false},
		{"allowed", "verified", "would-allow", false}, {"budget", "verified", "would-block", false}, {"expired", "verified", "expired", false},
		{"rollback", "verified", "clock-unreliable", false}, {"absent", "verified", "unavailable", false},
		{"modified", "", "", true}, {"exited", "", "", true}, {"malformed", "", "", true},
	} {
		t.Run(tc.scenario, func(t *testing.T) {
			root, err := os.OpenRoot(t.TempDir())
			if err != nil {
				t.Fatal(err)
			}
			defer root.Close()
			a := agent{state: t.TempDir(), roms: root}
			if err = save(filepath.Join(a.state, "inventory.json"), inv); err != nil {
				t.Fatal(err)
			}
			dir := filepath.Join(root.Name(), inv[f.Game].Target)
			if err = os.MkdirAll(dir, 0755); err != nil {
				t.Fatal(err)
			}
			file := filepath.Join(dir, "Moon.gb")
			content := "abcdef"
			if tc.scenario == "modified" {
				content = "edited"
			}
			if err = os.WriteFile(file, []byte(content), 0600); err != nil {
				t.Fatal(err)
			}
			s := playState{Policy: policy{Revision: 1, Issued: now.Unix() - 60, Expires: now.Unix() + 60, Rules: limits{30, 60, 7, 20, 22, ""}, Games: []string{f.Game}}, Days: map[string]int{}}
			switch tc.scenario {
			case "budget":
				s.Days[now.Format(time.DateOnly)] = 1800
			case "expired":
				s.Policy.Expires = now.Unix()
			case "rollback":
				s.Last = now.Unix() + 60
			case "unknown":
				file = filepath.Join(root.Name(), "gb", "Moon.gb")
			}
			stateFile := filepath.Join(a.state, "play.json")
			if tc.scenario != "absent" {
				if err = save(stateFile, s); err != nil {
					t.Fatal(err)
				}
			}
			before, _ := os.ReadFile(stateFile)
			var calls atomic.Int32
			es := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, req *http.Request) {
				if req.Method != "GET" || req.URL.Path != "/runningGame" {
					t.Error("unexpected action")
				}
				if tc.scenario == "idle" || tc.scenario == "exited" && calls.Add(1) > 1 {
					w.WriteHeader(201)
					fmt.Fprint(w, `{"msg":"NO GAME RUNNING"}`)
					return
				}
				if tc.scenario == "malformed" {
					fmt.Fprint(w, "{}")
					return
				}
				json.NewEncoder(w).Encode(runningGame{file, "gb"})
			}))
			defer es.Close()
			r, err := a.checkPlaying(knulli{endpoint: es.URL}, func() time.Time { return now })
			if (err != nil) != tc.fail || r.Status != tc.status || r.CachedRule != tc.rule || r.Enforced {
				t.Fatalf("%+v %v", r, err)
			}
			switch tc.scenario {
			case "allowed":
				if r.Boundary != "policy-expiry" || r.RemainingSeconds != 60 {
					t.Fatalf("wrong allowance %+v", r)
				}
			case "budget":
				if r.Boundary != "daily-budget" || r.RemainingSeconds != 0 {
					t.Fatalf("wrong budget %+v", r)
				}
			default:
				if r.Boundary != "" || r.RemainingSeconds != 0 {
					t.Fatal("reported unverified allowance")
				}
			}
			after, _ := os.ReadFile(stateFile)
			if string(before) != string(after) {
				t.Fatal("policy changed")
			}
			output, _ := json.Marshal(r)
			if strings.Contains(string(output), f.Game) || strings.Contains(string(output), "Moon") {
				t.Fatal("report leaked game data")
			}
		})
	}
}
