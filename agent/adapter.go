package main

import (
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"os"
	"path/filepath"
	"time"
)

var errBusy = errors.New("frontend busy or unavailable")

type frontend interface {
	idle() error
	reload() error
}
type simulator struct{ state string }

func (s simulator) idle() error {
	if _, err := os.Lstat(filepath.Join(s.state, "running")); !errors.Is(err, os.ErrNotExist) {
		return errBusy
	}
	return nil
}
func (s simulator) reload() error { return save(filepath.Join(s.state, "refresh.json"), time.Now()) }

type knulli struct{}

func local(route string) (*http.Response, error) {
	c := http.Client{Timeout: 3 * time.Second, Transport: &http.Transport{DisableKeepAlives: true}, CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }}
	return c.Get("http://127.0.0.1:1234/" + route)
}
func (knulli) idle() error {
	r, err := local("runningGame")
	if err != nil {
		return errBusy
	}
	defer r.Body.Close()
	var v struct{ Msg string }
	if r.StatusCode != 201 || json.NewDecoder(io.LimitReader(r.Body, 1024)).Decode(&v) != nil || v.Msg != "NO GAME RUNNING" {
		return errBusy
	}
	return nil
}
func (knulli) reload() error {
	r, err := local("reloadgames")
	if err != nil {
		return err
	}
	defer r.Body.Close()
	if r.StatusCode != 200 {
		return errors.New("frontend refresh failed")
	}
	return nil
}

// A cooperating desktop launcher owns a short-lived idle lease and reload receipt.
type desktop struct{ state string }

func (d desktop) idle() error {
	info, err := os.Lstat(filepath.Join(d.state, "idle"))
	if err != nil || !info.Mode().IsRegular() || time.Since(info.ModTime()) < 0 || time.Since(info.ModTime()) > 10*time.Second {
		return errBusy
	}
	return nil
}
func (d desktop) reload() error {
	if err := d.idle(); err != nil {
		return err
	}
	id := randomKey()
	if err := save(filepath.Join(d.state, "reload.json"), id); err != nil {
		return err
	}
	for n := 0; n < 50; n++ {
		data, err := os.ReadFile(filepath.Join(d.state, "reloaded.json"))
		var receipt string
		if err == nil && json.Unmarshal(data, &receipt) == nil && receipt == id {
			return nil
		}
		time.Sleep(100 * time.Millisecond)
	}
	return errors.New("desktop launcher has not acknowledged reload")
}
