// Package webhook announces finished documents to the tenant's own servers (PIPELINE_CONTRACTS §12).
//
// Deliveries are rows written in the transaction that finishes the document, so none is lost and
// none is sent for a change that was rolled back. Sending is at least once: the receiver can
// recognise a repeat by the delivery id.
package webhook

import (
	"bytes"
	"context"
	"crypto/aes"
	"crypto/cipher"
	"crypto/hmac"
	"crypto/rand"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"log/slog"
	"math"
	mrand "math/rand/v2"
	"net"
	"net/http"
	"net/netip"
	"net/url"
	"sync"
	"syscall"
	"time"

	"github.com/jackc/pgx/v5/pgtype"
	"github.com/prometheus/client_golang/prometheus"

	"paperproof/api/internal/store"
)

const (
	SignatureHeader = "X-PaperProof-Signature"
	DeliveryHeader  = "X-PaperProof-Delivery"

	GiveUpAfter = 24 * time.Hour
	firstRetry  = 30 * time.Second
	maxRetry    = 2 * time.Hour
	sendTimeout = 10 * time.Second
	lease       = 60 * time.Second // longer than one send
	batch       = 10
	maxError    = 300
)

// ---------------------------------------------------------------- secrets

// Sealer encrypts endpoint secrets for storage. The key is in the environment, not in the database.
type Sealer struct{ aead cipher.AEAD }

func NewSealer(key string) (*Sealer, error) {
	if len(key) < 32 {
		return nil, errors.New("the key must have at least 32 characters (openssl rand -hex 32)")
	}
	k := sha256.Sum256([]byte(key))
	block, err := aes.NewCipher(k[:])
	if err != nil {
		return nil, err
	}
	aead, err := cipher.NewGCM(block)
	return &Sealer{aead}, err
}

// Seal binds the ciphertext to the endpoint id, so a secret copied to another row does not open.
func (s *Sealer) Seal(secret, id string) []byte {
	nonce := make([]byte, s.aead.NonceSize())
	_, _ = rand.Read(nonce)
	return s.aead.Seal(nonce, nonce, []byte(secret), []byte(id))
}

func (s *Sealer) Open(sealed []byte, id string) (string, error) {
	n := s.aead.NonceSize()
	if len(sealed) < n {
		return "", errors.New("sealed secret is too short")
	}
	b, err := s.aead.Open(nil, sealed[:n], sealed[n:], []byte(id))
	return string(b), err
}

// Sign is the value of SignatureHeader. The time is signed too, so an old request cannot be replayed.
func Sign(secret string, at time.Time, body []byte) string {
	t := at.Unix()
	m := hmac.New(sha256.New, []byte(secret))
	fmt.Fprintf(m, "%d.", t)
	m.Write(body)
	return fmt.Sprintf("t=%d,v1=%s", t, hex.EncodeToString(m.Sum(nil)))
}

// ---------------------------------------------------------------- where we may send

// CheckURL refuses addresses that cannot be a public HTTPS endpoint. The address behind the name is
// checked again when connecting, because a name can point somewhere else by then.
func CheckURL(raw string, allowPrivate bool) error {
	u, err := url.Parse(raw)
	if err != nil || u.Host == "" || u.Hostname() == "" || len(raw) > 2000 {
		return errors.New("not a valid URL")
	}
	if u.User != nil || u.Fragment != "" {
		return errors.New("the URL must not contain credentials or a fragment")
	}
	if u.Scheme != "https" && (u.Scheme != "http" || !allowPrivate) {
		return errors.New("the URL must start with https://")
	}
	if ip, err := netip.ParseAddr(u.Hostname()); err == nil && !allowPrivate && !public(ip) {
		return errors.New("the address is not public")
	}
	return nil
}

var notPublic = []netip.Prefix{
	netip.MustParsePrefix("0.0.0.0/8"),
	netip.MustParsePrefix("100.64.0.0/10"), // carrier-grade NAT, cloud metadata on some providers
	netip.MustParsePrefix("192.0.0.0/24"),
	netip.MustParsePrefix("198.18.0.0/15"),
	netip.MustParsePrefix("240.0.0.0/4"),
	netip.MustParsePrefix("64:ff9b::/96"), // IPv4 inside IPv6
	netip.MustParsePrefix("2002::/16"),
}

func public(ip netip.Addr) bool {
	ip = ip.Unmap()
	if !ip.IsGlobalUnicast() || ip.IsPrivate() || ip.IsLoopback() || ip.IsLinkLocalUnicast() {
		return false
	}
	for _, p := range notPublic {
		if p.Contains(ip) {
			return false
		}
	}
	return true
}

// client never follows redirects and never connects to our own network: the URL is chosen by a
// tenant, and the api can reach the database and the object store.
func client(allowPrivate bool) *http.Client {
	d := &net.Dialer{Timeout: 5 * time.Second}
	if !allowPrivate {
		d.Control = func(_, address string, _ syscall.RawConn) error {
			ap, err := netip.ParseAddrPort(address)
			if err != nil || !public(ap.Addr()) {
				return errors.New("the address is not public")
			}
			return nil
		}
	}
	return &http.Client{
		Timeout: sendTimeout,
		Transport: &http.Transport{DialContext: d.DialContext, TLSHandshakeTimeout: 5 * time.Second,
			MaxIdleConnsPerHost: 2, IdleConnTimeout: time.Minute, ForceAttemptHTTP2: true},
		CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse },
	}
}

