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

type knulli struct{ endpoint string }

func (k knulli) local(route string) (*http.Response, error) {
	return k.localRequest(http.MethodGet, route, "", nil)
}
func (k knulli) localRequest(method, route, contentType string, body io.Reader) (*http.Response, error) {
	if k.endpoint == "" {
		k.endpoint = "http://127.0.0.1:1234"
	}
	c := http.Client{Timeout: 3 * time.Second, Transport: &http.Transport{DisableKeepAlives: true}, CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }}
	req, err := http.NewRequest(method, k.endpoint+"/"+route, body)
	if err != nil {
		return nil, err
	}
	if contentType != "" {
		req.Header.Set("Content-Type", contentType)
	}
	return c.Do(req)
}
func (k knulli) status() string {
	r, err := k.local("runningGame")
	if err != nil {
		return "unreachable"
	}
	defer r.Body.Close()
	if r.StatusCode == 200 {
		return "busy-or-unknown"
	}
	raw, err := io.ReadAll(io.LimitReader(r.Body, 1025))
	var v struct{ Msg string }
	if err != nil || len(raw) > 1024 || r.StatusCode != 201 || json.Unmarshal(raw, &v) != nil || v.Msg != "NO GAME RUNNING" {
		return "unrecognized"
	}
	return "idle"
}
func (k knulli) idle() error {
	if k.status() != "idle" {
		return errBusy
	}
	return nil
}
func (k knulli) reload() error {
	// Artwork and firmware transfers can outlast the previous idle check.
	if err := k.idle(); err != nil {
		return err
	}
	r, err := k.local("reloadgames")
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
