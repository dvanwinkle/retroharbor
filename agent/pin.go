package main

import (
	"crypto/x509"
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"time"
)

var errProxyCheck = errors.New("proxy verification failed. Check the new pin, trust chain, clock and configured HTTPS origins")

// Both pins are supplied by the operator. Never learn a replacement from a
// failed connection or send the device token during this operation.
func (a *agent) replacePin(origins []string, old, next string, roots *x509.CertPool) error {
	if a.identity.Token == "" || a.identity.ID == "" || a.identity.Next != "" || a.identity.Pin != old || !shaRE.MatchString(old) || !shaRE.MatchString(next) || old == next {
		return errors.New("require a paired identity, matching old pin, distinct new pin and no pending token rotation")
	}
	c, err := connect(origins, next, roots, a.identity.Trust == "pin")
	if err != nil {
		return err
	}
	defer c.client.CloseIdleConnections()
	c.client.Timeout = 10 * time.Second
	for _, origin := range origins {
		res, err := c.client.Get(origin + "/health")
		if err != nil {
			return errProxyCheck
		}
		raw, err := io.ReadAll(io.LimitReader(res.Body, 1025))
		res.Body.Close()
		var state struct{ OK bool }
		if err != nil || res.StatusCode != http.StatusOK || len(raw) > 1024 || json.Unmarshal(raw, &state) != nil || !state.OK {
			return errProxyCheck
		}
	}
	updated := *a
	updated.identity.Pin = next
	if err := updated.persist(); err != nil {
		return err
	}
	a.identity = updated.identity
	return nil
}
