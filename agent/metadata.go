package main

import (
	"bytes"
	"crypto/md5"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"io/fs"
	"maps"
	"net/http"
	"path"
	"path/filepath"
	"strings"
)

var errMetadata = errors.New("metadata could not be verified")

// EmulationStation uses an MD5 of the absolute path as a lookup key.
// It is not an integrity check. Verify the file hashes and response path too.
func (a *agent) fillMetadata(k knulli) (int, error) {
	assigned := map[string]bool{}
	n, err := a.visitSidecars(k, "json", 65536, func(s sidecar) (bool, error) {
		game := s.item.Game
		assigned[game] = true
		if a.cache != nil {
			if known := a.cache.Details[game]; known.SHA == s.item.SHA && known.File == filepath.Base(s.file) {
				if lacking, err := k.lacks(s, known.Fields); err != nil || !lacking {
					return false, err
				}
			}
		}
		data, err := s.fetch()
		if err != nil {
			return false, err
		}
		offered, changed, err := k.fillFields(s.sys, s.file, data)
		if err == nil && a.cache != nil {
			a.cache.Details[game] = offer{s.item.SHA, filepath.Base(s.file), offered}
			a.cache.dirty = true
		}
		return changed, err
	})
	if err == nil && a.cache != nil {
		maps.DeleteFunc(a.cache.Details, func(game string, _ offer) bool {
			a.cache.dirty = a.cache.dirty || !assigned[game]
			return !assigned[game]
		})
	}
	return n, err
}

// lacks asks the menu, not a record of earlier fills, so that details are
// filled again after its game list was reset.
func (k knulli) lacks(s sidecar, offered []string) (bool, error) {
	if err := k.idle(); err != nil {
		return false, err
	}
	id := fmt.Sprintf("%x", md5.Sum([]byte(s.file)))
	fields, err := k.readFields("systems/"+s.sys+"/games/"+id, s.sys, s.file, id)
	if err != nil {
		return false, err
	}
	for _, field := range offered {
		if fields[field] == "" && field != "name" || field == "name" && fields[field] == stem(filepath.Base(s.file)) {
			return true, nil
		}
	}
	return false, nil
}

// sidecar is an assigned details file or cover for an installed game. fetch
// downloads and verifies it, so visitors first see whether it is needed.
type sidecar struct {
	sys, file string
	item      extra
	fetch     func() ([]byte, error)
}

func (a *agent) visitSidecars(k knulli, kind string, limit int64, visit func(sidecar) (bool, error)) (int, error) {
	if err := k.idle(); err != nil {
		return 0, err
	}
	var m manifest
	if err := a.call("manifest", nil, &m); err != nil {
		return 0, err
	}
	bundles, err := a.bundles(m)
	if err != nil {
		return 0, err
	}
	root, err := filepath.Abs(a.roms.Name())
	if err != nil {
		return 0, errMetadata
	}
	inv, err := readInventory(filepath.Join(a.state, "inventory.json"))
	if err != nil {
		return 0, conflict
	}
	count := 0
	for _, item := range m.Assets {
		if item.Kind != kind {
			continue
		}
		if !idRE.MatchString(item.ID) || !shaRE.MatchString(item.SHA) {
			return count, conflict
		}
		b, ok := bundles[item.Game]
		if !ok {
			continue // the owner's own copy is used and left alone
		}
		if len(b.Files) != 1 {
			continue
		}
		sys := path.Dir(b.Target)
		old := inv[item.Game]
		if !systemName.MatchString(sys) || !sameFiles(old, b) {
			continue // skipped by the sync, so not installed as assigned
		}
		if info, err := a.roms.Lstat(sys); errors.Is(err, fs.ErrNotExist) || err == nil && !info.IsDir() {
			continue
		} else if err != nil {
			return count, err
		}
		if err := a.unchanged(b.Target, b); errors.Is(err, conflict) {
			continue // changed or deleted on the handheld
		} else if err != nil {
			return count, err
		}
		for rel := range b.Files {
			if err := k.idle(); err != nil {
				return count, err
			}
			changed, err := visit(sidecar{sys, filepath.Join(root, b.Target, rel), item, func() ([]byte, error) {
				return a.fetchSidecar(item, limit)
			}})
			if err != nil {
				return count, err
			}
			if changed {
				count++
			}
		}
	}
	return count, nil
}

func (a *agent) fetchSidecar(item extra, limit int64) ([]byte, error) {
	res, err := a.request("assets/"+item.ID, nil, 0)
	if err != nil {
		return nil, err
	}
	defer res.Body.Close()
	data, err := io.ReadAll(io.LimitReader(res.Body, limit+1))
	if err != nil || int64(len(data)) > limit || checksum(data) != item.SHA {
		return nil, errMetadata
	}
	return data, nil
}

