package main

import (
	"bytes"
	"crypto/md5"
	"encoding/json"
	"fmt"
	"image"
	"image/png"
	"io"
	"maps"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"testing"
	"time"
)

// handheld is a KNULLI agent with a server and a menu that keeps details.
type handheld struct {
	*agent
	t        *testing.T
	m        manifest
	data     map[string][]byte            // by file or asset ID
	menu     map[string]map[string]string // by path
	reject   string                       // a field or "image" the menu ignores
	fetched  int                          // details and covers
	requests int
}

func newHandheld(t *testing.T) *handheld {
	t.Helper()
	settle = 0
	h := &handheld{t: t, data: map[string][]byte{}, menu: map[string]map[string]string{}}
	h.agent, _ = testAgent(t, func(w http.ResponseWriter, r *http.Request) {
		h.requests++
		route := strings.TrimPrefix(r.URL.Path, "/api/v1/agent/")
		if id, ok := strings.CutPrefix(route, "assets/"); ok {
			h.fetched++
			w.Write(h.data[id])
			return
		}
		if id, ok := strings.CutPrefix(route, "files/"); ok {
			w.Header().Set("ETag", `"`+checksum(h.data[id])+`"`)
			w.Header().Set("Content-Length", fmt.Sprint(len(h.data[id])))
			w.Write(h.data[id])
			return
		}
		w.Header().Set("Content-Type", "application/json")
		json.NewEncoder(w).Encode(h.m)
	})
	es := httptest.NewServer(http.HandlerFunc(h.serveMenu))
	t.Cleanup(es.Close)
	h.adapter = knulli{endpoint: es.URL}
	h.autoFill = true
	if err := h.roms.Mkdir("gb", 0755); err != nil {
		t.Fatal(err)
	}
	return h
}

func (h *handheld) serveMenu(w http.ResponseWriter, r *http.Request) {
	parts := strings.Split(strings.Trim(r.URL.Path, "/"), "/")
	switch {
	case parts[0] == "runningGame":
		w.WriteHeader(201)
		fmt.Fprint(w, `{"msg":"NO GAME RUNNING"}`)
	case parts[0] == "reloadgames":
		files, _ := filepath.Glob(filepath.Join(h.roms.Name(), "gb", "RetroHarbor-*", "*"))
		before := h.menu
		h.menu = map[string]map[string]string{}
		for _, file := range files {
			if h.menu[file] = before[file]; before[file] == nil {
				h.menu[file] = map[string]string{"systemName": "gb", "path": file, "id": fmt.Sprintf("%x", md5.Sum([]byte(file))), "name": stem(filepath.Base(file))}
			}
		}
	case len(parts) == 3:
		json.NewEncoder(w).Encode(slices.Collect(maps.Values(h.menu)))
	default:
		for file, fields := range h.menu {
			if fields["id"] != parts[3] {
				continue
			}
			images := filepath.Join(h.roms.Name(), "gb", "images")
			cover := filepath.Join(images, stem(filepath.Base(file))+"-image.png")
			body, _ := io.ReadAll(r.Body)
			switch {
			case len(parts) == 4 && r.Method == "GET":
				json.NewEncoder(w).Encode(fields)
			case len(parts) == 4:
				var patch map[string]string
				json.Unmarshal(body, &patch)
				delete(patch, h.reject)
				maps.Copy(fields, patch)
			case r.Method == "GET":
				http.ServeFile(w, r, cover)
			case h.reject != "image":
				os.MkdirAll(images, 0755)
				os.WriteFile(cover, body, 0600)
				fields["image"] = "/images"
			}
			return
		}
		w.WriteHeader(404)
	}
}

// add assigns a game with details and a cover.
func (h *handheld) add(number, size int) artifact {
	h.t.Helper()
	contents := bytes.Repeat([]byte{byte(number)}, size)
	f := artifact{randomKey()[:32], fmt.Sprintf("gb/Game %d.gb", number), checksum(contents), randomKey(), int64(size)}
	h.data[f.ID] = contents
	h.m.Files = append(h.m.Files, f)
	h.offer(f, "json", fmt.Appendf(nil, `{"title":"Title %d","description":"About %d","developer":" "}`, number, number))
	var cover bytes.Buffer
	if err := png.Encode(&cover, image.NewGray(image.Rect(0, 0, number, 1))); err != nil {
		h.t.Fatal(err)
	}
	h.offer(f, "png", cover.Bytes())
	return f
}

func (h *handheld) offer(f artifact, kind string, data []byte) {
	h.m.Assets = slices.DeleteFunc(h.m.Assets, func(e extra) bool { return e.Game == f.Game && e.Kind == kind })
	item := extra{ID: randomKey()[:32], Kind: kind, Game: f.Game, SHA: checksum(data)}
	h.data[item.ID] = data
	h.m.Assets = append(h.m.Assets, item)
}

