package main

import (
	"encoding/json"
	"fmt"
	"net/http"
	"path/filepath"
	"testing"
	"time"
)

func TestOfflineBudget(t *testing.T) {
	now := time.Date(2026, 12, 15, 19, 59, 30, 0, time.UTC)
	s := playState{Policy: policy{Revision: 1, Issued: now.Unix() - 3600, Expires: now.Unix() + 86400*7, Rules: limits{30, 60, 7, 20, 22}, Games: []string{"game"}}, Days: map[string]int{}}
	if s.remaining("game", now) != 30 || s.remaining("other", now) > 0 {
		t.Fatal("schedule or list ignored")
	}
	s.Days["2026-12-14"] = 3590
	if s.remaining("game", now) != 10 {
		t.Fatal("weekly budget ignored")
	}
	s.Days["2026-12-15"] = 1800
	if s.remaining("game", now) != 0 {
		t.Fatal("daily budget ignored")
	}
	s.Policy.Extension = now.Unix() + 900
	if s.remaining("game", now) != 900 || s.remaining("game", now.Add(time.Hour)) > 0 {
		t.Fatal("extension")
	}
	s.Last = now.Unix() + 1
	a := agent{state: t.TempDir()}
	if err := save(filepath.Join(a.state, "play.json"), s); err != nil {
		t.Fatal(err)
	}
	loaded, err := a.loadPlay()
	if err != nil || loaded.remaining("game", now) > 0 || loaded.remaining("game", now.AddDate(0, 0, 8)) > 0 {
		t.Fatal("rollback or expired clock allowed")
	}
}

func TestOfflineDecisionBoundaries(t *testing.T) {
	now := time.Date(2026, 12, 15, 19, 59, 30, 0, time.UTC)
	s := playState{Policy: policy{Revision: 1, Issued: now.Unix() - 60, Expires: now.Unix() + 3600, Rules: limits{30, 60, 7, 20, 22}, Games: []string{"game"}}, Days: map[string]int{}}
	check := func(game, rule, boundary string, seconds int) {
		t.Helper()
		if got := s.evaluate(game, now); got != (playDecision{rule, boundary, seconds}) {
			t.Fatalf("got %+v want %s %s %d", got, rule, boundary, seconds)
		}
	}
	check("game", "would-allow", "schedule", 30)
	s.Days["2026-12-15"] = 1790
	check("game", "would-allow", "daily-budget", 10)
	s.Days["2026-12-14"] = 1805
	check("game", "would-allow", "weekly-budget", 5)
	s.Days["2026-12-14"] = 1810
	check("game", "would-block", "weekly-budget", 0)
	now = now.Add(30 * time.Second)
	check("game", "would-block", "schedule", 0)
	s.Policy.Extension = now.Unix() + 300
	check("game", "would-allow", "extension-end", 300)
	check("other", "would-block", "game-list", 0)
	s.Policy.Expires = now.Unix() + 15
	check("game", "would-allow", "policy-expiry", 15)
}

// Rules older than the stored ones stop a sync, and the owner is told why.
func TestStaleRulesAreReported(t *testing.T) {
	now := time.Now().Unix()
	applied, reports := int64(1), []string{}
	a, _ := testAgent(t, func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		switch r.URL.Path {
		case "/api/v1/agent/heartbeat":
			fmt.Fprintf(w, `{"id":"test","state":"approved","revision":2,"applied":%d}`, applied)
		case "/api/v1/agent/policy":
			json.NewEncoder(w).Encode(policy{Revision: 3, Issued: now, Expires: now + 60})
		case "/api/v1/agent/report":
			var report struct{ Status, Detail string }
			json.NewDecoder(r.Body).Decode(&report)
			reports = append(reports, report.Status+": "+report.Detail)
			fmt.Fprint(w, "{}")
		default:
			t.Error("unexpected request", r.URL.Path)
		}
	})
	stored := playState{Policy: policy{Revision: 4, Issued: now - 60, Expires: now}}
	if err := save(filepath.Join(a.state, "play.json"), stored); err != nil {
		t.Fatal(err)
	}
	if err := a.tick(); err == nil || len(reports) != 1 || reports[0] != "failed: stale policy" {
		t.Fatalf("err=%v reports=%v", err, reports)
	}
	applied = 2
	if err := a.tick(); err == nil || len(reports) != 1 {
		t.Fatalf("nothing is waiting to sync, err=%v reports=%v", err, reports)
	}
}
