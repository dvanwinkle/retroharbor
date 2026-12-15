package main

import (
	"crypto/x509"
	"os"
	"runtime"
	"strings"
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
	Filesystems      map[string]string
}

func directory(path string) bool {
	info, err := os.Lstat(path)
	return err == nil && info.IsDir()
}

// Report the filesystem behind each fixed directory so operators can pick
// persistent storage with Unix permissions for -state. Labels replace paths.
func filesystems(state string) map[string]string {
	report := map[string]string{"Root": filesystemType("/")}
	for label, path := range map[string]string{
		"Userdata": "/userdata",
		"ROMs":     "/userdata/roms",
		"Saves":    "/userdata/saves",
		"BIOS":     "/userdata/bios",
		"System":   "/userdata/system",
	} {
		report[label] = directoryFilesystem(path)
	}
	if state != "" {
		report["State"] = directoryFilesystem(strings.TrimRight(state, "/"))
	}
	return report
}

func directoryFilesystem(path string) string {
	info, err := os.Lstat(path)
	if err != nil {
		return "missing"
	}
	if !info.IsDir() {
		return "not-directory"
	}
	return filesystemType(path)
}

func probe(k knulli, state string) diagnostic {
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
		Filesystems:      filesystems(state),
	}
}
