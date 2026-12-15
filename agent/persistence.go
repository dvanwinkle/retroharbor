package main

import (
	"errors"
	"os"
	"regexp"
)

var bootPattern = regexp.MustCompile("^[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}$")
var proofPattern = regexp.MustCompile("^[a-f0-9]{32}$")

// Keep the boot identifier out of both the marker and operator output.
// The operator retains a short checksum to detect a changed marker.
func testPersistence(dir, action, boot string) (string, error) {
	if !bootPattern.MatchString(boot) {
		return "", errors.New("invalid Linux boot identifier")
	}
	if action != "start" && !proofPattern.MatchString(action) {
		return "", errors.New("use start or the complete verification code")
	}
	if err := checkStateDirectory(dir); err != nil {
		return "", err
	}
	root, err := os.OpenRoot(dir)
	if err != nil {
		return "", err
	}
	defer root.Close()
	nonce := action
	if action == "start" {
		nonce = randomKey()[:16]
	} else {
		nonce = action[:16]
	}
	name := ".retroharbor-reboot-" + nonce
	current := checksum([]byte(nonce + boot))
	if action == "start" {
		data := []byte(current)
		digest := checksum(data)
		if err := publishCopy(root, name, data, digest); err != nil {
			return "", err
		}
		return "After reboot run with the same -state and -test-persistence " + nonce + digest[:16], nil
	}
	info, err := root.Lstat(name)
	if err != nil || !info.Mode().IsRegular() || info.Size() != 64 || info.Mode().Perm() != 0600 {
		return "", errors.New("private marker missing or unsafe, persistence unverified")
	}
	data, err := root.ReadFile(name)
	if err != nil || checksum(data)[:16] != action[16:] {
		return "", errors.New("marker changed or incorrect verification code")
	}
	if string(data) == current {
		return "", errors.New("same boot detected, retry after reboot")
	}
	return "Private marker survived a boot change. Network sharing remains unverified.", nil
}
