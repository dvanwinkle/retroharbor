package main

import (
	"crypto/sha256"
	"crypto/x509"
	"encoding/json"
	"errors"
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

func testAgent(t *testing.T, handler http.HandlerFunc) (*agent, *httptest.Server) {
	t.Helper()
	s := httptest.NewTLSServer(handler)
	t.Cleanup(s.Close)
	roots := x509.NewCertPool()
	roots.AddCert(s.Certificate())
	pin := fmt.Sprintf("%x", sha256.Sum256(s.Certificate().RawSubjectPublicKeyInfo))
	c, err := connect([]string{"https://127.0.0.1:1", s.URL}, pin, roots, false)
	if err != nil {
		t.Fatal(err)
	}
	c.token = randomKey()
	state := t.TempDir()
	volume, err := os.MkdirTemp(os.Getenv("RETROHARBOR_TEST_VOLUME"), ".harbor-transfer-*")
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		if err := os.RemoveAll(volume); err != nil {
			t.Error(err)
		}
	})
	root, err := os.OpenRoot(volume)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { root.Close() })
	return &agent{connection: c, state: state, roms: root, adapter: simulator{state}}, s
}
func sample() artifact {
	return artifact{randomKey()[:32], "gb/Moon.gb", fmt.Sprintf("%x", sha256.Sum256([]byte("abcdef"))), randomKey(), 6}
}
func TestInterrupted(t *testing.T) {
	f := sample()
	var calls atomic.Int32
	a, _ := testAgent(t, func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("ETag", "\""+f.SHA+"\"")
		if calls.Add(1) == 1 {
			w.Header().Set("Content-Length", "6")
			fmt.Fprint(w, "abc")
			return
		}
		if r.Header.Get("Range") != "bytes=3-" {
			t.Error("missing range")
		}
		w.Header().Set("Content-Length", "3")
		w.Header().Set("Content-Range", "bytes 3-5/6")
		w.WriteHeader(206)
		fmt.Fprint(w, "def")
	})
	m := manifest{Revision: 1, Files: []artifact{f}}
	target := "gb/RetroHarbor-" + f.Game
	busy := filepath.Join(a.state, "running")
	if err := os.WriteFile(busy, nil, 0600); err != nil {
		t.Fatal(err)
	}
	if _, err := a.apply(m); !errors.Is(err, errBusy) || calls.Load() != 0 {
		t.Fatal("must defer")
	}
	os.Remove(busy)
	if _, err := a.apply(m); err == nil {
		t.Fatal("short read accepted")
	}
	if _, err := a.roms.Stat(target); !os.IsNotExist(err) {
		t.Fatal("published partial")
	}
	if _, err := a.apply(m); err != nil {
		t.Fatal(err)
	}
	if _, err := a.apply(m); err != nil || calls.Load() != 2 {
		t.Fatal("duplicate transfer", err)
	}
	file := target + "/user.gb"
	if err := a.roms.WriteFile(file, []byte("private"), 0600); err != nil {
		t.Fatal(err)
	}
	if out, err := a.apply(manifest{Revision: 2}); err != nil || out[f.Game] != changed {
		t.Fatal("moved unmanaged files", out, err)
	}
	if b, _ := a.roms.ReadFile(file); string(b) != "private" {
		t.Fatal("lost user content")
	}
	a.roms.Remove(file)
	if out, err := a.apply(manifest{Revision: 2}); err != nil || len(out) != 0 {
		t.Fatal(err)
	}
	if _, err := a.roms.Stat(target); !os.IsNotExist(err) {
		t.Fatal("managed copy still active")
	}
}
func TestTrustAndIntegrity(t *testing.T) {
	f := sample()
	var requests atomic.Int32
	a, s := testAgent(t, func(w http.ResponseWriter, r *http.Request) {
		requests.Add(1)
		if strings.HasSuffix(r.URL.Path, "redirect") {
			http.Redirect(w, r, "/unexpected", 302)
			return
		}
		w.Header().Set("ETag", "\""+f.SHA+"\"")
		fmt.Fprint(w, "broken")
	})
	if _, err := a.request("redirect", nil, 0); err == nil || requests.Load() != 1 {
		t.Fatal("redirect followed")
	}
	if _, err := a.apply(manifest{Revision: 1, Files: []artifact{f}}); err == nil {
		t.Fatal("checksum mismatch accepted")
	}
	bad, _ := connect([]string{s.URL}, randomKey(), a.client.Transport.(*http.Transport).TLSClientConfig.RootCAs, false)
	bad.token = randomKey()
	if _, err := bad.request("manifest", nil, 0); err == nil || requests.Load() != 2 {
		t.Fatal("credentials leaked")
	}
	if _, err := connect([]string{"http://example.org"}, randomKey(), nil, false); err == nil {
		t.Fatal("HTTP accepted")
	}
	for _, p := range []string{"../bad", "/bad", "gb/../bad", "gb/x\\y"} {
		f.Path = p
		if _, err := groups(manifest{Revision: 1, Files: []artifact{f}}); err == nil {
			t.Fatal("unsafe path accepted")
		}
	}
}

