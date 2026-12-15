package main

import (
	"bytes"
	"crypto/md5"
	"errors"
	"fmt"
	"image/png"
	"io"
	"net/http"
)

const artworkLimit = 2 << 20

var errArtwork = errors.New("cannot verify artwork")

type artworkReport struct{ Matching, Existing, Missing int }

// Inspect only the frontend's primary image. Its upload endpoint can overwrite
// unreferenced files, so even a missing entry must not trigger an upload.
func (a *agent) checkArtwork(k knulli) (artworkReport, error) {
	var r artworkReport
	_, err := a.visitSidecars(k, "png", artworkLimit, func(sys, file string, data []byte) (bool, error) {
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
		// Never follow a URL provided in metadata.
		res, err := k.local(route + "/media/image")
		if err != nil {
			return false, errArtwork
		}
		defer res.Body.Close()
		if res.StatusCode != http.StatusOK {
			return false, errArtwork
		}
		current, err := io.ReadAll(io.LimitReader(res.Body, artworkLimit+1))
		if err != nil || len(current) == 0 {
			return false, errArtwork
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
