package main

import (
	"errors"
	"path/filepath"
	"time"
)

var errSample = errors.New("unreliable play interval or expired policy")

// Use monotonic elapsed time to reject clock jumps. Attribute whole UTC
// seconds to their original dates, including extensions across midnight.
func (s *playState) recordInterval(start, end time.Time) (int, error) {
	delta := end.Unix() - start.Unix()
	elapsed := end.Sub(start)
	drift := elapsed - time.Duration(delta)*time.Second
	badClock := elapsed <= 0 || elapsed > 10*time.Second || delta <= 0 || delta > 10 || drift <= -time.Second || drift >= time.Second || start.Unix() < s.Last
	outsidePolicy := s.Policy.Revision <= 0 || start.Unix() < s.Policy.Issued || end.Unix() > s.Policy.Expires
	if badClock || outsidePolicy {
		return 0, errSample
	}
	amounts := map[string]int{}
	for sec := start.Unix(); sec < end.Unix(); sec++ {
		day := time.Unix(sec, 0).UTC().Format(time.DateOnly)
		amounts[day]++
		if s.Days[day] < 0 || s.Days[day] > 86400-amounts[day] {
			return 0, errSample
		}
	}
	for day, n := range amounts {
		s.Days[day] += n
	}
	s.Last = end.Unix()
	return int(delta), nil
}

// Foreground, opt-in observation only. Never infer usage across a reboot,
// unreachable frontend, changed game or missing sample.
func (a *agent) trackPlay(k knulli, now func() time.Time, sleep func(time.Duration)) (int, error) {
	current, err := k.running()
	if err != nil || current.Path == "" {
		return 0, errRunning
	}
	id, err := a.verifyRunning(k, current)
	if err != nil || id == "" {
		return 0, errRunning
	}
	s, err := a.loadPlay()
	if err != nil {
		return 0, errors.New("sync a valid player policy before tracking")
	}
	start := now()
	if s.Policy.Revision <= 0 || start.Unix() < s.Last || start.Unix() < s.Policy.Issued || start.Unix() >= s.Policy.Expires {
		return 0, errSample
	}
	total := 0
	for {
		sleep(5 * time.Second)
		next, err := k.running()
		if err != nil {
			return total, err
		}
		if next != current {
			return total, nil
		}
		end := now()
		n, err := s.recordInterval(start, end)
		if err != nil {
			return total, err
		}
		if err := save(filepath.Join(a.state, "play.json"), s); err != nil {
			return total, err
		}
		total += n
		start = end
	}
}