// ---------------------------------------------------------------- sending

type Dispatcher struct {
	db      *store.DB
	sealer  *Sealer
	http    *http.Client
	log     *slog.Logger
	now     func() time.Time
	results *prometheus.CounterVec
}

func NewDispatcher(db *store.DB, sealer *Sealer, log *slog.Logger, reg prometheus.Registerer, allowPrivate bool) *Dispatcher {
	d := &Dispatcher{db: db, sealer: sealer, http: client(allowPrivate), log: log, now: time.Now,
		results: prometheus.NewCounterVec(prometheus.CounterOpts{
			Name: "pp_webhook_attempts_total", Help: "Webhook attempts by outcome (delivered, retry, dead).",
		}, []string{"result"})}
	if reg != nil {
		reg.MustRegister(d.results)
	}
	return d
}

// Run sends what is due until ctx ends.
func (d *Dispatcher) Run(ctx context.Context, every time.Duration) {
	t := time.NewTicker(every)
	defer t.Stop()
	for {
		select {
		case <-ctx.Done():
			return
		case <-t.C:
			for ctx.Err() == nil {
				n, err := d.Once(ctx)
				if err != nil && ctx.Err() == nil {
					d.log.Error("webhooks", "err", err)
				}
				if err != nil || n < batch {
					break
				}
			}
		}
	}
}

// Once takes one batch of due deliveries and sends it. It returns how many it took.
func (d *Dispatcher) Once(ctx context.Context) (int, error) {
	rows, err := d.db.Global().ClaimWebhookDeliveries(ctx, store.ClaimWebhookDeliveriesParams{
		MaxRows: batch, LeaseSeconds: int32(lease.Seconds())})
	if err != nil {
		return 0, err
	}
	var wg sync.WaitGroup
	errs := make([]error, len(rows))
	for i, r := range rows {
		wg.Go(func() { errs[i] = d.deliver(ctx, r) })
	}
	wg.Wait()
	return len(rows), errors.Join(errs...)
}

func (d *Dispatcher) deliver(ctx context.Context, r store.ClaimWebhookDeliveriesRow) error {
	status, sendErr := d.send(ctx, r)
	if sendErr != nil && ctx.Err() != nil {
		return nil // shutting down: the lease runs out and the delivery is sent again
	}
	next, out := d.now(), store.FinishWebhookDeliveryParams{TenantID: r.TenantID, ID: r.ID, Attempts: r.Attempts}
	if status != 0 {
		out.LastStatus = pgtype.Int4{Int32: int32(status), Valid: true}
	}
	switch {
	case sendErr == nil:
		out.Status = "delivered"
		d.results.WithLabelValues("delivered").Inc()
	default:
		msg := []rune(sendErr.Error())
		out.LastError = pgtype.Text{String: string(msg[:min(len(msg), maxError)]), Valid: true}
		next = next.Add(Backoff(int(r.Attempts), mrand.Float64()))
		// 410 Gone: the receiver says this address will not come back.
		if status == http.StatusGone || next.Sub(r.CreatedAt.Time) > GiveUpAfter {
			out.Status = "dead"
			d.log.Warn("webhook given up", "delivery_id", r.ID, "attempts", r.Attempts, "status", status)
			d.results.WithLabelValues("dead").Inc()
		} else {
			out.Status = "pending"
			d.results.WithLabelValues("retry").Inc()
		}
	}
	out.NextAttemptAt = pgtype.Timestamptz{Time: next, Valid: true}
	return d.db.InTenant(ctx, r.TenantID, func(q *store.Queries) error { return q.FinishWebhookDelivery(ctx, out) })
}

// Backoff doubles from 30 seconds to 2 hours; jitter (0..1) moves it by up to a fifth.
func Backoff(attempt int, jitter float64) time.Duration {
	d := min(float64(firstRetry)*math.Pow(2, float64(max(attempt, 1)-1)), float64(maxRetry))
	return time.Duration(d * (0.8 + 0.4*jitter))
}

func (d *Dispatcher) send(ctx context.Context, r store.ClaimWebhookDeliveriesRow) (int, error) {
	secret, err := d.sealer.Open(r.SecretEnc, r.EndpointID)
	if err != nil {
		return 0, errors.New("the stored secret cannot be decrypted (was PP_SECRET_KEY changed?)")
	}
	var body map[string]any
	if err := json.Unmarshal(r.Payload, &body); err != nil {
		return 0, err
	}
	body["id"] = r.ID
	b, err := json.Marshal(body)
	if err != nil {
		return 0, err
	}
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, r.Url, bytes.NewReader(b))
	if err != nil {
		return 0, err
	}
	req.Header.Set("Content-Type", "application/json")
	req.Header.Set("User-Agent", "paperProof-webhook/1")
	req.Header.Set(DeliveryHeader, r.ID)
	req.Header.Set(SignatureHeader, Sign(secret, d.now(), b))
	resp, err := d.http.Do(req)
	if err != nil {
		var ue *url.Error
		if errors.As(err, &ue) {
			err = ue.Err // without the URL, which is stored already
		}
		return 0, err
	}
	defer resp.Body.Close()
	_, _ = io.Copy(io.Discard, io.LimitReader(resp.Body, 64<<10)) // so the connection can be used again
	if resp.StatusCode < 200 || resp.StatusCode > 299 {
		return resp.StatusCode, fmt.Errorf("the endpoint answered %d", resp.StatusCode)
	}
	return resp.StatusCode, nil
}
