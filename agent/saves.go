package main

import (
	"crypto/sha256"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"io/fs"
	"net/url"
	"os"
	"path"
	"path/filepath"
	"regexp"
	"strings"
	"syscall"
	"time"
)

const maxSave = 16 << 20

var saveName = regexp.MustCompile("(?i)^[^/\\\\:\\x00-\\x1f]{1,180}\\.(sav|srm|rtc|mcr|dsv)$")

type snapshot struct {
	Game, Name, SHA, ID string
	Data                []byte
}
type saveQueue struct {
	Last    map[string]string
	Pending []string
}

func checksum(raw []byte) string { return fmt.Sprintf("%x", sha256.Sum256(raw)) }

// Accept stable, regular saves from a configured tree that mirrors managed ROM directories.
func (a *agent) capture(q *saveQueue, file string) error {
	inv, err := readInventory(filepath.Join(a.state, "inventory.json"))
	if errors.Is(err, fs.ErrNotExist) {
		return nil
	}
	if err != nil {
		return err
	}
	if q.Last == nil {
		q.Last = map[string]string{}
	}
	if len(a.nativeSaves) > 0 {
		return a.captureNative(inv, q, file)
	}
	for game, b := range inv {
		if !shaRE.MatchString(game) {
			return conflict
		}
		system, err := a.saves.Lstat(path.Dir(b.Target))
		if errors.Is(err, fs.ErrNotExist) {
			continue
		}
		if err != nil || !system.IsDir() {
			return conflict
		}
		folder, err := a.saves.Lstat(b.Target)
		if errors.Is(err, fs.ErrNotExist) {
			continue
		}
		if err != nil || !folder.IsDir() {
			return conflict
		}
		entries, err := fs.ReadDir(a.saves.FS(), b.Target)
		if errors.Is(err, fs.ErrNotExist) {
			continue
		}
		if err != nil {
			return err
		}
		for _, entry := range entries {
			name := entry.Name()
			if !saveName.MatchString(name) || !entry.Type().IsRegular() {
				continue
			}
			source := path.Join(b.Target, name)
			if err := a.queueSave(q, file, game, name, source, source); err != nil {
				return err
			}
		}
	}
	return nil
}
func (a *agent) queueSave(q *saveQueue, file, game, name, source, key string) error {
	item, err := readStable(a.saves, source)
	if err != nil {
		return err
	}
	if len(item) == 0 {
		return nil
	}
	sha := checksum(item)
	if q.Last[key] == sha {
		return nil
	}
	id := randomKey()
	if err = save(filepath.Join(a.state, id+".pending"), snapshot{game, name, sha, id, item}); err != nil {
		return err
	}
	q.Last[key] = sha
	q.Pending = append(q.Pending, id)
	if err = save(file, q); err != nil {
		return err
	}
	return nil
}
func readStable(root *os.Root, source string) ([]byte, error) {
	f, err := root.OpenFile(source, os.O_RDONLY|syscall.O_NOFOLLOW|syscall.O_NONBLOCK, 0)
	if err != nil {
		return nil, err
	}
	defer f.Close()
	before, err := f.Stat()
	if err != nil || !before.Mode().IsRegular() || before.Sys().(*syscall.Stat_t).Nlink != 1 {
		return nil, conflict
	}
	if before.Size() > maxSave {
		return nil, errors.New("save exceeds 16 MiB")
	}
	if time.Since(before.ModTime()) < 3*time.Second {
		return nil, nil
	}
	raw, err := io.ReadAll(io.LimitReader(f, maxSave+1))
	if err != nil {
		return nil, err
	}
	after, err := f.Stat()
	if err != nil || before.Size() != int64(len(raw)) || after.Size() != before.Size() || !after.ModTime().Equal(before.ModTime()) {
		return nil, errors.New("save changing, retry later")
	}
	return raw, nil
}

