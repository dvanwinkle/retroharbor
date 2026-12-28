package main

import (
	"encoding/json"
	"os"
	"path/filepath"
	"testing"
)

func TestKnulliUsesItsOwnSystemFolders(t *testing.T) {
	a, _ := testAgent(t, nil)
	f := sample()
	f.Path = "genesis/Sonic.md"
	m := manifest{Revision: 1, Files: []artifact{f}}

	desktop, err := a.bundles(m)
	if err != nil || desktop[f.Game].Target != "genesis/RetroHarbor-"+f.Game {
		t.Fatalf("desktop target %+v, %v", desktop, err)
	}

	a.adapter = knulli{}
	native, err := a.bundles(m)
	if err != nil || native[f.Game].Target != "megadrive/RetroHarbor-"+f.Game {
		t.Fatalf("native target %+v, %v", native, err)
	}
	if err := a.roms.Mkdir("gb", 0755); err != nil {
		t.Fatal(err)
	}
	if out, err := a.plan(native, inventory{}, false); err != nil || out[f.Game] != noFolder {
		t.Fatalf("a missing megadrive folder must skip the game, got %v %v", out, err)
	}
	if err := a.roms.Mkdir("megadrive", 0755); err != nil {
		t.Fatal(err)
	}
	if out, err := a.plan(native, inventory{}, false); err != nil || len(out) != 0 {
		t.Fatal(out, err)
	}

	// A saved inventory with the KNULLI folder still loads for later syncs.
	saved := filepath.Join(t.TempDir(), "inventory.json")
	raw, _ := json.Marshal(native)
	if err := os.WriteFile(saved, raw, 0600); err != nil {
		t.Fatal(err)
	}
	loaded, err := readInventory(saved)
	if err != nil || loaded[f.Game].Target != native[f.Game].Target {
		t.Fatalf("reloaded %+v, %v", loaded, err)
	}
}

func TestKnulliSkipsGamesTheOwnerAlreadyHas(t *testing.T) {
	for _, tc := range []struct {
		name, place, contents string
		skipped               bool
	}{
		{"same file", "Moon (USA).gb", "abcdef", true},
		{"same file in a subfolder", "Owned/Moon.gb", "abcdef", true},
		{"different bytes", "Moon.gb", "abcxyz", false},
		{"managed copy", "RetroHarbor-x/Moon.gb", "abcdef", false},
		{"hidden folder", ".partial-x/Moon.gb", "abcdef", false},
		{"too deep", "a/b/c/Moon.gb", "abcdef", false},
		{"linked file", "link", "", false},
		{"nothing there", "", "", false},
	} {
		t.Run(tc.name, func(t *testing.T) {
			a, _ := testAgent(t, nil)
			a.adapter = knulli{}
			f := sample()
			m := manifest{Revision: 1, Files: []artifact{f}}
			sys := filepath.Join(a.roms.Name(), "gb")
			if err := os.MkdirAll(sys, 0755); err != nil {
				t.Fatal(err)
			}
			switch tc.place {
			case "":
			case "link":
				outside := filepath.Join(t.TempDir(), "Moon.gb")
				os.WriteFile(outside, []byte("abcdef"), 0600)
				os.Symlink(outside, filepath.Join(sys, "Moon.gb"))
			default:
				dest := filepath.Join(sys, tc.place)
				os.MkdirAll(filepath.Dir(dest), 0755)
				os.WriteFile(dest, []byte(tc.contents), 0600)
			}
			got, err := a.bundles(m)
			if _, kept := got[f.Game]; err != nil || kept == tc.skipped {
				t.Fatalf("kept=%v err=%v", kept, err)
			}
		})
	}

	// A game made of several files is always copied.
	a, _ := testAgent(t, nil)
	a.adapter = knulli{}
	disc, track := sample(), sample()
	disc.Path, track.Path, track.Game = "psx/Moon.cue", "psx/Moon.bin", disc.Game
	os.MkdirAll(filepath.Join(a.roms.Name(), "psx"), 0755)
	os.WriteFile(filepath.Join(a.roms.Name(), "psx", "Moon.cue"), []byte("abcdef"), 0600)
	got, err := a.bundles(manifest{Revision: 1, Files: []artifact{disc, track}})
	if _, kept := got[disc.Game]; err != nil || !kept {
		t.Fatal("multi-file games are not skipped")
	}
}
