package main

import (
	"bytes"
	"crypto/md5"
	"errors"
	"fmt"
	"image/png"
	"io"
	"io/fs"
	"maps"
	"net/http"
	"path"
	"path/filepath"
	"strings"
)

const artworkLimit = 2 << 20

var errArtwork = errors.New("cannot verify artwork")

type artworkReport struct{ Matching, Existing, Missing int }

// Inspect only the frontend's primary image, without changing anything.
func (a *agent) checkArtwork(k knulli) (artworkReport, error) {
	var r artworkReport
	_, err := a.visitSidecars(k, "png", artworkLimit, func(s sidecar) (bool, error) {
		sys, file := s.sys, s.file
		data, err := s.fetch()
		if err != nil {
			return false, err
		}
		if !validArtwork(data) {
			return false, errArtwork
		}
		if err := k.idle(); err != nil {
			return false, err
		}
		id := fmt.Sprintf("%x", md5.Sum([]byte(file)))
		route := "systems/" + sys + "/games/" + id
		fields, err := k.readFields(route, sys, file, id)
		if err != nil {
			return false, err
		}
		if fields["image"] == "" {
			r.Missing++
			return false, nil
		}
		current, err := k.image(route)
		if err != nil {
			return false, err
		}
		if bytes.Equal(current, data) {
			r.Matching++
		} else {
			r.Existing++
		}
		return false, nil
	})
	if err != nil {
		return artworkReport{}, err
	}
	return r, nil
}

// The frontend saves an upload as <system>/images/<stem>-image.png and replaces
// any file there, even one another game or the user's own scraper refers to.
// Upload only when the game has no image and nothing sits at any such name.
func (a *agent) fillArtwork(k knulli) (int, error) {
	return a.visitSidecars(k, "png", artworkLimit, func(s sidecar) (bool, error) {
		sys, file := s.sys, s.file
		if err := k.idle(); err != nil {
			return false, err
		}
		id := fmt.Sprintf("%x", md5.Sum([]byte(file)))
		route := "systems/" + sys + "/games/" + id
		before, err := k.readFields(route, sys, file, id)
		if err != nil || before["image"] != "" {
			return false, err
		}
		dir := path.Join(sys, "images")
		if info, err := a.roms.Lstat(dir); (err == nil && !info.IsDir()) || (err != nil && !errors.Is(err, fs.ErrNotExist)) {
			return false, nil
		}
		base := filepath.Base(file)
		stem := strings.TrimSuffix(base, filepath.Ext(base))
		dest := path.Join(dir, stem+"-image.png")
		taken := func() bool {
			for _, ext := range []string{".png", ".jpg", ".jpeg", ".gif", ".svg"} {
				if _, err := a.roms.Lstat(path.Join(dir, stem+"-image"+ext)); !errors.Is(err, fs.ErrNotExist) {
					return true
				}
			}
			return false
		}
		if taken() {
			return false, nil
		}
		// Only now is the cover known to be needed. The download takes time,
		// so look again before the upload.
		data, err := s.fetch()
		if err != nil {
			return false, err
		}
		if !validArtwork(data) {
			return false, errArtwork
		}
		if err := k.idle(); err != nil {
			return false, err
		}
		if taken() {
			return false, nil
		}
		latest, err := k.readFields(route, sys, file, id)
		if err != nil || !maps.Equal(before, latest) {
			return false, errArtwork
		}
		res, err := k.localRequest(http.MethodPost, route+"/media/image", "image/png", bytes.NewReader(data))
		if err != nil {
			return false, errArtwork
		}
		res.Body.Close()
		if res.StatusCode != http.StatusOK {
			return false, errArtwork
		}
		after, err := k.readFields(route, sys, file, id)
		if err != nil || after["image"] == "" {
			return false, errArtwork
		}
		for field, value := range before {
			if value != "" && after[field] != value {
				return false, errArtwork
			}
		}
		current, err := k.image(route)
		if err != nil || !bytes.Equal(current, data) {
			return false, errArtwork
		}
		if info, err := a.roms.Lstat(dest); err != nil || !info.Mode().IsRegular() {
			return false, errArtwork
		}
		return true, nil
	})
}

// Never follow a URL provided in metadata.
func (k knulli) image(route string) ([]byte, error) {
	res, err := k.local(route + "/media/image")
	if err != nil {
		return nil, errArtwork
	}
	defer res.Body.Close()
	if res.StatusCode != http.StatusOK {
		return nil, errArtwork
	}
	data, err := io.ReadAll(io.LimitReader(res.Body, artworkLimit+1))
	if err != nil || len(data) == 0 || len(data) > artworkLimit {
		return nil, errArtwork
	}
	return data, nil
}

func validArtwork(data []byte) bool {
	if len(data) > artworkLimit {
		return false
	}
	cfg, err := png.DecodeConfig(bytes.NewReader(data))
	if err != nil || cfg.Width > 2048 || cfg.Height > 2048 {
		return false
	}
	reader := bytes.NewReader(data)
	_, err = png.Decode(reader)
	return err == nil && reader.Len() == 0
}
