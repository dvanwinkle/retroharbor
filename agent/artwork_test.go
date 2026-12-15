package main

import (
	"bytes"
	"crypto/md5"
	"encoding/json"
	"fmt"
	"image"
	"image/png"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"testing"
)

func TestArtworkValidation(t *testing.T) {
	var buf bytes.Buffer
	if err := png.Encode(&buf, image.NewGray(image.Rect(0, 0, 2049, 1))); err != nil {
		t.Fatal(err)
	}
	if validArtwork(buf.Bytes()) {
		t.Fatal("oversized dimensions")
	}
	buf.Reset()
	if err := png.Encode(&buf, image.NewGray(image.Rect(0, 0, 4, 4))); err != nil {
		t.Fatal(err)
	}
	if validArtwork(buf.Bytes()[:buf.Len()-5]) || validArtwork(append(buf.Bytes(), 1)) {
		t.Fatal("malformed PNG")
	}
}

func TestArtworkAudit(t *testing.T) {
	var buf bytes.Buffer
	if err := png.Encode(&buf, image.NewGray(image.Rect(0, 0, 2, 2))); err != nil {
		t.Fatal(err)
	}
	for _, tc := range []struct {
		name   string
		result artworkReport
		fail   bool
	}{
		{"match", artworkReport{Matching: 1}, false}, {"custom", artworkReport{Existing: 1}, false}, {"missing", artworkReport{Missing: 1}, false}, {"broken", artworkReport{}, true}, {"redirect", artworkReport{}, true}, {"hash", artworkReport{}, true},
	} {
		t.Run(tc.name, func(t *testing.T) {
			f := sample()
			item := extra{ID: randomKey()[:32], Kind: "png", SHA: checksum(buf.Bytes()), Game: f.Game}
			if tc.name == "hash" {
				item.SHA = randomKey()
			}
			m := manifest{Revision: 1, Files: []artifact{f}, Assets: []extra{item}}
			a, _ := testAgent(t, func(w http.ResponseWriter, r *http.Request) {
				if r.Method != "GET" {
					t.Error("unexpected write")
				}
				switch r.URL.Path {
				case "/api/v1/agent/manifest":
					w.Header().Set("Content-Type", "application/json")
					json.NewEncoder(w).Encode(m)
				case "/api/v1/agent/assets/" + item.ID:
					w.Write(buf.Bytes())
				default:
					t.Error("unexpected API path")
				}
			})
			inv, err := groups(m)
			if err != nil {
				t.Fatal(err)
			}
			if err = save(filepath.Join(a.state, "inventory.json"), inv); err != nil {
				t.Fatal(err)
			}
			dir := filepath.Join(a.roms.Name(), inv[f.Game].Target)
			if err = os.MkdirAll(dir, 0755); err != nil {
				t.Fatal(err)
			}
			file := filepath.Join(dir, "Moon.gb")
			if err = os.WriteFile(file, []byte("abcdef"), 0600); err != nil {
				t.Fatal(err)
			}
			id := fmt.Sprintf("%x", md5.Sum([]byte(file)))
			route := "/systems/gb/games/" + id
			es := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				if r.Method != "GET" {
					t.Error("unexpected frontend write")
				}
				switch r.URL.Path {
				case "/runningGame":
					w.WriteHeader(201)
					fmt.Fprint(w, `{"msg":"NO GAME RUNNING"}`)
				case route:
					fields := map[string]string{"systemName": "gb", "id": id, "path": file}
					if tc.name != "missing" {
						fields["image"] = "/untrusted"
					}
					json.NewEncoder(w).Encode(fields)
				case route + "/media/image":
					switch tc.name {
					case "custom":
						w.Write([]byte("user image"))
					case "match":
						w.Write(buf.Bytes())
					case "broken":
						w.WriteHeader(404)
					case "redirect":
						http.Redirect(w, r, "/untrusted", 302)
					default:
						t.Error("unexpected media read")
					}
				default:
					t.Error("unexpected route")
				}
			}))
			defer es.Close()
			result, err := a.checkArtwork(knulli{endpoint: es.URL})
			if result != tc.result || (err != nil) != tc.fail {
				t.Fatalf("%+v %v", result, err)
			}
		})
	}
}

func TestMediaSyncRejectsCorruptPNGWithMatchingHash(t *testing.T) {
	var buf bytes.Buffer
	if err := png.Encode(&buf, image.NewGray(image.Rect(0, 0, 2, 2))); err != nil {
		t.Fatal(err)
	}
	for _, valid := range []bool{false, true} {
		data := buf.Bytes()
		if !valid {
			data = data[:len(data)-5]
		}
		a, _ := testAgent(t, func(w http.ResponseWriter, r *http.Request) { w.Write(data) })
		a.media = a.roms
		item := extra{ID: randomKey()[:32], Game: randomKey(), Kind: "png", SHA: checksum(data)}
		name := filepath.Join(item.Game, item.SHA, "game.png")
		if err := a.extras([]extra{item}); (err == nil) != valid {
			t.Fatalf("valid=%v %v", valid, err)
		}
		if !valid {
			if _, err := a.media.Lstat(name); !os.IsNotExist(err) {
				t.Fatal("published broken PNG")
			}
			if err := a.media.WriteFile(name, data, 0600); err != nil {
				t.Fatal(err)
			}
		}
		if err := a.extras([]extra{item}); (err == nil) != valid {
			t.Fatalf("existing valid=%v %v", valid, err)
		}
		if got, err := a.media.ReadFile(name); err != nil || !bytes.Equal(got, data) {
			t.Fatal("changed existing data")
		}
	}
}
