package main

import (
	"os"
	"path/filepath"
	"testing"
)

func TestDirectoryFilesystem(t *testing.T) {
	base := t.TempDir()
	if got := directoryFilesystem(base); got == "missing" || got == "not-directory" || got == "unknown" || got == "" {
		t.Fatalf("existing directory reported %q", got)
	}
	if got := directoryFilesystem(filepath.Join(base, "absent")); got != "missing" {
		t.Fatalf("absent directory reported %q", got)
	}
	file := filepath.Join(base, "file")
	if err := os.WriteFile(file, nil, 0600); err != nil {
		t.Fatal(err)
	}
	link := filepath.Join(base, "link")
	if err := os.Symlink(base, link); err != nil {
		t.Fatal(err)
	}
	for _, p := range []string{file, link, link + "/"} {
		if got := directoryFilesystem(filepath.Clean(p)); got != "not-directory" {
			t.Fatalf("%s reported %q", filepath.Base(p), got)
		}
	}
}

func TestFilesystemReport(t *testing.T) {
	if _, ok := filesystems("")["State"]; ok {
		t.Fatal("state reported without -state")
	}
	state := t.TempDir()
	report := filesystems(state + "/")
	if report["State"] != directoryFilesystem(state) || report["Root"] == "" {
		t.Fatalf("unexpected report %v", report)
	}
	for _, label := range []string{"Userdata", "ROMs", "Saves", "BIOS", "System"} {
		if report[label] == "" {
			t.Fatalf("%s missing from report", label)
		}
	}
	if entries, err := os.ReadDir(state); err != nil || len(entries) != 0 {
		t.Fatal("probe wrote state")
	}
}