func (a *agent) backup() error {
	file := filepath.Join(a.state, "backups.json")
	q := saveQueue{Last: map[string]string{}}
	raw, err := os.ReadFile(file)
	if err == nil {
		if err = json.Unmarshal(raw, &q); err != nil {
			return err
		}
	} else if !errors.Is(err, fs.ErrNotExist) {
		return err
	}
	blocked := a.capture(&q, file)
	for _, id := range append([]string(nil), q.Pending...) {
		if !shaRE.MatchString(id) {
			return conflict
		}
		local := filepath.Join(a.state, id+".pending")
		raw, err = os.ReadFile(local)
		if err != nil {
			return err
		}
		var item snapshot
		if json.Unmarshal(raw, &item) != nil || checksum(item.Data) != item.SHA || item.ID != id || !shaRE.MatchString(item.Game) {
			return errors.New("pending backup corrupted")
		}
		var receipt struct{ SHA string }
		err = a.call("saves/"+item.Game+"/"+id+"?name="+url.QueryEscape(item.Name), item.Data, &receipt)
		if errors.Is(err, statusError(403)) {
			blocked = err
			continue
		}
		if err != nil {
			return err
		}
		if receipt.SHA != item.SHA {
			return errors.New("backup receipt mismatch")
		}
		for i, k := range q.Pending {
			if k == id {
				q.Pending = append(q.Pending[:i], q.Pending[i+1:]...)
				break
			}
		}
		if err = save(file, q); err != nil {
			return err
		}
		if err = os.Remove(local); err != nil {
			return err
		}
	}
	return blocked
}

func (a *agent) restore() error {
	var jobs []snapshot
	if err := a.call("restores", nil, &jobs); err != nil {
		return err
	}
	for _, job := range jobs {
		if !idRE.MatchString(job.ID) || !shaRE.MatchString(job.Game) || !saveName.MatchString(job.Name) {
			return conflict
		}
		if err := a.adapter.idle(); err != nil {
			return err
		}
		if err := a.copyVersion(job); err != nil {
			return err
		}
		if err := a.call("restores/"+job.ID+"/ack", map[string]bool{}, &struct{}{}); err != nil {
			return err
		}
	}
	return nil
}
func (a *agent) copyVersion(job snapshot) error {
	if !shaRE.MatchString(job.SHA) || !idRE.MatchString(job.ID) || !shaRE.MatchString(job.Game) || !saveName.MatchString(job.Name) {
		return conflict
	}
	dir := path.Join("RetroHarbor-Restores", job.Game, job.ID)
	dest := path.Join(dir, job.Name)
	// A lost receipt must not force a second download or overwrite a local edit.
	if ok, err := a.restoredCopy(dest, job.SHA); err != nil || ok {
		return err
	}
	r, err := a.request("restores/"+job.ID, nil, 0)
	if err != nil {
		return err
	}
	defer r.Body.Close()
	data, err := io.ReadAll(io.LimitReader(r.Body, maxSave+1))
	if err != nil || len(data) == 0 || len(data) > maxSave || checksum(data) != job.SHA {
		return errors.New("restore failed verification")
	}
	if err = a.adapter.idle(); err != nil {
		return err
	}
	if err = directories(a.saves, dir); err != nil {
		return err
	}
	return publishCopy(a.saves, dest, data, job.SHA)
}

func (a *agent) restoredCopy(dest, sha string) (bool, error) {
	current := ""
	for _, part := range strings.Split(dest, "/") {
		current = path.Join(current, part)
		info, err := a.saves.Lstat(current)
		if errors.Is(err, fs.ErrNotExist) {
			return false, nil
		}
		if err != nil {
			return false, err
		}
		if current != dest {
			if !info.IsDir() {
				return false, conflict
			}
			continue
		}
		if !info.Mode().IsRegular() || info.Size() <= 0 || info.Size() > maxSave || info.Sys().(*syscall.Stat_t).Nlink != 1 {
			return false, conflict
		}
		f, err := a.saves.OpenFile(dest, os.O_RDONLY|syscall.O_NOFOLLOW|syscall.O_NONBLOCK, 0)
		if err != nil {
			return false, conflict
		}
		defer f.Close()
		opened, err := f.Stat()
		if err != nil || !os.SameFile(info, opened) {
			return false, conflict
		}
		data, err := io.ReadAll(io.LimitReader(f, maxSave+1))
		if err != nil || int64(len(data)) != info.Size() || checksum(data) != sha {
			return false, conflict
		}
		return true, nil
	}
	return false, conflict
}
