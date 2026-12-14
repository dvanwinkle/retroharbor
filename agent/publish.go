package main

import (
	"io/fs"
	"os"
	"path"
)

// Pin the directory and let the kernel decide if the destination exists.
// Never replace a device file, even if it appeared after the preflight check.
func publishSibling(root *os.Root, from, to string) error {
	if !fs.ValidPath(from) || !fs.ValidPath(to) || from == "." || to == "." || path.Dir(from) != path.Dir(to) {
		return fs.ErrInvalid
	}
	d, err := root.Open(path.Dir(from))
	if err != nil {
		return err
	}
	defer d.Close()
	return exclusiveMove(int(d.Fd()), path.Base(from), path.Base(to))
}