func TestDesktopLease(t *testing.T) {
	dir := t.TempDir()
	d := desktop{dir}
	if d.idle() == nil {
		t.Fatal("no idle lease")
	}
	lease := filepath.Join(dir, "idle")
	if err := os.WriteFile(lease, nil, 0600); err != nil {
		t.Fatal(err)
	}
	if err := d.idle(); err != nil {
		t.Fatal(err)
	}
	stale := time.Now().Add(-time.Minute)
	if err := os.Chtimes(lease, stale, stale); err != nil {
		t.Fatal(err)
	}
	if d.idle() == nil {
		t.Fatal("stale lease")
	}
}

func TestFrontendContract(t *testing.T) {
	for _, tc := range []struct {
		code int
		body string
		idle bool
	}{
		{201, `{"msg":"NO GAME RUNNING"}`, true},
		{200, `{"game":"synthetic"}`, false},
		{201, `{"msg":"NO GAME RUNNING"} error`, false},
		{403, "", false}, {302, "", false},
	} {
		t.Run(fmt.Sprint(tc.code, tc.idle), func(t *testing.T) {
			var reload atomic.Int32
			server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				switch r.URL.Path {
				case "/runningGame":
					w.WriteHeader(tc.code)
					fmt.Fprint(w, tc.body)
				case "/reloadgames":
					reload.Add(1)
					w.WriteHeader(200)
				default:
					t.Error("unsupported action")
				}
			}))
			defer server.Close()
			adapter := knulli{endpoint: server.URL}
			if (adapter.idle() == nil) != tc.idle {
				t.Fatal("unsafe idle decision")
			}
			if reload.Load() != 0 {
				t.Fatal("status mutated frontend")
			}
			if tc.idle {
				if err := adapter.reload(); err != nil || reload.Load() != 1 {
					t.Fatal("refresh failed")
				}
			} else if !errors.Is(adapter.reload(), errBusy) || reload.Load() != 0 {
				t.Fatal("reload bypassed idle check")
			}
		})
	}
}

func TestRestoreCopy(t *testing.T) {
	body := []byte("synthetic earlier save")
	a, _ := testAgent(t, func(w http.ResponseWriter, r *http.Request) { w.Write(body) })
	a.saves = a.roms
	item := snapshot{Game: randomKey(), Name: "Test.sav", SHA: checksum(body), ID: randomKey()[:32]}
	if err := a.saves.WriteFile(item.Name, []byte("active"), 0600); err != nil {
		t.Fatal(err)
	}
	for i := 0; i < 2; i++ {
		if err := a.copyVersion(item); err != nil {
			t.Fatal(err)
		}
	}
	got, err := a.saves.ReadFile(item.Name)
	if err != nil || string(got) != "active" {
		t.Fatal("active save was changed")
	}
	copyName := filepath.Join("RetroHarbor-Restores", item.Game, item.ID, item.Name)
	if err = a.saves.WriteFile(copyName, []byte("edited"), 0600); err != nil {
		t.Fatal(err)
	}
	if !errors.Is(a.copyVersion(item), conflict) {
		t.Fatal("local edit not protected")
	}
}

