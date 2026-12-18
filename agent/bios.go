package main

import (
	"crypto/md5"
	"encoding/hex"
	"io/fs"
	"regexp"
	"strings"
)

// knulliBiosList is KNULLI's own record of the BIOS files its emulators
// expect, with MD5 checksums. It is an independent check on the server.
const knulliBiosList = "/usr/bin/knulli-systems"

var biosPath = regexp.MustCompile(`^[A-Za-z0-9_][A-Za-z0-9_.+-]{0,99}(/[A-Za-z0-9_][A-Za-z0-9_.+-]{0,99}){0,2}$`)
var biosEntry = regexp.MustCompile(`"md5"\s*:\s*"([0-9a-fA-F]{32})"\s*,\s*"file"\s*:\s*"bios/([^"]+)"|"file"\s*:\s*"bios/([^"]+)"\s*,\s*"md5"\s*:\s*"([0-9a-fA-F]{32})"`)

// knownBios maps each path under the BIOS folder to the MD5 values KNULLI
// accepts for it. Entries with unusual paths are ignored.
func knownBios(list []byte) map[string]map[string]bool {
	known := map[string]map[string]bool{}
	for _, m := range biosEntry.FindAllSubmatch(list, -1) {
		sum, name := string(m[1]), string(m[2])
		if name == "" {
			name, sum = string(m[3]), string(m[4])
		}
		if !biosPath.MatchString(name) || !fs.ValidPath(name) {
			continue
		}
		if known[name] == nil {
			known[name] = map[string]bool{}
		}
		known[name][strings.ToLower(sum)] = true
	}
	return known
}

func md5sum(raw []byte) string {
	sum := md5.Sum(raw)
	return hex.EncodeToString(sum[:])
}

// biosAllowed says whether a firmware file may be installed, before and
// after download. KNULLI checks its own list; other devices use the
// operator's SHA-256 allowlist.
func (a *agent) biosAllowed(name, sha string, body []byte) bool {
	if a.knownBios != nil {
		sums := a.knownBios[name]
		return sums != nil && (body == nil || sums[md5sum(body)])
	}
	return a.allow[name] == sha
}
