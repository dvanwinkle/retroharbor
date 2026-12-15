package main

import (
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func TestPrivateRebootMarker(t *testing.T) {
	const first = "00000000-0000-4000-8000-000000000001"
	const second = "00000000-0000-4000-8000-000000000002"
	dir := t.TempDir()
	if err := os.Chmod(dir, 0700); err != nil {
		t.Fatal(err)
	}
	reject := func(action, boot string) {
		t.Helper()
		if _, err := testPersistence(dir, action, boot); err == nil {
			t.Fatal("accepted invalid verification")
		}
	}
	reject("start", "")
	reject("../", first)
	if err := os.Chmod(dir, 0755); err != nil {
		t.Fatal(err)
	}
	reject("start", first)
	if err := os.Chmod(dir, 0700); err != nil {
		t.Fatal(err)
	}
	msg, err := testPersistence(dir, "start", first)
	if err != nil || strings.Contains(msg, first) {
		t.Fatal("start failed", err)
	}
	code := msg[strings.LastIndex(msg, " ")+1:]
	if !proofPattern.MatchString(code) {
		t.Fatal("bad code")
	}
	reject(code, first)
	reject(strings.Repeat("0", 32), second)
	if _, err = testPersistence(dir, code, second); err != nil {
		t.Fatal(err)
	}
	entries, err := os.ReadDir(dir)
	if err != nil || len(entries) != 1 {
		t.Fatal("unexpected writes")
	}
	file := filepath.Join(dir, entries[0].Name())
	data, err := os.ReadFile(file)
	if err != nil || strings.Contains(string(data), first) {
		t.Fatal("invalid marker")
	}
	if err = os.Rename(file, file+".old"); err != nil {
		t.Fatal(err)
	}
	reject(code, second)
	if err = os.Symlink(filepath.Base(file)+".old", file); err != nil {
		t.Fatal(err)
	}
	reject(code, second)
	if err = os.Remove(file); err != nil {
		t.Fatal(err)
	}
	if err = os.WriteFile(file, []byte(strings.Repeat("0", 64)), 0600); err != nil {
		t.Fatal(err)
	}
	reject(code, second)
}
