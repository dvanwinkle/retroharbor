package main

import (
	"bytes"

	"golang.org/x/sys/unix"
)

func filesystemType(path string) string {
	var st unix.Statfs_t
	if unix.Statfs(path, &st) != nil {
		return "unknown"
	}
	name, _, _ := bytes.Cut(st.Fstypename[:], []byte{0})
	return string(name)
}
