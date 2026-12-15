package main

import (
	"encoding/json"
	"os"
	"path/filepath"
	"testing"
)

func TestDestinationBinding(t *testing.T) {
	dir := t.TempDir()
	root, err := os.OpenRoot(dir)
	if err != nil {
		t.Fatal(err)
	}
	defer root.Close()
	a := agent{state: t.TempDir(), roms: root}
	if err = a.bindDestination("sim", false); err != nil {
		t.Fatal(err)
	}
	a.identity.Token = randomKey()
	if err = a.persist(); err != nil {
		t.Fatal(err)
	}
	raw, err := os.ReadFile(filepath.Join(a.state, "identity.json"))
	if err != nil {
		t.Fatal(err)
	}
	var restart agent
	restart.roms = root
	if json.Unmarshal(raw, &restart.identity) != nil || restart.bindDestination("sim", false) != nil {
		t.Fatal("restart failed")
	}
	if restart.bindDestination("knulli", false) == nil {
		t.Fatal("adapter changed")
	}
	other, err := os.OpenRoot(t.TempDir())
	if err != nil {
		t.Fatal(err)
	}
	defer other.Close()
	restart.roms = other
	for _, confirm := range []bool{true, false} {
		if restart.bindDestination("sim", confirm) == nil {
			t.Fatal("destination changed")
		}
	}
}

func TestLegacyBinding(t *testing.T) {
	root, err := os.OpenRoot(t.TempDir())
	if err != nil {
		t.Fatal(err)
	}
	defer root.Close()
	a := agent{state: t.TempDir(), roms: root, identity: identity{Token: randomKey()}}
	inv, err := groups(manifest{Files: []artifact{sample()}})
	if err != nil {
		t.Fatal(err)
	}
	if err = save(filepath.Join(a.state, "inventory.json"), inv); err != nil {
		t.Fatal(err)
	}
	orphan := agent{state: a.state, roms: root}
	if orphan.bindDestination("sim", false) == nil {
		t.Fatal("reused orphaned inventory")
	}
	if a.bindDestination("sim", false) == nil || a.bindDestination("sim", true) == nil {
		t.Fatal("adopted missing content")
	}
	for _, b := range inv {
		dir := filepath.Join(root.Name(), b.Target)
		if err = os.MkdirAll(dir, 0755); err != nil {
			t.Fatal(err)
		}
		name := filepath.Join(dir, "Moon.gb")
		if err = os.WriteFile(name, []byte("edited"), 0600); err != nil {
			t.Fatal(err)
		}
		if a.bindDestination("sim", true) == nil {
			t.Fatal("adopted modified content")
		}
		if err = os.WriteFile(name, []byte("abcdef"), 0600); err != nil {
			t.Fatal(err)
		}
	}
	if err = a.bindDestination("sim", true); err != nil {
		t.Fatal(err)
	}
	if a.identity.Destination == "" {
		t.Fatal("missing binding")
	}
}
