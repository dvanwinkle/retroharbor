package main

import (
	"errors"
	"io"
	"io/fs"
	"log"
	"os"
	"path"
	"time"
)

type extra struct{ ID, Kind, Game, Name, SHA string }

func (a *agent) extras(items []extra) error {
	for _, item := range items {
		if !idRE.MatchString(item.ID) || !shaRE.MatchString(item.SHA) || !shaRE.MatchString(item.Game) {
			return conflict
		}
		root := a.media
		limit := int64(2 << 20)
		dest := path.Join(item.Game, item.SHA, "game."+item.Kind)
		switch item.Kind {
		case "bios":
			if !biosPath.MatchString(item.Name) || !fs.ValidPath(item.Name) {
				return conflict
			}
			if a.bios == nil {
				continue
			}
			if !a.biosAllowed(item.Name, item.SHA, nil) {
				log.Print("Skipping firmware this device does not list: ", item.Name)
				continue
			}
			root = a.bios
			dest = item.Name
			limit = 32 << 20
			if err := directories(root, path.Dir(dest)); err != nil {
				return err
			}
		case "png", "json":
			if root == nil {
				continue
			}
			if err := directories(root, path.Dir(dest)); err != nil {
				return err
			}
		default:
			return conflict
		}
		if err := a.adapter.idle(); err != nil {
			return err
		}
		if info, err := root.Lstat(dest); err == nil {
			if !info.Mode().IsRegular() || info.Size() > limit {
				return conflict
			}
			original, err := root.ReadFile(dest)
			if item.Kind == "bios" && (err != nil || checksum(original) != item.SHA) {
				// Never replace firmware already on the device.
				log.Print("Keeping existing firmware: ", item.Name)
				continue
			}
			if err != nil || checksum(original) != item.SHA || (item.Kind == "png" && !validArtwork(original)) {
				return conflict
			}
			continue
		} else if !errors.Is(err, fs.ErrNotExist) {
			return err
		}
		r, err := a.request("assets/"+item.ID, nil, 0)
		if err != nil {
			return err
		}
		body, err := io.ReadAll(io.LimitReader(r.Body, limit+1))
		r.Body.Close()
		if err != nil || int64(len(body)) > limit || checksum(body) != item.SHA || (item.Kind == "png" && !validArtwork(body)) {
			return errors.New("asset verification failed")
		}
		if item.Kind == "bios" && !a.biosAllowed(item.Name, item.SHA, body) {
			log.Print("Skipping firmware that does not match this device's checksum: ", item.Name)
			continue
		}
		if err = a.adapter.idle(); err != nil {
			return err
		}
		if err = publishCopy(root, dest, body, item.SHA); err != nil {
			return err
		}
	}
	return nil
}

func publishCopy(root *os.Root, dest string, data []byte, sha string) error {
	temp := path.Join(path.Dir(dest), ".incoming-"+randomKey())
	out, err := root.OpenFile(temp, os.O_CREATE|os.O_EXCL|os.O_WRONLY, 0600)
	if err != nil {
		return err
	}
	defer root.Remove(temp)
	if _, err = out.Write(data); err == nil {
		err = out.Sync()
	}
	closeErr := out.Close()
	if err != nil {
		return err
	}
	if closeErr != nil {
		return closeErr
	}
	if err = publishSibling(root, temp, dest); err != nil {
		return err
	}
	raw, err := root.ReadFile(dest)
	if err != nil || checksum(raw) != sha {
		return errors.New("copy failed disk verification")
	}
	return nil
}

// Limit only bulk games. Control and save requests use independent HTTP calls.
type limitedWriter struct {
	out           io.Writer
	rate, written int64
	start         time.Time
}

func (w *limitedWriter) Write(buf []byte) (int, error) {
	n, err := w.out.Write(buf)
	w.written += int64(n)
	if w.rate > 0 {
		due := time.Duration(float64(w.written) / float64(w.rate) * float64(time.Second))
		time.Sleep(due - time.Since(w.start))
	}
	return n, err
}
