package webhook

import (
	"context"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"
)

func TestSign(t *testing.T) {
	// echo -n '100.{"a":1}' | openssl dgst -sha256 -hmac s
	got := Sign("s", time.Unix(100, 0), []byte(`{"a":1}`))
	if !strings.HasPrefix(got, "t=100,v1=") || len(got) != len("t=100,v1=")+64 {
		t.Fatal(got)
	}
	if got == Sign("s", time.Unix(101, 0), []byte(`{"a":1}`)) || got == Sign("x", time.Unix(100, 0), []byte(`{"a":1}`)) {
		t.Error("the signature must depend on the time and the secret")
	}
}

func TestSealer(t *testing.T) {
	if _, err := NewSealer("short"); err == nil {
		t.Error("short key accepted")
	}
	s, err := NewSealer(strings.Repeat("a", 32))
	if err != nil {
		t.Fatal(err)
	}
	sealed := s.Seal("secret", "whe_1")
	if got, err := s.Open(sealed, "whe_1"); err != nil || got != "secret" {
		t.Errorf("%q %v", got, err)
	}
	if _, err := s.Open(sealed, "whe_2"); err == nil {
		t.Error("opened for another endpoint")
	}
	other, _ := NewSealer(strings.Repeat("b", 32))
	if _, err := other.Open(sealed, "whe_1"); err == nil {
		t.Error("opened with another key")
	}
	if _, err := s.Open(nil, "whe_1"); err == nil {
		t.Error("opened nothing")
	}
}

func TestCheckURL(t *testing.T) {
	for _, u := range []string{"https://example.com/hook", "https://8.8.8.8:8443/x"} {
		if err := CheckURL(u, false); err != nil {
			t.Errorf("%s: %v", u, err)
		}
	}
	for _, u := range []string{"", "example.com", "http://example.com", "ftp://example.com", "https://user:pw@example.com",
		"https://127.0.0.1", "https://10.0.0.5", "https://169.254.169.254/latest", "https://[::1]/", "https://[::ffff:10.0.0.1]/",
		"https://100.100.100.200", "https://0.0.0.0", "https:///x", "https://[fd00::1]", "https://[64:ff9b::a00:1]"} {
		if err := CheckURL(u, false); err == nil {
			t.Errorf("%s accepted", u)
		}
	}
	if err := CheckURL("http://localhost:9000", true); err != nil {
		t.Error(err)
	}
}

// A public name can resolve to a private address, so the check is repeated when connecting.
func TestClientRefusesPrivateAddresses(t *testing.T) {
	hit := false
	srv := httptest.NewServer(http.HandlerFunc(func(http.ResponseWriter, *http.Request) { hit = true }))
	defer srv.Close()
	url := strings.Replace(srv.URL, "127.0.0.1", "localhost", 1)
	req, _ := http.NewRequestWithContext(context.Background(), http.MethodPost, url, nil)
	if _, err := client(false).Do(req); err == nil || !strings.Contains(err.Error(), "not public") || hit {
		t.Fatalf("err %v hit %v", err, hit)
	}
}

func TestClientDoesNotFollowRedirects(t *testing.T) {
	srv := httptest.NewServer(http.RedirectHandler("http://127.0.0.1:1/", http.StatusFound))
	defer srv.Close()
	resp, err := client(true).Get(srv.URL)
	if err != nil || resp.StatusCode != http.StatusFound {
		t.Fatalf("%v %v", resp, err)
	}
}

func TestBackoff(t *testing.T) {
	total, n := time.Duration(0), 0
	for total < GiveUpAfter {
		n++
		d := Backoff(n, 0.5)
		if d < firstRetry || d > maxRetry {
			t.Fatalf("attempt %d waits %v", n, d)
		}
		total += d
	}
	if n < 10 || n > 30 {
		t.Errorf("%d attempts in a day", n)
	}
	if Backoff(1, 0) != 24*time.Second || Backoff(1, 1) != 36*time.Second {
		t.Error("jitter")
	}
}
