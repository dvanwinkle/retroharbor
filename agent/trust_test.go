package main

import (
	"crypto/sha256"
	"fmt"
	"net/http"
	"net/http/httptest"
	"testing"
)

func TestPinOnlyTrustsTheServerIdentity(t *testing.T) {
	var hits int
	s := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		hits++
		w.Header().Set("Content-Type", "application/json")
		w.Write([]byte(`{}`))
	}))
	defer s.Close()
	pin := fmt.Sprintf("%x", sha256.Sum256(s.Certificate().RawSubjectPublicKeyInfo))
	var out struct{}
	// The test certificate has no trusted authority, like the server's own identity.
	for _, c := range []struct {
		pin     string
		pinOnly bool
		ok      bool
	}{{pin, true, true}, {randomKey(), true, false}, {pin, false, false}} {
		conn, err := connect([]string{s.URL}, c.pin, nil, c.pinOnly)
		if err != nil {
			t.Fatal(err)
		}
		conn.token = randomKey()
		if err := conn.call("policy", nil, &out); (err == nil) != c.ok {
			t.Fatalf("pin-only %v, matching %v: %v", c.pinOnly, c.pin == pin, err)
		}
	}
	if hits != 1 {
		t.Fatal("credentials reached an untrusted server")
	}
}
