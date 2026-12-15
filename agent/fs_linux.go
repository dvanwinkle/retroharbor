package main

import "golang.org/x/sys/unix"

// Superblock magic numbers from linux/magic.h. Truncated to 32 bits so 32-bit ARM matches.
var filesystemNames = map[uint32]string{
	0xEF53:     "ext",
	0x2011BAB0: "exfat",
	0x4d44:     "vfat",
	0x5346544e: "ntfs",
	0x65735546: "fuse",
	0x01021994: "tmpfs",
	0x858458f6: "ramfs",
	0x9123683E: "btrfs",
	0xF2F52010: "f2fs",
	0x58465342: "xfs",
	0x73717368: "squashfs",
	0x794c7630: "overlay",
}

func filesystemType(path string) string {
	var st unix.Statfs_t
	if unix.Statfs(path, &st) != nil {
		return "unknown"
	}
	if name, ok := filesystemNames[uint32(st.Type)]; ok {
		return name
	}
	return "other"
}