func (h *handheld) file(f artifact) string { return filepath.Join(h.roms.Name(), place(f)) }

// age makes every game look as if it was written long before it was read.
func (h *handheld) age() {
	h.t.Helper()
	when := time.Now().Add(-time.Hour)
	for _, f := range h.m.Files {
		if err := os.Chtimes(h.file(f), when, when); err != nil {
			h.t.Fatal(err)
		}
	}
}

// sync is one finished assignment and what it cost.
func (h *handheld) sync() (skips, int64, int) {
	h.t.Helper()
	h.m.Revision++
	h.hashed, h.fetched, h.requests = 0, 0, 0
	out, err := h.apply(h.m)
	if err != nil {
		h.t.Fatal(err)
	}
	h.fillTries = fillRetries
	h.fill()
	return out, h.hashed, h.fetched
}

func (h *handheld) editCache(edit func(*cache)) {
	h.t.Helper()
	h.openCache()
	edit(h.cache)
	h.cache.dirty = true
	h.closeCache()
}

// The scenario of issue 44: 20 MB installed, one 1 MB game added, 42 details
// and covers. Before the cache this read 64 MB and fetched all 42.
func TestAddingAGameReadsAndFetchesOnlyThatGame(t *testing.T) {
	const size = 1 << 20
	h := newHandheld(t)
	for number := range 20 {
		h.add(number+1, size)
	}
	h.sync()
	h.age()
	h.sync()

	added := h.add(21, size)
	out, read, fetched := h.sync()
	t.Logf("read %d MB, fetched %d details and covers in %d requests", read/size, fetched, h.requests)
	if len(out) != 0 || !h.has(place(added)) || h.menu[h.file(added)]["name"] != "Title 21" || h.menu[h.file(added)]["image"] == "" {
		t.Fatal("game, details or cover missing", out)
	}
	// Twice before it is published. Details and covers read it again here,
	// because a file written just before cannot be told apart by time. A real
	// sync waits a few seconds first, so there one of the two is enough.
	if read > 4*size || fetched != 2 || h.requests > 5 {
		t.Fatalf("read %d bytes, fetched %d, %d requests", read, fetched, h.requests)
	}
	h.age()
	h.sync()
	if _, read, fetched = h.sync(); read != 0 || fetched != 0 {
		t.Fatalf("nothing new, but read %d bytes and fetched %d", read, fetched)
	}
}

func TestChangedFileIsReadAgain(t *testing.T) {
	h := newHandheld(t)
	f := h.add(1, 100)
	h.sync()
	h.age()
	h.sync()
	edited := bytes.Repeat([]byte("x"), 100)
	info, err := os.Stat(h.file(f))
	if err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(h.file(f), edited, 0600); err != nil {
		t.Fatal(err)
	}
	if out, _, _ := h.sync(); out[f.Game] != changed {
		t.Fatal("missed a new time", out)
	}

	// The same size and time hide a change until the file's turn to be read.
	if err := os.WriteFile(h.file(f), h.data[f.ID], 0600); err != nil {
		t.Fatal(err)
	}
	h.age()
	h.sync()
	if info, err = os.Stat(h.file(f)); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(h.file(f), edited, 0600); err != nil {
		t.Fatal(err)
	}
	if err := os.Chtimes(h.file(f), info.ModTime(), info.ModTime()); err != nil {
		t.Fatal(err)
	}
	if out, _, _ := h.sync(); len(out) != 0 {
		t.Fatal("read a file that looked unchanged", out)
	}
	h.editCache(func(c *cache) {
		s := c.Files[place(f)]
		s.Checked -= int64(recheckAfter / time.Second)
		c.Files[place(f)] = s
	})
	if out, _, _ := h.sync(); out[f.Game] != changed {
		t.Fatal("no full check when due", out)
	}

	// Removing a game always reads it first, so the changed one stays.
	h.editCache(func(c *cache) {
		s := c.Files[place(f)]
		s.SHA = f.SHA
		c.Files[place(f)] = s
	})
	h.m.Files, h.m.Assets = nil, nil
	if out, _, _ := h.sync(); out[f.Game] != changed {
		t.Fatal("moved a changed game", out)
	}
	if data, err := os.ReadFile(h.file(f)); err != nil || !bytes.Equal(data, edited) {
		t.Fatal("lost a changed game")
	}
}

