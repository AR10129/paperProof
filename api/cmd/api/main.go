// Command api is the paperProof HTTP API service.
package main

import (
	"context"
	"errors"
	"fmt"
	"log/slog"
	"net/http"
	"os"
	"os/signal"
	"sync"
	"syscall"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"
	"github.com/prometheus/client_golang/prometheus"

	"paperproof/api/internal/blob"
	"paperproof/api/internal/config"
	"paperproof/api/internal/httpapi"
	"paperproof/api/internal/store"
	"paperproof/api/internal/telemetry"
	"paperproof/api/internal/webhook"
)

var version = "dev" // set with -ldflags at build time

func main() {
	// Distroless image has no curl: `api -healthcheck` is the container probe.
	if len(os.Args) > 1 && os.Args[1] == "-healthcheck" {
		os.Exit(healthcheck())
	}
	log := slog.New(slog.NewJSONHandler(os.Stdout, nil)).With("service", "api", "version", version)
	if err := run(log); err != nil {
		log.Error("fatal", "err", err)
		os.Exit(1)
	}
}

func healthcheck() int {
	addr := os.Getenv("PP_HTTP_ADDR")
	if addr == "" || addr[0] == ':' {
		addr = "127.0.0.1" + addr
		if addr == "127.0.0.1" {
			addr += ":8080"
		}
	}
	c := http.Client{Timeout: 2 * time.Second}
	resp, err := c.Get("http://" + addr + "/healthz")
	if err != nil {
		return 1
	}
	_ = resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		return 1
	}
	return 0
}

func run(log *slog.Logger) error {
	cfg, err := config.Load()
	if err != nil {
		return err
	}
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer stop()

	shutdownTracing, err := telemetry.Setup(ctx, "api", version, cfg.OTLPEndpoint != "")
	if err != nil {
		return err
	}
	defer func() {
		c, cancel := context.WithTimeout(context.Background(), 5*time.Second)
		defer cancel()
		_ = shutdownTracing(c)
	}()

	pool, err := pgxpool.New(ctx, cfg.DatabaseURL)
	if err != nil {
		return err
	}
	defer pool.Close()

	bs, err := blob.NewS3(cfg.S3Endpoint, cfg.S3AccessKey, cfg.S3SecretKey, cfg.S3Bucket, cfg.S3UseSSL)
	if err != nil {
		return err
	}

	db := &store.DB{Pool: pool}
	reg := prometheus.NewRegistry()
	var sealer *webhook.Sealer
	if cfg.SecretKey == "" {
		log.Warn("PP_SECRET_KEY is not set: webhooks are off")
	} else if sealer, err = webhook.NewSealer(cfg.SecretKey); err != nil {
		return fmt.Errorf("PP_SECRET_KEY: %w", err)
	}

	srv := &http.Server{
		Addr: cfg.HTTPAddr,
		Handler: httpapi.New(httpapi.Options{
			DB: db, Blob: bs, Log: log, MaxUploadMB: cfg.MaxUploadMB,
			MaxConcurrentUploads: cfg.MaxConcurrentUploads, TrustedProxies: cfg.TrustedProxies,
			Registry: reg, InsecureCookies: cfg.InsecureCookies, Sealer: sealer, WebhookPrivate: cfg.WebhookPrivate,
		}).Handler(),
		ReadHeaderTimeout: 10 * time.Second,
		ReadTimeout:       5 * time.Minute, // large uploads on slow links
		WriteTimeout:      5 * time.Minute,
		IdleTimeout:       2 * time.Minute,
		MaxHeaderBytes:    64 << 10,
	}

	var background sync.WaitGroup
	defer background.Wait()
	sendCtx, stopSending := context.WithCancel(ctx)
	defer stopSending() // before Wait: deferred calls run last to first
	if sealer != nil {
		d := webhook.NewDispatcher(db, sealer, log, reg, cfg.WebhookPrivate)
		background.Go(func() { d.Run(sendCtx, 2*time.Second) })
	}

	errCh := make(chan error, 1)
	go func() {
		log.Info("listening", "addr", cfg.HTTPAddr)
		errCh <- srv.ListenAndServe()
	}()
	select {
	case err := <-errCh:
		if !errors.Is(err, http.ErrServerClosed) {
			return err
		}
	case <-ctx.Done():
		log.Info("shutting down")
	}
	c, cancel := context.WithTimeout(context.Background(), cfg.ShutdownTimeout)
	defer cancel()
	return srv.Shutdown(c)
}
