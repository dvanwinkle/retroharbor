package main

import (
	"crypto/x509"
	"os"
	"runtime"
	"time"
)

// Read only fixed capabilities. Never export filenames, hostnames or HTTP bodies.
type diagnostic struct {
	OS               string
	Architecture     string
	SystemTrust      bool
	ClockPlausible   bool
	ROMDirectory     bool
	SaveDirectory    bool
	BIOSDirectory    bool
	ServiceDirectory bool
	Frontend         string
}

func directory(path string) bool {
	info, err := os.Lstat(path)
	return err == nil && info.IsDir()
}
func probe(k knulli) diagnostic {
	pool, err := x509.SystemCertPool()
	return diagnostic{
		OS: runtime.GOOS, Architecture: runtime.GOARCH,
		SystemTrust:      err == nil && pool != nil && len(pool.Subjects()) > 0,
		ClockPlausible:   time.Now().Year() >= 2026,
		ROMDirectory:     directory("/userdata/roms"),
		SaveDirectory:    directory("/userdata/saves"),
		BIOSDirectory:    directory("/userdata/bios"),
		ServiceDirectory: directory("/userdata/system/services"),
		Frontend:         k.status(),
	}
}
