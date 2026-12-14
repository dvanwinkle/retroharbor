package main

import (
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
