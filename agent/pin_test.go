package main

import (
	"crypto/sha256"
	"crypto/x509"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"sync/atomic"
	"testing"
)

func TestProxyKeyReplacement(t *testing.T) {
	var checks atomic.Int32
	server := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path != "/health" || r.Method != "GET" || r.Header.Get("Authorization") != "" || r.Header.Get("Cookie") != "" {
			t.Error("unexpected authenticated request")
		}
		checks.Add(1)
		fmt.Fprint(w, `{"ok":true}`)
	}))
	defer server.Close()
	other := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path != "/health" {
			t.Error("followed redirect")
		}
		http.Redirect(w, r, "/unexpected", 302)
	}))
	defer other.Close()
	roots := x509.NewCertPool()
	roots.AddCert(server.Certificate())
	roots.AddCert(other.Certificate())
	next := fmt.Sprintf("%x", sha256.Sum256(server.Certificate().RawSubjectPublicKeyInfo))
	orig := identity{Token: randomKey(), ID: randomKey()[:32], Pin: randomKey(), Destination: randomKey()}
	a := agent{state: t.TempDir(), identity: orig}
	if err := a.persist(); err != nil {
		t.Fatal(err)
	}
	read := func() identity {
		var value identity
		data, err := os.ReadFile(filepath.Join(a.state, "identity.json"))
		if err != nil || json.Unmarshal(data, &value) != nil {
			t.Fatal("cannot reload identity")
		}
		return value
	}
	for _, tc := range []struct {
		old, pin string
		urls     []string
		roots    *x509.CertPool
	}{
		{randomKey(), next, []string{server.URL}, roots},
		{orig.Pin, orig.Pin, []string{server.URL}, roots},
		{orig.Pin, randomKey(), []string{server.URL}, roots},
		{orig.Pin, next, []string{server.URL}, x509.NewCertPool()},
		{orig.Pin, next, []string{"http://invalid.test"}, roots},
		{orig.Pin, next, []string{server.URL, other.URL}, roots},
		{orig.Pin, next, nil, roots},
	} {
		if a.replacePin(tc.urls, tc.old, tc.pin, tc.roots) == nil || a.identity != orig || read() != orig {
			t.Fatal("failed replacement changed identity")
		}
	}
	calls := checks.Load()
	if err := a.replacePin([]string{server.URL}, orig.Pin, next, roots); err != nil {
		t.Fatal(err)
	}
	orig.Pin = next
	if checks.Load() != calls+1 || a.identity != orig || read() != orig {
		t.Fatal("replacement lost pairing state")
	}
}
