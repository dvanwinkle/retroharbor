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
	if err := a.preflightNative(native, inventory{}); err != errPlatform {
		t.Fatalf("a missing megadrive folder must stop the install, got %v", err)
	}
	if err := a.roms.Mkdir("megadrive", 0755); err != nil {
		t.Fatal(err)
	}
	if err := a.preflightNative(native, inventory{}); err != nil {
		t.Fatal(err)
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
