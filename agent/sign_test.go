package main

import (
	"crypto/ed25519"
	"encoding/hex"
	"encoding/json"
	"io"
	"net/http"
	"strconv"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"
)

// keyServer verifies signatures the way the server does (decision 028).
type keyServer struct {
	mu     sync.Mutex
	keys   map[string]ed25519.PublicKey
	nonces map[string]bool
	offset int64
}

// verify returns the device and body of a valid, fresh, unused signature.
func (k *keyServer) verify(r *http.Request) (string, []byte, bool) {
	body, _ := io.ReadAll(r.Body)
	parts := strings.Split(r.Header.Get("Authorization"), " ")
	if len(parts) != 5 || parts[0] != "Signature" {
		return "", body, false
	}
	stamp, _ := strconv.ParseInt(parts[2], 10, 64)
	sig, _ := hex.DecodeString(parts[4])
	message := strings.Join([]string{r.Method, r.URL.RequestURI(), parts[2], parts[3], checksum(body)}, "\n")
	k.mu.Lock()
	defer k.mu.Unlock()
	key, known := k.keys[parts[1]]
	now := time.Now().Unix() + k.offset
	if !known || !ed25519.Verify(key, []byte(message), sig) || k.nonces[parts[3]] || stamp < now-600 || stamp > now+600 {
		return "", body, false
	}
	k.nonces[parts[3]] = true
	return parts[1], body, true
}

func (k *keyServer) register(device, public string) {
	raw, _ := hex.DecodeString(public)
	k.mu.Lock()
	defer k.mu.Unlock()
	k.keys[device] = raw
}

func signingAgent(t *testing.T, k *keyServer, handler func(w http.ResponseWriter, r *http.Request, device string, body []byte)) *agent {
	t.Helper()
	k.keys, k.nonces = map[string]ed25519.PublicKey{}, map[string]bool{}
	a, _ := testAgent(t, func(w http.ResponseWriter, r *http.Request) {
		device, body, ok := k.verify(r)
		if !ok {
			w.Header().Set("X-Server-Time", strconv.FormatInt(time.Now().Unix()+k.offset, 10))
			w.WriteHeader(401)
			return
		}
		w.Header().Set("Content-Type", "application/json")
		handler(w, r, device, body)
	})
	a.identity = identity{Token: randomKey(), ID: randomKey()[:32], Scheme: "ed25519"}
	a.useCredential(a.identity.Token)
	k.register(a.identity.ID, publicKey(a.identity.Token))
	return a
}

func TestSignedRequestsCarryNoSecret(t *testing.T) {
	k := &keyServer{}
	var seen atomic.Int32
	var seed string
	a := signingAgent(t, k, func(w http.ResponseWriter, r *http.Request, _ string, body []byte) {
		if strings.Contains(r.Header.Get("Authorization"), seed) || strings.Contains(string(body), seed) {
			t.Error("seed sent to the server")
		}
		seen.Add(1)
		w.Write([]byte(`{}`))
	})
	seed = a.identity.Token
	var out struct{}
	for range 2 {
		if err := a.call("report", map[string]any{"revision": 1, "status": "applied"}, &out); err != nil {
			t.Fatal(err)
		}
	}
	if err := a.call("assets/abc?kind=png", nil, &out); err != nil {
		t.Fatal("query strings must be signed as sent:", err)
	}
	if _, err := a.request("saves/g/r?name=Moon.srm", []byte("save"), 0); err != nil {
		t.Fatal("raw bodies must be signed:", err)
	}
	if seen.Load() != 4 || len(k.nonces) != 4 {
		t.Fatal("each request needs a fresh nonce")
	}
}

func TestAdoptsServerClockOnce(t *testing.T) {
	k := &keyServer{offset: 3600}
	a := signingAgent(t, k, func(w http.ResponseWriter, _ *http.Request, _ string, _ []byte) {
		w.Write([]byte(`{}`))
	})
	var out struct{}
	if err := a.call("policy", nil, &out); err != nil {
		t.Fatal("expected a retry with the server clock:", err)
	}
	if skew := a.skew.Load(); skew < 3590 || skew > 3610 {
		t.Fatal("server clock not adopted:", skew)
	}
	if err := a.call("policy", nil, &out); err != nil || a.skew.Load() < 3590 {
		t.Fatal("learned skew must persist", err)
	}
	k.mu.Lock()
	k.keys = map[string]ed25519.PublicKey{}
	k.mu.Unlock()
	if err := a.call("policy", nil, &out); err == nil || err.Error() != statusError(401).Error() {
		t.Fatal("a real rejection must fail without looping:", err)
	}
}

func TestRotateRegistersNextPublicKey(t *testing.T) {
	k := &keyServer{}
	var a *agent
	a = signingAgent(t, k, func(w http.ResponseWriter, r *http.Request, device string, body []byte) {
		if strings.HasSuffix(r.URL.Path, "/rotate") {
			var form struct{ Key, Token string }
			if json.Unmarshal(body, &form) != nil || form.Token != "" || len(form.Key) != 64 {
				t.Error("rotation must send only the next public key")
			}
			k.register(device, form.Key)
		}
		json.NewEncoder(w).Encode(map[string]string{"ID": device})
	})
	old := a.identity.Token
	a.identity.Next = randomKey()
	next := a.identity.Next
	if err := a.rotate(); err != nil {
		t.Fatal(err)
	}
	if a.identity.Token != next || a.identity.Next != "" || a.token != next {
		t.Fatal("rotation did not switch to the next key")
	}
	if _, err := a.ping(); err != nil {
		t.Fatal("new key rejected:", err)
	}
	a.useCredential(old)
	if _, err := a.ping(); err == nil {
		// The fake server keeps one key per device, so the old key is gone.
		t.Fatal("old key still accepted")
	}
}

func TestLegacyIdentityKeepsBearer(t *testing.T) {
	var header string
	a, _ := testAgent(t, func(w http.ResponseWriter, r *http.Request) {
		header = r.Header.Get("Authorization")
		w.Header().Set("Content-Type", "application/json")
		w.Write([]byte(`{}`))
	})
	a.identity = identity{Token: randomKey(), ID: randomKey()[:32]}
	a.useCredential(a.identity.Token)
	var out struct{}
	if err := a.call("policy", nil, &out); err != nil || header != "Bearer "+a.identity.Token {
		t.Fatal("legacy identities must keep bearer tokens until re-paired", err)
	}
}
