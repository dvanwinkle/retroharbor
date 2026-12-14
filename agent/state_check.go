package main

import (
	"errors"
	"os"
	"strings"
	"syscall"
)

func checkStateDirectory(path string) error {
	info, err := os.Lstat(strings.TrimRight(path, "/"))
	if err != nil || !info.IsDir() {
		return errors.New("set -state to an existing directory, not a file or symbolic link")
	}
	stat, ok := info.Sys().(*syscall.Stat_t)
	if !ok || int(stat.Uid) != os.Geteuid() {
		return errors.New("state must belong to the user running RetroHarbor")
	}
	if info.Mode().Perm() != 0700 {
		return errors.New("state requires mode 0700. If the volume ignores permissions (common on exFAT), use separate private persistent storage for -state and keep games in place")
	}
	return nil
}
