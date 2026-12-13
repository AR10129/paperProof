// Package httpapi is the public HTTP surface of the api service.
package httpapi

import (
	"context"
	"log/slog"
	"net/http"
	"net/netip"
	"time"

	"github.com/prometheus/client_golang/prometheus"
	"github.com/prometheus/client_golang/prometheus/promhttp"
	"go.opentelemetry.io/contrib/instrumentation/net/http/otelhttp"

	"paperproof/api/internal/blob"
	"paperproof/api/internal/store"
)

type Server struct {
	db             *store.DB
	blob           blob.Store
	log            *slog.Logger
	maxUploadMB    int64
	limiter        *keyLimiter
	metrics        *metrics
	auth           authenticator
	uploadSlots    chan struct{}
	trustedProxies []netip.Prefix
}

type Options struct {
	DB          *store.DB
	Blob        blob.Store
	Log         *slog.Logger
	MaxUploadMB int64
	// MaxConcurrentUploads bounds uploads being spooled at once (default 8).
	// Size the spool (/tmp) to at least MaxConcurrentUploads × MaxUploadMB.
	MaxConcurrentUploads int
	// TrustedProxies are peers whose X-Forwarded-For is believed (e.g. Caddy).
	TrustedProxies []netip.Prefix
	Registry       *prometheus.Registry // nil → new registry
}

func New(o Options) *Server {
	reg := o.Registry
	if reg == nil {
		reg = prometheus.NewRegistry()
	}
	if o.MaxConcurrentUploads <= 0 {
		o.MaxConcurrentUploads = 8
	}
	s := &Server{
		db:             o.DB,
		blob:           o.Blob,
		log:            o.Log,
		maxUploadMB:    o.MaxUploadMB,
		limiter:        newKeyLimiter(),
		metrics:        newMetrics(reg),
		uploadSlots:    make(chan struct{}, o.MaxConcurrentUploads),
		trustedProxies: o.TrustedProxies,
	}
	s.auth = &dbAuthenticator{db: o.DB}
	s.metrics.registry = reg
	return s
}

// Handler returns the full middleware-wrapped router.
func (s *Server) Handler() http.Handler {
	mux := http.NewServeMux()
	mux.HandleFunc("GET /healthz", s.handleHealthz)
	mux.HandleFunc("GET /readyz", s.handleReadyz)
	mux.Handle("GET /metrics", promhttp.HandlerFor(s.metrics.registry, promhttp.HandlerOpts{}))

	mux.Handle("POST /v1/documents", s.requireAPIKey(http.HandlerFunc(s.handleUpload)))
	mux.Handle("GET /v1/documents", s.requireAPIKey(http.HandlerFunc(s.handleListDocuments)))
	mux.Handle("GET /v1/documents/{id}", s.requireAPIKey(http.HandlerFunc(s.handleGetDocument)))
	mux.Handle("GET /v1/documents/{id}/ir", s.requireAPIKey(http.HandlerFunc(s.handleGetIR)))
	mux.Handle("GET /v1/documents/{id}/result", s.requireAPIKey(http.HandlerFunc(s.handleGetResult)))

	var h http.Handler = mux
	h = s.instrument(h)
	h = otelhttp.NewHandler(h, "http.request",
		otelhttp.WithFilter(func(r *http.Request) bool { return r.URL.Path != "/healthz" && r.URL.Path != "/metrics" }),
		otelhttp.WithSpanNameFormatter(func(_ string, r *http.Request) string { return r.Method + " " + routeOf(r) }))
	h = withRequestID(h)
	h = s.recoverer(h)
	return h
}

func (s *Server) handleHealthz(w http.ResponseWriter, _ *http.Request) {
	writeJSON(w, http.StatusOK, map[string]string{"status": "ok"})
}

// handleReadyz is reachable through the public edge, so it reports only
// ok/fail per dependency; error details go to the log, never the response.
func (s *Server) handleReadyz(w http.ResponseWriter, r *http.Request) {
	ctx, cancel := context.WithTimeout(r.Context(), 2*time.Second)
	defer cancel()
	checks := map[string]string{"postgres": "ok", "object_storage": "ok"}
	status := http.StatusOK
	if err := s.db.Pool.Ping(ctx); err != nil {
		s.log.Warn("readyz: postgres", "err", err)
		checks["postgres"] = "fail"
		status = http.StatusServiceUnavailable
	}
	if err := s.blob.Ping(ctx); err != nil {
		s.log.Warn("readyz: object storage", "err", err)
		checks["object_storage"] = "fail"
		status = http.StatusServiceUnavailable
	}
	writeJSON(w, status, map[string]any{"checks": checks})
}
