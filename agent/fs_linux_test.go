package main

import "testing"

func TestFilesystemNames(t *testing.T) {
	for magic, want := range map[uint32]string{0xEF53: "ext", 0x2011BAB0: "exfat", 0x01021994: "tmpfs", 0x858458f6: "ramfs"} {
		if filesystemNames[magic] != want {
			t.Fatalf("%x: got %q, want %q", magic, filesystemNames[magic], want)
		}
	}
	if got := filesystemType("/proc"); got != "other" {
		t.Fatalf("procfs reported %q", got)
	}
}
