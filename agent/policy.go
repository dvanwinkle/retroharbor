package main

import (
	"encoding/json"
	"errors"
	"log"
	"os"
	"path/filepath"
	"slices"
	"time"
)

type limits struct{ Daily, Weekly, Start, School, Weekend int }
type policy struct {
	Revision, Issued, Expires, Extension int64
	Rules                                limits
	Games                                []string
}
type playState struct {
	Policy policy
	Last   int64
	Days   map[string]int
}

func (a *agent) loadPlay() (playState, error) {
	var state playState
	b, err := os.ReadFile(filepath.Join(a.state, "play.json"))
	if err == nil {
		err = json.Unmarshal(b, &state)
	}
	if state.Days == nil {
		state.Days = map[string]int{}
	}
	return state, err
}
func (a *agent) refreshPolicy() error {
	var p policy
	if err := a.call("policy", nil, &p); err != nil {
		return err
	}
	if p.Revision == 0 {
		return nil
	}
	state, err := a.loadPlay()
	if err != nil && !errors.Is(err, os.ErrNotExist) {
		return err
	}
	if p.Revision < state.Policy.Revision || p.Issued < state.Policy.Issued || p.Expires <= p.Issued {
		return errors.New("stale policy")
	}
	state.Policy = p
	if err = save(filepath.Join(a.state, "play.json"), state); err != nil {
		return err
	}
	days := map[string]int{}
	for k, v := range state.Days {
		if k >= time.Unix(p.Issued, 0).UTC().AddDate(0, 0, -60).Format(time.DateOnly) {
			days[k] = v
		}
	}
	return a.call("policy/ack", map[string]any{"revision": p.Revision, "days": days}, &struct{}{})
}
func (s *playState) remaining(game string, now time.Time) int {
	p := s.Policy
	t := now.UTC()
	if p.Revision <= 0 || t.Unix() < s.Last || t.Unix() < p.Issued || t.Unix() >= p.Expires || !slices.Contains(p.Games, game) {
		return 0
	}
	if p.Extension > t.Unix() {
		return int(min(p.Expires, p.Extension) - t.Unix())
	}
	end := p.Rules.School
	if t.Weekday() == time.Saturday || t.Weekday() == time.Sunday {
		end = p.Rules.Weekend
	}
	if t.Hour() < p.Rules.Start || t.Hour() >= end {
		return 0
	}
	week := 0
	for offset := 0; offset <= (int(t.Weekday())+6)%7; offset++ {
		week += s.Days[t.AddDate(0, 0, -offset).Format(time.DateOnly)]
	}
	return max(0, min(int(p.Expires-t.Unix()), (end-t.Hour())*3600-t.Minute()*60-t.Second(), p.Rules.Daily*60-s.Days[t.Format(time.DateOnly)], p.Rules.Weekly*60-week))
}

// The simulator models a cooperative launch. It never kills an emulator.
func (a *agent) simulate(game string, seconds int) error {
	state, err := a.loadPlay()
	if err != nil {
		return err
	}
	if seconds < 1 || seconds > 86400 {
		return errors.New("invalid duration")
	}
	warned := false
	for seconds > 0 {
		now := time.Now().UTC()
		left := state.remaining(game, now)
		if left == 0 {
			return errors.New("play blocked by policy or unreliable clock")
		}
		if left <= 60 && !warned {
			log.Print("Save now. The session ends within one minute.")
			warned = true
		}
		n := min(seconds, left, 5)
		if left > 60 {
			n = min(n, left-60)
		}
		// Reserve the next interval before play so a crash cannot reset the budget.
		if _, err = state.recordInterval(now, now.Add(time.Duration(n)*time.Second)); err != nil {
			return err
		}
		if err = save(filepath.Join(a.state, "play.json"), state); err != nil {
			return err
		}
		time.Sleep(time.Duration(n) * time.Second)
		seconds -= n
	}
	return nil
}
