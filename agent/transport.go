package main

import (
	"bytes"
	"crypto/ed25519"
	"crypto/sha256"
	"crypto/tls"
	"crypto/x509"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"strconv"
	"strings"
	"sync/atomic"
	"time"
)

type connection struct {
	origins []string
	client  *http.Client
	// token is an Ed25519 seed when signing, otherwise a legacy bearer token.
	token   string
	signing bool
	device  string
	// Seconds to add to the local clock, learned from the server after a rejection.
	skew atomic.Int64
}

func publicKey(seed string) string {
	raw, _ := hex.DecodeString(seed)
	return hex.EncodeToString(ed25519.NewKeyFromSeed(raw).Public().(ed25519.PublicKey))
}

// Sign the method, request target, time, nonce and body hash (decision 028).
func (c *connection) signature(method, target string, body []byte) string {
	raw, _ := hex.DecodeString(c.token)
	stamp := strconv.FormatInt(time.Now().Unix()+c.skew.Load(), 10)
	nonce := randomKey()[:32]
	message := strings.Join([]string{method, target, stamp, nonce, checksum(body)}, "\n")
	return "Signature " + c.device + " " + stamp + " " + nonce + " " + hex.EncodeToString(ed25519.Sign(ed25519.NewKeyFromSeed(raw), []byte(message)))
}

// Adopt the server clock when it differs by more than a minute. Handhelds
// often lack a battery clock, and the time only proves freshness.
func (c *connection) adjustClock(value string) bool {
	server, err := strconv.ParseInt(value, 10, 64)
	if err != nil {
		return false
	}
	skew := server - time.Now().Unix()
	if delta := skew - c.skew.Load(); delta >= -60 && delta <= 60 {
		return false
	}
	c.skew.Store(skew)
	return true
}

// With pinOnly the pinned key is the whole trust decision: the server's own
// identity has no certificate authority or hostname (decision 028).
func connect(origins []string, pin string, ca *x509.CertPool, pinOnly bool) (*connection, error) {
	for _, origin := range origins {
		u, err := url.Parse(origin)
		if err != nil || u.Scheme != "https" || u.Hostname() == "" || u.User != nil || origin != "https://"+u.Host {
			return nil, errors.New("expected HTTPS origins only")
		}
	}
	if _, err := hex.DecodeString(pin); err != nil || len(pin) != 64 || len(origins) == 0 {
		return nil, errors.New("provide the trusted proxy SPKI SHA-256 in hex")
	}
	cfg := &tls.Config{MinVersion: tls.VersionTLS12, RootCAs: ca, InsecureSkipVerify: pinOnly, VerifyConnection: func(s tls.ConnectionState) error {
		if len(s.PeerCertificates) == 0 {
			return errors.New("untrusted server key")
		}
		h := sha256.Sum256(s.PeerCertificates[0].RawSubjectPublicKeyInfo)
		if hex.EncodeToString(h[:]) != pin {
			return errors.New("untrusted server key")
		}
		return nil
	}}
	return &connection{origins: origins, client: &http.Client{Transport: &http.Transport{TLSClientConfig: cfg, ResponseHeaderTimeout: 15 * time.Second, TLSHandshakeTimeout: 10 * time.Second, DisableCompression: true}, Timeout: 15 * time.Minute, CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }}}, nil
}

type statusError int

func (s statusError) Error() string { return fmt.Sprintf("server returned %d", s) }

// Try explicitly configured origins in preference order on every request.
func (c *connection) request(path string, input any, offset int64) (*http.Response, error) {
	method := "GET"
	var body []byte
	if input != nil {
		method = "POST"
		var err error
		if raw, ok := input.([]byte); ok {
			body = raw
		} else {
			body, err = json.Marshal(input)
		}
		if err != nil {
			return nil, err
		}
	}
	for _, origin := range c.origins {
		for attempt := 0; attempt < 2; attempt++ {
			req, err := http.NewRequest(method, origin+"/api/v1/agent/"+path, bytes.NewReader(body))
			if err != nil {
				return nil, err
			}
			req.Header.Set("Content-Type", "application/json")
			if raw, ok := input.([]byte); ok {
				req.Header.Set("Content-Type", "application/octet-stream")
				req.Header.Set("X-Content-SHA256", checksum(raw))
			}
			if c.token != "" && path != "enroll" {
				if c.signing {
					req.Header.Set("Authorization", c.signature(method, req.URL.RequestURI(), body))
				} else {
					req.Header.Set("Authorization", "Bearer "+c.token)
				}
			}
			if offset > 0 {
				req.Header.Set("Range", fmt.Sprintf("bytes=%d-", offset))
			}
			res, err := c.client.Do(req)
			if err != nil {
				break
			}
			if res.StatusCode >= 200 && res.StatusCode < 300 {
				return res, nil
			}
			res.Body.Close()
			if res.StatusCode == 401 && c.signing && attempt == 0 && c.adjustClock(res.Header.Get("X-Server-Time")) {
				continue
			}
			if res.StatusCode < 500 {
				return nil, statusError(res.StatusCode)
			}
			break
		}
	}
	return nil, errors.New("trusted HTTPS endpoints unavailable")
}
func (c *connection) call(path string, input, out any) error {
	res, err := c.request(path, input, 0)
	if err != nil {
		return err
	}
	defer res.Body.Close()
	if !strings.HasPrefix(res.Header.Get("Content-Type"), "application/json") {
		return errors.New("expected JSON")
	}
	return json.NewDecoder(io.LimitReader(res.Body, 8<<20)).Decode(out)
}