func TestDamagedCacheOnlyCostsAFullCheck(t *testing.T) {
	h := newHandheld(t)
	h.add(1, 100)
	h.sync()
	h.age()
	h.sync()
	inventory := filepath.Join(h.state, "inventory.json")
	before, err := os.ReadFile(inventory)
	if err != nil {
		t.Fatal(err)
	}
	outside := filepath.Join(t.TempDir(), "outside")
	for name, damage := range map[string]func() error{
		"missing":   func() error { return nil },
		"cut short": func() error { return os.WriteFile(h.cacheFile(), []byte(`{"Files":{"gb`), 0600) },
		"other":     func() error { return os.WriteFile(h.cacheFile(), []byte(`{"Files":{"gb":7}}`), 0600) },
		"null":      func() error { return os.WriteFile(h.cacheFile(), []byte(`null`), 0600) },
		"linked":    func() error { return os.Symlink(outside, h.cacheFile()) },
	} {
		if err := os.Remove(h.cacheFile()); err != nil {
			t.Fatal(err)
		}
		if err := damage(); err != nil {
			t.Fatal(err)
		}
		if out, read, _ := h.sync(); len(out) != 0 || read != 100 {
			t.Fatalf("%s: skipped %v, read %d", name, out, read)
		}
		if _, read, fetched := h.sync(); read != 0 || fetched != 0 {
			t.Fatalf("%s: cache was not rebuilt", name)
		}
	}
	if _, err := os.Lstat(outside); !os.IsNotExist(err) {
		t.Fatal("wrote through a link")
	}
	if after, err := os.ReadFile(inventory); err != nil || !bytes.Equal(before, after) {
		t.Fatal("changed the inventory")
	}
}

func TestFailedOrLostDetailsAreFetchedAgain(t *testing.T) {
	h := newHandheld(t)
	f := h.add(1, 100)
	fields := func() map[string]string { return h.menu[h.file(f)] }

	h.reject = "desc"
	if _, _, fetched := h.sync(); fetched != 2 || h.fillTries == 0 || fields()["image"] == "" {
		t.Fatal("the menu refused the details", fetched, h.fillTries)
	}
	h.reject = ""
	h.age()
	if h.fetched = 0; h.fillTries > 0 {
		h.fill()
	}
	if h.fetched != 1 || h.fillTries != 0 || fields()["desc"] != "About 1" {
		t.Fatal("details not tried again", h.fetched, fields())
	}

	// The menu's game list is rebuilt without details. No sync is waiting.
	h.m.Revision = 1
	reset := func() {
		h.menu = map[string]map[string]string{}
		os.RemoveAll(filepath.Join(h.roms.Name(), "gb", "images"))
		h.serveMenu(httptest.NewRecorder(), httptest.NewRequest("GET", "/reloadgames", nil))
	}
	reset()
	h.reject = "image"
	if h.refillDue(time.Now()) {
		t.Fatal("looked again too soon")
	}
	if !h.refillDue(time.Now().Add(refillAfter + time.Second)) {
		t.Fatal("never looks again")
	}
	h.fillTries = fillRetries
	h.fill()
	if fields()["desc"] != "About 1" || fields()["name"] != "Title 1" || h.fillTries == 0 {
		t.Fatal("details not restored", fields())
	}
	h.reject, h.fetched = "", 0
	h.fill()
	if h.fetched != 1 || fields()["image"] == "" || h.fillTries != 0 {
		t.Fatal("cover not tried again", h.fetched)
	}

	// New details are fetched, and what the menu has by now is kept.
	h.offer(f, "json", []byte(`{"title":"Title 1","description":"Longer","genre":"Puzzle"}`))
	if _, _, fetched := h.sync(); fetched != 1 || fields()["genre"] != "Puzzle" || fields()["desc"] != "About 1" {
		t.Fatal("new details", fetched, fields())
	}
	// An image the owner has under that name is never replaced or fetched for.
	delete(fields(), "image")
	if _, _, fetched := h.sync(); fetched != 0 || fields()["image"] != "" {
		t.Fatal("fetched a cover that has no place")
	}
}

func TestDailyRefillRunsWithoutASync(t *testing.T) {
	h := newHandheld(t)
	f := h.add(1, 100)
	h.sync()
	h.age()
	h.sync()
	h.editCache(func(c *cache) { c.Filled = 0 })
	h.menu[h.file(f)]["desc"] = ""
	calls, _ := testAgent(t, func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		switch strings.TrimPrefix(r.URL.Path, "/api/v1/agent/") {
		case "heartbeat":
			fmt.Fprint(w, `{"id":"test","state":"approved","revision":1,"applied":1}`)
		case "policy":
			fmt.Fprint(w, "{}")
		case "manifest":
			json.NewEncoder(w).Encode(h.m)
		default:
			w.Write(h.data[strings.TrimPrefix(r.URL.Path, "/api/v1/agent/assets/")])
		}
	})
	h.connection = calls.connection
	if err := h.tick(); err != nil || h.menu[h.file(f)]["desc"] != "About 1" || h.fillTries != 0 {
		t.Fatal(err, h.menu[h.file(f)])
	}
}

