package httpapi

import (
	"context"
	"errors"
	"io"
	"log/slog"
	"net/http"
	"net/http/httptest"
	"net/netip"
	"strings"
	"testing"
	"unicode/utf8"

	"paperproof/api/internal/blob"
)

func TestSanitizeFilename(t *testing.T) {
	long := strings.Repeat("請求書", 40) + ".pdf" // 3-byte runes, 364 bytes total
	cases := map[string]string{
		"../../etc/invoice.pdf": "invoice.pdf",
		`C:\Users\x\scan.png`:   "scan.png",
		"a\x00b\nc.pdf":         "abc.pdf",
		"":                      "upload",
		"..":                    "..",
		"bad\xff\xfe.pdf":       "bad\uFFFD.pdf",
	}
	for in, want := range cases {
		if got := sanitizeFilename(in); got != want {
			t.Errorf("sanitizeFilename(%q) = %q, want %q", in, got, want)
		}
	}
	got := sanitizeFilename(long)
	if !utf8.ValidString(got) || len(got) > maxFilenameBytes || len(got) < maxFilenameBytes-3 {
		t.Fatalf("long name: valid=%v len=%d", utf8.ValidString(got), len(got))
	}
}

func TestClientIP(t *testing.T) {
	s := &Server{trustedProxies: []netip.Prefix{netip.MustParsePrefix("172.29.0.10/32")}}
	cases := []struct {
		name, remote, xff, want string
	}{
		{"direct client, xff ignored", "203.0.113.5:4000", "1.2.3.4", "203.0.113.5"},
		{"via trusted proxy", "172.29.0.10:5000", "198.51.100.7", "198.51.100.7"},
		{"client-spoofed hop left of real client", "172.29.0.10:5000", "6.6.6.6, 198.51.100.7", "198.51.100.7"},
		{"trusted proxy, no xff", "172.29.0.10:5000", "", "172.29.0.10"},
		{"garbage xff", "172.29.0.10:5000", "not-an-ip", "172.29.0.10"},
		{"ipv4-mapped peer", "[::ffff:172.29.0.10]:5000", "198.51.100.7", "198.51.100.7"},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			r := httptest.NewRequest(http.MethodGet, "/", nil)
			r.RemoteAddr = tc.remote
			if tc.xff != "" {
				r.Header.Set("X-Forwarded-For", tc.xff)
			}
			got := s.clientIP(r)
			if got == nil || got.String() != tc.want {
				t.Fatalf("got %v, want %s", got, tc.want)
			}
		})
	}
}

func TestUploadSlots(t *testing.T) {
	s := New(Options{Log: slog.New(slog.NewTextHandler(io.Discard, nil)), MaxConcurrentUploads: 2})
	r1, ok1 := s.acquireUploadSlot()
	_, ok2 := s.acquireUploadSlot()
	_, ok3 := s.acquireUploadSlot()
	if !ok1 || !ok2 || ok3 {
		t.Fatalf("slots: %v %v %v", ok1, ok2, ok3)
	}
	r1()
	if _, ok := s.acquireUploadSlot(); !ok {
		t.Fatal("slot not released")
	}
}

type failingBlob struct{ blob.Memory }

func (*failingBlob) Ping(context.Context) error {
	return errors.New("dial tcp 172.18.0.4:8333: connect: connection refused")
}