// Simulate play starting after publication, between the last deployment
// check and the frontend refresh. The next poll must reuse verified files.
func TestKnulliLateLaunch(t *testing.T) {
	f := sample()
	var downloads, checks, reloads, indexReads atomic.Int32
	reports := make(chan string, 8)
	a, _ := testAgent(t, func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		switch r.URL.Path {
		case "/api/v1/agent/heartbeat":
			fmt.Fprint(w, `{"id":"test","state":"approved","revision":1}`)
		case "/api/v1/agent/policy":
			fmt.Fprint(w, "{}")
		case "/api/v1/agent/manifest":
			json.NewEncoder(w).Encode(manifest{Revision: 1, Files: []artifact{f}})
		case "/api/v1/agent/report":
			var report struct{ Status, Detail string }
			if err := json.NewDecoder(r.Body).Decode(&report); err != nil {
				t.Error(err)
			}
			if (report.Detail != "") != (report.Status == "failed") {
				t.Error("a failed report carries its reason, others none")
			}
			reports <- report.Status
			fmt.Fprint(w, "{}")
		case "/api/v1/agent/files/" + f.ID:
			downloads.Add(1)
			w.Header().Set("ETag", `"`+f.SHA+`"`)
			fmt.Fprint(w, "abcdef")
		default:
			t.Error("unexpected server request")
			w.WriteHeader(404)
		}
	})
	es := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		switch r.URL.Path {
		case "/runningGame":
			if _, err := a.roms.Lstat("gb/RetroHarbor-" + f.Game); err == nil && checks.Add(1) == 2 {
				w.WriteHeader(200)
				return
			}
			w.WriteHeader(201)
			fmt.Fprint(w, `{"msg":"NO GAME RUNNING"}`)
		case "/systems/gb/games":
			if reloads.Load() != 2 {
				t.Error("read index before accepted refresh")
			}
			switch indexReads.Add(1) {
			case 1:
				fmt.Fprint(w, "[]")
			case 2:
				fmt.Fprint(w, "invalid")
			default:
				json.NewEncoder(w).Encode([]map[string]string{{"systemName": "gb", "path": filepath.Join(a.roms.Name(), "gb", "RetroHarbor-"+f.Game, "Moon.gb")}})
			}
		case "/reloadgames":
			if reloads.Add(1) == 1 {
				w.WriteHeader(503)
				return
			}
			w.WriteHeader(200)
		default:
			t.Error("unexpected frontend request")
			w.WriteHeader(404)
		}
	}))
	defer es.Close()
	if err := a.roms.Mkdir("gb", 0755); err != nil {
		t.Fatal(err)
	}
	a.adapter = knulli{endpoint: es.URL}
	for i, want := range []string{"deferred", "failed", "deferred", "deferred", "applied"} {
		// Each poll starts fresh like a separate -once invocation.
		settle = 0
		a = &agent{state: a.state, roms: a.roms, adapter: a.adapter, connection: a.connection, identity: a.identity, autoFill: true}
		err := a.tick()
		if (err != nil) != (want == "failed") || len(reports) != 2 || <-reports != "downloading" || <-reports != want || downloads.Load() != 1 || int(reloads.Load()) != min(i, 2) {
			t.Fatalf("expected %s, err=%v downloads=%d reloads=%d", want, err, downloads.Load(), reloads.Load())
		}
	}
}

// A game list that stays unreadable is reported after a few polls, not forever deferred.
func TestUnreadableIndexFailsAfterPatience(t *testing.T) {
	f := sample()
	reports := make(chan string, 4)
	a, _ := testAgent(t, func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		switch r.URL.Path {
		case "/api/v1/agent/heartbeat":
			fmt.Fprint(w, `{"id":"test","state":"approved","revision":1}`)
		case "/api/v1/agent/policy":
			fmt.Fprint(w, "{}")
		case "/api/v1/agent/manifest":
			json.NewEncoder(w).Encode(manifest{Revision: 1, Files: []artifact{f}})
		case "/api/v1/agent/report":
			var report struct{ Status string }
			json.NewDecoder(r.Body).Decode(&report)
			if report.Status != "downloading" {
				reports <- report.Status
			}
			fmt.Fprint(w, "{}")
		default:
			w.Header().Set("ETag", `"`+f.SHA+`"`)
			fmt.Fprint(w, "abcdef")
		}
	})
	es := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch r.URL.Path {
		case "/runningGame":
			w.WriteHeader(201)
			fmt.Fprint(w, `{"msg":"NO GAME RUNNING"}`)
		case "/systems/gb/games":
			w.WriteHeader(404)
		}
	}))
	defer es.Close()
	if err := a.roms.Mkdir("gb", 0755); err != nil {
		t.Fatal(err)
	}
	a.adapter = knulli{endpoint: es.URL}
	want := []string{}
	for range indexPatience {
		want = append(want, "deferred")
	}
	want = append(want, "failed", "deferred")
	for _, status := range want {
		err := a.tick()
		if got := <-reports; got != status || (err != nil) != (status == "failed") {
			t.Fatalf("expected %s, got %s (err=%v)", status, got, err)
		}
	}
}

func TestFillRetriesUntilFrontendIsReady(t *testing.T) {
	settle = 0
	busy := true
	a, _ := testAgent(t, func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		json.NewEncoder(w).Encode(manifest{Revision: 1})
	})
	es := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if busy {
			w.WriteHeader(200)
			return
		}
		w.WriteHeader(201)
		fmt.Fprint(w, `{"msg":"NO GAME RUNNING"}`)
	}))
	defer es.Close()
	inv, err := groups(manifest{Revision: 1})
	if err != nil {
		t.Fatal(err)
	}
	if err = save(filepath.Join(a.state, "inventory.json"), inv); err != nil {
		t.Fatal(err)
	}
	a.adapter = knulli{endpoint: es.URL}
	a.fillTries = fillRetries
	a.fill()
	if a.fillTries != fillRetries-1 {
		t.Fatal("a failed fill should be retried", a.fillTries)
	}
	busy = false
	a.fill()
	if a.fillTries != 0 {
		t.Fatal("a successful fill should stop retrying", a.fillTries)
	}
	busy = true
	a.fillTries = fillRetries
	for range fillRetries {
		a.fill()
	}
	if a.fillTries != 0 {
		t.Fatal("retries should run out", a.fillTries)
	}
}
