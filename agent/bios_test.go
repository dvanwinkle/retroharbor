package main

import (
	"fmt"
	"net/http"
	"os"
	"strings"
	"testing"
)

const syntheticBiosList = `systems = {
    "demo": { "name": "Demo", "biosFiles": [ { "md5": "%s", "file": "bios/demo.bin" },
                                             { "file": "bios/sub/two.rom", "md5": "%s" },
                                             { "md5": "%s", "file": "bios/kept.bin" },
                                             { "md5": "%s", "file": "bios/../escape.bin" } ] },
}`

func TestKnulliInstallsOnlyFirmwareItLists(t *testing.T) {
	files := map[string][]byte{
		"demo.bin":    []byte("synthetic demo firmware"),
		"sub/two.rom": []byte("synthetic second firmware"),
		"kept.bin":    []byte("synthetic firmware from the server"),
		"wrong.bin":   []byte("synthetic firmware nobody lists"),
	}
	list := fmt.Sprintf(syntheticBiosList, md5sum(files["demo.bin"]), strings.ToUpper(md5sum(files["sub/two.rom"])),
		md5sum(files["kept.bin"]), md5sum(files["demo.bin"]))
	known := knownBios([]byte(list))
	if len(known) != 3 || known["../escape.bin"] != nil || !known["sub/two.rom"][md5sum(files["sub/two.rom"])] {
		t.Fatalf("parsed %v", known)
	}

	var items []extra
	ids := map[string]string{}
	for name, body := range files {
		id := randomKey()[:32]
		ids[id] = name
		items = append(items, extra{id, "bios", randomKey(), name, checksum(body)})
	}
	// A listed path whose bytes are not the ones KNULLI expects.
	mismatch := extra{randomKey()[:32], "bios", randomKey(), "demo.bin", checksum([]byte("other bytes"))}
	ids[mismatch.ID] = "mismatch"
	downloads := map[string]int{}
	a, _ := testAgent(t, func(w http.ResponseWriter, r *http.Request) {
		id := strings.TrimPrefix(r.URL.Path, "/api/v1/agent/assets/")
		downloads[ids[id]]++
		if ids[id] == "mismatch" {
			fmt.Fprint(w, "other bytes")
			return
		}
		w.Write(files[ids[id]])
	})
	dir := t.TempDir()
	root, err := os.OpenRoot(dir)
	if err != nil {
		t.Fatal(err)
	}
	defer root.Close()
	a.bios, a.knownBios = root, known
	if err := root.WriteFile("kept.bin", []byte("the owner's own firmware"), 0644); err != nil {
		t.Fatal(err)
	}

	if err := a.extras(append([]extra{mismatch}, items...)); err != nil {
		t.Fatal(err)
	}
	if got, _ := root.ReadFile("demo.bin"); string(got) != string(files["demo.bin"]) {
		t.Fatalf("demo.bin = %q", got)
	}
	if got, _ := root.ReadFile("sub/two.rom"); string(got) != string(files["sub/two.rom"]) {
		t.Fatalf("sub/two.rom = %q", got)
	}
	if got, _ := root.ReadFile("kept.bin"); string(got) != "the owner's own firmware" {
		t.Fatalf("existing firmware was replaced: %q", got)
	}
	if _, err := root.Stat("wrong.bin"); err == nil || downloads["wrong.bin"] != 0 {
		t.Fatal("unlisted firmware must not be downloaded or installed")
	}
	if downloads["kept.bin"] != 0 {
		t.Fatal("existing firmware must not be downloaded again")
	}
}