func (k knulli) readFields(route, sys, file, id string) (map[string]string, error) {
	res, err := k.local(route)
	if err != nil {
		return nil, errMetadata
	}
	defer res.Body.Close()
	data, err := io.ReadAll(io.LimitReader(res.Body, 131073))
	var fields map[string]string
	if err != nil || res.StatusCode != 200 || len(data) > 131072 || json.Unmarshal(data, &fields) != nil || fields["systemName"] != sys || fields["path"] != file || fields["id"] != id {
		return nil, errMetadata
	}
	return fields, nil
}

type metadataReport struct {
	GamesChecked, GamesToUpdate, FieldsToFill, MatchingFields, PreservedFields int
}

func (a *agent) checkMetadata(k knulli) (metadataReport, error) {
	var report metadataReport
	_, err := a.visitSidecars(k, "json", 65536, func(s sidecar) (bool, error) {
		data, err := s.fetch()
		if err != nil {
			return false, err
		}
		plan, err := k.planMetadata(s.sys, s.file, data)
		if err != nil {
			return false, err
		}
		report.GamesChecked++
		report.MatchingFields += plan.matching
		report.PreservedFields += plan.preserved
		if len(plan.patch) > 0 {
			report.GamesToUpdate++
			report.FieldsToFill += len(plan.patch)
		}
		return false, nil
	})
	if err != nil {
		return metadataReport{}, err
	}
	return report, nil
}

type metadataPlan struct {
	route, id           string
	before, patch       map[string]string
	offered             []string // fields the sidecar has a value for
	matching, preserved int
}

func (k knulli) planMetadata(sys, file string, data []byte) (metadataPlan, error) {
	var src struct {
		Title, Description, Developer, Publisher, Genre string
		Players                                         *int
	}
	if json.Unmarshal(data, &src) != nil {
		return metadataPlan{}, errMetadata
	}
	id := fmt.Sprintf("%x", md5.Sum([]byte(file)))
	route := "systems/" + sys + "/games/" + id
	if err := k.idle(); err != nil {
		return metadataPlan{}, err
	}
	before, err := k.readFields(route, sys, file, id)
	if err != nil {
		return metadataPlan{}, err
	}
	plan := metadataPlan{route: route, id: id, before: before, patch: map[string]string{}}
	values := map[string]string{"desc": src.Description, "developer": src.Developer, "publisher": src.Publisher, "genre": src.Genre}
	if src.Players != nil {
		if *src.Players < 1 || *src.Players > 128 {
			return metadataPlan{}, errMetadata
		}
		// The server uses 1 when a sidecar omits players. Do not infer solo play.
		if *src.Players > 1 {
			values["players"] = fmt.Sprint(*src.Players)
		}
	}
	// The frontend names a game after its file until someone sets a name.
	base := filepath.Base(file)
	stem := strings.TrimSuffix(base, filepath.Ext(base))
	// A title equal to the file name can never be missing.
	if title := strings.TrimSpace(src.Title); title != "" && !strings.ContainsRune(title, 0) {
		if title != stem {
			plan.offered = append(plan.offered, "name")
		}
		switch before["name"] {
		case title:
			plan.matching++
		case stem:
			plan.patch["name"] = title
		default:
			plan.preserved++
		}
	}
	for field, value := range values {
		if strings.TrimSpace(value) == "" {
			continue
		}
		plan.offered = append(plan.offered, field)
		switch before[field] {
		case "":
			if strings.ContainsRune(value, 0) {
				return metadataPlan{}, errMetadata
			}
			plan.patch[field] = value
		case value:
			plan.matching++
		default:
			plan.preserved++
		}
	}
	return plan, nil
}

// fillFields returns the fields the sidecar offers and whether any was filled.
func (k knulli) fillFields(sys, file string, data []byte) ([]string, bool, error) {
	plan, err := k.planMetadata(sys, file, data)
	if err != nil {
		return nil, false, err
	}
	patch, before, route, id := plan.patch, plan.before, plan.route, plan.id
	if len(patch) == 0 {
		return plan.offered, false, nil
	}
	body, err := json.Marshal(patch)
	if err != nil {
		return nil, false, errMetadata
	}
	if err := k.idle(); err != nil {
		return nil, false, err
	}
	latest, err := k.readFields(route, sys, file, id)
	if err != nil || !maps.Equal(before, latest) {
		return nil, false, errMetadata
	}
	res, err := k.localRequest(http.MethodPost, route, "application/json", bytes.NewReader(body))
	if err != nil {
		return nil, false, errMetadata
	}
	res.Body.Close()
	if res.StatusCode != 200 {
		return nil, false, errMetadata
	}
	after, err := k.readFields(route, sys, file, id)
	if err != nil {
		return nil, false, err
	}
	for field, value := range patch {
		if after[field] != value {
			return nil, false, errMetadata
		}
	}
	for field, value := range before {
		if _, filled := patch[field]; !filled && value != "" && after[field] != value {
			return nil, false, errMetadata
		}
	}
	return plan.offered, true, nil
}