// The owner's own copies are recognized without reading them each time.
func TestOwnCopiesAreReadOnce(t *testing.T) {
	h := newHandheld(t)
	f := h.add(1, 100)
	when := time.Now().Add(-time.Hour)
	write := func(name string, data []byte) {
		t.Helper()
		file := filepath.Join(h.roms.Name(), "gb", name)
		if err := os.WriteFile(file, data, 0600); err != nil {
			t.Fatal(err)
		}
		if err := os.Chtimes(file, when, when); err != nil {
			t.Fatal(err)
		}
	}
	write("Mine.gb", h.data[f.ID])
	write("Other.gb", bytes.Repeat([]byte("x"), 100))
	if _, read, _ := h.sync(); read != 200 || h.has(place(f)) {
		t.Fatal("own copy not recognized", read)
	}
	if _, read, _ := h.sync(); read != 0 || h.has(place(f)) {
		t.Fatal("own copies read again", read)
	}
	when = when.Add(10 * time.Second)
	write("Mine.gb", bytes.Repeat([]byte("y"), 100))
	if _, _, _ = h.sync(); !h.has(place(f)) {
		t.Fatal("own copy changed, but the game was not installed")
	}
	os.Remove(filepath.Join(h.roms.Name(), "gb", "Other.gb"))
	h.sync()
	h.openCache()
	defer h.closeCache()
	if _, ok := h.cache.Files["gb/Other.gb"]; ok || len(h.cache.Files) > 2 {
		t.Fatal("remembers files that are gone", h.cache.Files)
	}
}

type looks struct {
	size int64
	time time.Time
}

func (l looks) Name() string       { return "" }
func (l looks) Size() int64        { return l.size }
func (l looks) Mode() os.FileMode  { return 0 }
func (l looks) ModTime() time.Time { return l.time }
func (l looks) IsDir() bool        { return false }
func (l looks) Sys() any           { return nil }

func TestStampsAllowForCoarseTimes(t *testing.T) {
	at := time.Unix(1_000_001, 700_000_000)
	for _, tc := range []struct {
		name  string
		after time.Duration // when it was read, after it was written
		later looks
		known bool
	}{
		{"same", time.Minute, looks{size: 5, time: at}, true},
		{"rounded by a remount", time.Minute, looks{size: 5, time: time.Unix(1_000_000, 0)}, true},
		{"other size", time.Minute, looks{size: 6, time: at}, false},
		{"other time", time.Minute, looks{size: 5, time: at.Add(2 * time.Second)}, false},
		{"just written", time.Second, looks{size: 5, time: at}, false},
		{"clock was ahead", -time.Hour, looks{size: 5, time: at}, true},
	} {
		c := &cache{Files: map[string]stamp{}, due: map[string]bool{}, used: map[string]bool{}}
		now := looks{size: 5, time: at}
		c.remember("a", "sum", now, now, at.Add(tc.after))
		if _, known := c.known("a", tc.later); known != tc.known {
			t.Error(tc.name, known)
		}
		// A file that changed while it was read is never remembered.
		c.remember("a", "sum", now, looks{size: 5, time: at.Add(time.Nanosecond)}, at.Add(time.Minute))
		if len(c.Files) != 0 {
			t.Error(tc.name, "remembered a moving file")
		}
	}
}

func TestFullChecksAreSpreadOut(t *testing.T) {
	now := time.Now()
	c := &cache{Files: map[string]stamp{}, used: map[string]bool{}}
	const size = 32 << 20
	for n := range 100 {
		c.Files[fmt.Sprintf("%03d", n)] = stamp{size, 0, now.Add(-recheckAfter - time.Duration(100-n)*time.Second).Unix(), ""}
	}
	c.Files["new"] = stamp{size, 0, now.Unix(), ""}
	turn := func(revision int64) []string {
		c.due = map[string]bool{}
		c.recheck(revision, now)
		return slices.Sorted(maps.Keys(c.due))
	}
	first := turn(1)
	if !slices.Equal(first, []string{"000", "001", "002", "003", "004"}) {
		t.Fatal("not the oldest twentieth", first)
	}
	same := looks{size: size, time: time.Unix(0, 0)}
	for _, name := range first {
		c.remember(name, "", same, same, now)
	}
	if again := turn(1); len(again) != 0 {
		t.Fatal("a retry read more", again)
	}
	if next := turn(2); len(next) != 5 || next[0] != "005" {
		t.Fatal("no progress", next)
	}
	// A file larger than the allowance still gets its turn, alone.
	c.Files = map[string]stamp{"big": {1 << 40, 0, 1, ""}, "small": {1, 0, 2, ""}}
	if next := turn(3); !slices.Equal(next, []string{"big"}) {
		t.Fatal(next)
	}
}
