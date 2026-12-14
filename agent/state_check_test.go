package main

import (
	"os"
	"path/filepath"
	"testing"
)

func TestStateDirectory(t *testing.T) {
	base := t.TempDir()
	path := filepath.Join(base, "state")
	if checkStateDirectory(path) == nil {
		t.Fatal("missing directory accepted")
	}
	if err := os.Mkdir(path, 0700); err != nil {
		t.Fatal(err)
	}
	for _, mode := range []os.FileMode{0777, 0750, 0500, 0700} {
		if err := os.Chmod(path, mode); err != nil {
			t.Fatal(err)
		}
		if err := checkStateDirectory(path); (err == nil) != (mode == 0700) {
			t.Fatalf("mode %o: %v", mode, err)
		}
		if info, err := os.Stat(path); err != nil || info.Mode().Perm() != mode {
			t.Fatal("changed existing directory")
		}
	}
	link := filepath.Join(base, "link")
	if err := os.Symlink(path, link); err != nil {
		t.Fatal(err)
	}
	for _, p := range []string{link, link + "/"} {
		if checkStateDirectory(p) == nil {
			t.Fatal("symlink accepted")
		}
	}
	if entries, err := os.ReadDir(path); err != nil || len(entries) != 0 {
		t.Fatal("check wrote state")
	}
}
