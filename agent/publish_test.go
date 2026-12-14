package main

import (
	"errors"
	"os"
	"testing"
)

func TestExclusivePublication(t *testing.T) {
	directory, err := os.MkdirTemp(os.Getenv("RETROHARBOR_TEST_VOLUME"), ".harbor-test-*")
	if err != nil {
		t.Fatal(err)
	}
	defer os.RemoveAll(directory)
	root, err := os.OpenRoot(directory)
	if err != nil {
		t.Fatal(err)
	}
	defer root.Close()
	data := []byte("synthetic first version")
	if err = publishCopy(root, "sample.sav", data, checksum(data)); err != nil {
		t.Fatal(err)
	}
	second := []byte("conflicting version")
	if err = publishCopy(root, "sample.sav", second, checksum(second)); !errors.Is(err, os.ErrExist) {
		t.Fatalf("expected conflict: %v", err)
	}
	actual, err := root.ReadFile("sample.sav")
	if err != nil || string(actual) != string(data) {
		t.Fatal("original changed")
	}
	if err = root.Mkdir("stage", 0700); err != nil {
		t.Fatal(err)
	}
	if err = publishSibling(root, "stage", "installed"); err != nil {
		t.Fatal(err)
	}
	if err = root.Mkdir("other", 0700); err != nil {
		t.Fatal(err)
	}
	if err = publishSibling(root, "other", "installed"); !errors.Is(err, os.ErrExist) {
		t.Fatalf("directory conflict: %v", err)
	}
	if err = publishSibling(root, "other", "../escape"); err == nil {
		t.Fatal("unsafe destination")
	}
}
