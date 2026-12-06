package httpapi

import (
	"net"
	"net/http"
	"net/netip"
	"path"
	"strings"
	"unicode"
	"unicode/utf8"
)

const maxFilenameBytes = 255

// sanitizeFilename keeps a display name only: no directories, no control
// characters, valid UTF-8, at most 255 bytes (cut on a rune boundary).
func sanitizeFilename(name string) string {
	name = strings.ToValidUTF8(name, "�")
	name = path.Base(strings.ReplaceAll(name, "\\", "/"))
	name = strings.Map(func(r rune) rune {
		if unicode.IsControl(r) {
			return -1
		}
		return r
	}, name)
	if name == "." || name == "/" || name == "" {
		name = "upload"
	}
	if len(name) > maxFilenameBytes {
		cut := 0
		for i, r := range name {
			if i+utf8.RuneLen(r) > maxFilenameBytes {
				break
			}
			cut = i + utf8.RuneLen(r)
		}
		name = name[:cut]
	}
	return name
}

// clientIP returns the caller's address for the audit log. When the direct
// peer is a trusted proxy (Caddy), it walks X-Forwarded-For from the right and
// returns the first address that is not itself a trusted proxy; untrusted
// peers' X-Forwarded-For is ignored, so clients cannot spoof it.
func (s *Server) clientIP(r *http.Request) *netip.Addr {
	peer := parseHostAddr(r.RemoteAddr)
	if peer == nil || !s.isTrustedProxy(*peer) {
		return peer
	}
	var hops []string
	for _, h := range r.Header.Values("X-Forwarded-For") {
		hops = append(hops, strings.Split(h, ",")...)
	}
	for i := len(hops) - 1; i >= 0; i-- {
		a, err := netip.ParseAddr(strings.TrimSpace(hops[i]))
		if err != nil {
			break // malformed chain: stop rather than trust anything further left
		}
		a = a.Unmap()
		if !s.isTrustedProxy(a) {
			return &a
		}
	}
	return peer
}

func (s *Server) isTrustedProxy(a netip.Addr) bool {
	for _, p := range s.trustedProxies {
		if p.Contains(a) {
			return true
		}
	}
	return false
}

func parseHostAddr(hostport string) *netip.Addr {
	host, _, err := net.SplitHostPort(hostport)
	if err != nil {
		host = hostport
	}
	a, err := netip.ParseAddr(host)
	if err != nil {
		return nil
	}
	a = a.Unmap()
	return &a
}

// acquireUploadSlot is a non-blocking semaphore over concurrent uploads.
func (s *Server) acquireUploadSlot() (release func(), ok bool) {
	select {
	case s.uploadSlots <- struct{}{}:
		return func() { <-s.uploadSlots }, true
	default:
		return nil, false
	}
}
