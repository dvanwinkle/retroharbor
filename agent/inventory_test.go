package main

import (
	"net/http"
	"os"
	"path/filepath"
	"testing"
)

func TestRejectDamagedInventoryBeforeRemoval(t *testing.T) {
	for _, scenario := range []string{"target", "stage", "game", "relative", "empty", "linked", "shared stage"} {
		t.Run(scenario, func(t *testing.T) {
			a, _ := testAgent(t, func(http.ResponseWriter, *http.Request) { t.Error("unexpected transfer") })
			f := sample()
			inv, err := groups(manifest{Files: []artifact{f}})
			if err != nil {
				t.Fatal(err)
			}
			b := inv[f.Game]
			switch scenario {
			case "target":
				b.Target = "gb/UserCollection"
			case "stage":
				b.Stage = "gb/Other"
			case "game":
				other := f
				other.Game = randomKey()
				b.Files["Moon.gb"] = other
			case "relative":
				delete(b.Files, "Moon.gb")
				b.Files["Other.gb"] = f
			case "empty":
				b.Files = nil
			case "shared stage":
				other := f
				other.Game = randomKey()
				inv[other.Game] = bundle{"gb/RetroHarbor-" + other.Game, b.Stage, map[string]artifact{"Moon.gb": other}}
			}
			inv[f.Game] = b
			dir := filepath.Join(a.roms.Name(), b.Target)
			if err = os.MkdirAll(dir, 0755); err != nil {
				t.Fatal(err)
			}
			for rel := range b.Files {
				if err = os.WriteFile(filepath.Join(dir, rel), []byte("abcdef"), 0600); err != nil {
					t.Fatal(err)
				}
			}
			journal := filepath.Join(a.state, "inventory.json")
			if scenario == "linked" {
				if err = os.Symlink("other.json", journal); err != nil {
					t.Fatal(err)
				}
				journal = filepath.Join(a.state, "other.json")
			}
			if err = save(journal, inv); err != nil {
				t.Fatal(err)
			}
			if _, err = a.apply(manifest{Revision: 2}); err != conflict {
				t.Fatalf("expected conflict, got %v", err)
			}
			if _, err = os.Stat(dir); err != nil {
				t.Fatal("archived folder")
			}
		})
	}
}
